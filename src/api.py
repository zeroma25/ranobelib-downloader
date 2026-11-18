"""
Модуль для работы с API RanobeLIB
"""

import inspect
import logging
import math
import random
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from email.utils import parsedate_to_datetime
from functools import partial
from typing import Any, Callable, Deque, Dict, Iterator, List, Optional
from urllib.parse import urlparse

import requests
from requests.auth import AuthBase

from .api_discovery import (
    APIEndpoint,
    DEFAULT_API_BASE_URL,
    DiscoveryCancelledError,
    SITE_URL,
    https_origin,
    resolve_api_endpoint,
)
from .events import ContextEventSink, NetworkRetryEvent, NetworkWaitEvent, SafeEventSink, ensure_operation_id

logger = logging.getLogger(__name__)

DEFAULT_REQUESTS_LIMIT = 100
REQUESTS_PERIOD = 60
REQUEST_TIMEOUT = 10
IMAGE_REQUESTS_LIMIT = 400


def _retry_after_seconds(response: requests.Response) -> float:
    raw = response.headers.get("Retry-After", "")
    if not raw:
        return 0.0
    try:
        pause = float(raw)
        return max(0.0, pause) if math.isfinite(pause) else 0.0
    except (TypeError, ValueError):
        try:
            return max(0.0, parsedate_to_datetime(raw).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return 0.0


def may_send_bearer(url: str, api_origin: Optional[str] = None) -> bool:
    """Разрешает Bearer только для HTTPS-origin сайта и выбранного API."""
    origin = https_origin(url)
    if origin is None:
        return False
    return origin in (https_origin(SITE_URL), api_origin or https_origin(DEFAULT_API_BASE_URL))


class DomainRestrictedAuth(AuthBase):
    """Авторизация, отправляющая токен только на доверенные защищённые эндпоинты."""

    def __init__(self, token: str, allowed_url: Callable[[str], bool] = may_send_bearer):
        self.token = token
        self._allowed_url = allowed_url

    def __call__(self, r):
        r.headers.pop("Authorization", None)
        if self._allowed_url(r.url):
            r.headers["Authorization"] = f"Bearer {self.token}"
        return r


class NoAuthorization(AuthBase):
    """Сбрасывает заголовок Authorization для запроса."""

    def __call__(self, request):
        request.headers.pop("Authorization", None)
        return request


class TokenSafeSession(requests.Session):
    """Сессия с защитой от непреднамеренной передачи Bearer токена при редиректах и на небезопасные URL."""

    def __init__(self, allowed_url: Callable[[str], bool] = may_send_bearer):
        super().__init__()
        self._allowed_url = allowed_url
        self._anonymous = False
        self._request_auth: Optional[AuthBase] = None
        self._request_validate: Optional[Callable[[], None]] = None
        self._request_commit: Optional[Callable[[], None]] = None

    def send(self, request, **kwargs):
        if self._request_validate is not None:
            self._request_validate()
        if self._request_auth is not None:
            self._request_auth(request)
        guest = self._anonymous or isinstance(self._request_auth, NoAuthorization)
        if guest or not self._allowed_url(request.url):
            request.headers.pop("Authorization", None)
        if guest:
            request.headers.pop("Cookie", None)
        if self._request_commit is not None:
            self._request_commit()
        return super().send(request, **kwargs)


class OperationCancelledError(Exception):
    """Исключение, выбрасываемое при отмене операции."""


class _RequestAuthChanged(Exception):
    """Авторизация изменилась до отправки зарезервированного запроса."""


class _QuotaTimestamp(float):
    """Различает резервы с одинаковым временем, чтобы возврат не затронул соседние."""

    def __new__(cls, value: float, req_id: int):
        timestamp = super().__new__(cls, value)
        timestamp.req_id = req_id
        return timestamp



class _ThreadSessionScope:
    """Область владения сессиями пула потоков."""

    def __init__(self) -> None:
        self._sessions: set[requests.Session] = set()
        self._lock = threading.Lock()
        self._closed = False

    def register(self, session: requests.Session) -> None:
        """Регистрирует сессию в области. Если область уже закрыта, сразу закрывает сессию."""
        should_close = False
        with self._lock:
            if not self._closed:
                self._sessions.add(session)
            else:
                should_close = True

        if should_close:
            try:
                session.close()
            except Exception:
                pass

    def close(self) -> None:
        """Закрывает все зарегистрированные сессии и очищает область (идемпотентно)."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            sessions_to_close = list(self._sessions)
            self._sessions.clear()

        for s in sessions_to_close:
            try:
                s.close()
            except Exception:
                pass


class SharedBackpressure:
    """Общий deadline паузы после сигнала перегрузки от любого хоста."""

    def __init__(self, default_pause: float = REQUESTS_PERIOD):
        self._default_pause = default_pause
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def blocked_for(self) -> float:
        with self._lock:
            return max(0.0, self._blocked_until - time.monotonic())

    def observe(self, response: requests.Response) -> None:
        raw = response.headers.get("Retry-After", "")
        if response.status_code != 429 and not (response.status_code == 503 and raw):
            return
        pause = _retry_after_seconds(response)
        if pause <= 0:
            return
        with self._lock:
            now = time.monotonic()
            if self._blocked_until <= now:
                self._blocked_until = now + pause


class _NetworkWaitReporter:
    """События одного ожидания без общего изменяемого приёмника у лимитера."""

    def __init__(self, event_sink=None, operation_id: Optional[str] = None) -> None:
        self._sink = SafeEventSink(event_sink) if event_sink is not None else None
        self._operation_id = ensure_operation_id(operation_id) if self._sink is not None else ""
        self._last: Optional[NetworkWaitEvent] = None

    def __enter__(self):
        return self

    def update(self, delay: float, reason: str, budget: str = "") -> None:
        if self._sink is None or delay <= 0:
            return
        now = time.monotonic()
        resume_at = now + delay
        previous = self._last
        if (previous is not None and previous.reason == reason and previous.budget == budget
                and abs(previous.resume_at - resume_at) < 0.25):
            return
        self._last = NetworkWaitEvent(
            operation_id=self._operation_id,
            wait_id=previous.wait_id if previous is not None else ensure_operation_id(),
            state="waiting", reason=reason, budget=budget,
            started_at=previous.started_at if previous is not None else now,
            resume_at=resume_at,
        )
        self._sink.emit(self._last)

    def finish(self, state: str) -> None:
        if self._last is not None:
            event = self._last
            self._last = None
            self._sink.emit(replace(event, state=state))

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.finish("resumed" if exc_type is None else "cancelled")


class RateLimiter:
    """Локальный Token Bucket для контроля частоты запросов."""

    def __init__(
        self,
        limit: int = 100,
        period: float = 60.0,
        *,
        name: str = "rate",
        guard: Optional[SharedBackpressure] = None,
        identity_budget: bool = False,
    ):
        self.name = name
        self._limit = limit
        self._period = period
        self._timestamps: Deque[float] = deque()
        self._lock = threading.Lock()
        self._retry_after_until = 0.0
        self._guard = guard
        self._identity_budget = identity_budget
        
        self._last_remaining = limit
        self._req_counter = 0
        self._last_response_req_id = -1
        self._last_reset_req_id = -1
        self._pending_reservations: Dict[int, _QuotaTimestamp] = {}

    def acquire(
        self, cancel: threading.Event, *, validate: Optional[Callable[[], None]] = None,
        event_sink=None, operation_id: Optional[str] = None,
    ) -> int:
        """Ожидает доступности токена и возвращает уникальный ID запроса (req_id)."""
        with _NetworkWaitReporter(event_sink, operation_id) as reporter:
            while True:
                if validate is not None:
                    validate()
                req_id = self.try_acquire(cancel)
                if req_id is not None:
                    return req_id
                delay, reason = self.wait_details()
                reporter.update(delay, reason, self.name)
                if cancel.wait(timeout=min(delay, 0.5)):
                    raise OperationCancelledError("Операция отменена")

    def try_acquire(self, cancel: threading.Event) -> Optional[int]:
        """Атомарно берёт токен без ожидания, если бюджет доступен."""
        if cancel.is_set():
            raise OperationCancelledError("Операция отменена")
        with self._lock:
            now = time.monotonic()
            if self._blocked_for_locked(now) > 0:
                return None
            req_id = self._req_counter
            timestamp = _QuotaTimestamp(now, req_id)
            self._timestamps.append(timestamp)
            self._pending_reservations[req_id] = timestamp
            self._req_counter += 1
            return req_id

    def commit(self, req_id: int) -> None:
        """Отмечает резерв как отправляемый, без возврата токена."""
        with self._lock:
            self._pending_reservations.pop(req_id, None)

    def release(self, req_id: int) -> None:
        """Возвращает неотправленный резерв, пока его не заменили серверные оценки."""
        with self._lock:
            timestamp = self._pending_reservations.pop(req_id, None)
            if timestamp is not None:
                for index, value in enumerate(self._timestamps):
                    if value is timestamp:
                        del self._timestamps[index]
                        break

    def _blocked_for_locked(self, now: float) -> float:
        return self._wait_details_locked(now)[0]

    def _wait_details_locked(self, now: float) -> tuple[float, str]:
        while self._timestamps and now - self._timestamps[0] >= self._period:
            expired = self._timestamps.popleft()
            if isinstance(expired, _QuotaTimestamp):
                self._pending_reservations.pop(expired.req_id, None)
        cooldown = max(0.0, self._retry_after_until - now)
        budget = 0.0
        if len(self._timestamps) >= self._limit:
            budget = self._period - (now - self._timestamps[0])
        shared = self._guard.blocked_for() if self._guard else 0.0
        return max(
            ((shared, "backpressure"), (cooldown, "cooldown"), (budget, "budget")),
            key=lambda detail: detail[0],
        )

    def wait_details(self) -> tuple[float, str]:
        """Оценка задержки и её причины; уведомления отправляются уже вне lock."""
        with self._lock:
            return self._wait_details_locked(time.monotonic())

    def blocked_for(self) -> float:
        """Возвращает оставшуюся паузу этого бакета с учетом общего guard."""
        with self._lock:
            return self._blocked_for_locked(time.monotonic())

    def observe(self, response: requests.Response, req_id: int) -> None:
        """Синхронизация состояния Token Bucket с заголовками ответа сервера."""
        with self._lock:
            self._pending_reservations.pop(req_id, None)
            remaining = response.headers.get("X-RateLimit-Remaining", "")
            if remaining.isdigit():
                self._pending_reservations.clear()
        quota_429 = (
            self._identity_budget and response.status_code == 429
            and response.headers.get("X-RateLimit-Remaining") == "0"
        )
        if self._guard and not quota_429:
            self._guard.observe(response)

        if response.status_code == 429:
            if self._guard is None or quota_429:
                pause = _retry_after_seconds(response)
                if quota_429 and pause <= 0:
                    pause = self._period
                with self._lock:
                    if quota_429:
                        limit = response.headers.get("X-RateLimit-Limit", "")
                        if limit.isdigit():
                            self._limit = max(1, int(limit))
                    now = time.monotonic()
                    if pause > 0 and self._retry_after_until <= now:
                        self._retry_after_until = now + pause
            return

        with self._lock:
            if req_id < self._last_reset_req_id:
                return

            limit_str = response.headers.get("X-RateLimit-Limit")
            if limit_str and limit_str.isdigit():
                self._limit = max(1, int(limit_str))

            remaining_str = response.headers.get("X-RateLimit-Remaining")
            if remaining_str and remaining_str.isdigit():
                remaining = int(remaining_str)
                used_server = self._limit - remaining

                if req_id > self._last_response_req_id:
                    reset_detected = remaining > self._last_remaining
                    self._last_remaining = remaining
                    self._last_response_req_id = req_id

                    if reset_detected:
                        self._timestamps.clear()
                        self._last_reset_req_id = req_id
                        for _ in range(max(0, used_server)):
                            self._timestamps.append(time.monotonic())
                        return

                if used_server > len(self._timestamps):
                    deficit = used_server - len(self._timestamps)
                    now = time.monotonic()
                    for _ in range(deficit):
                        self._timestamps.append(now)


@dataclass(frozen=True)
class _RequestReservation:
    limiter: RateLimiter
    req_id: int
    anonymous: bool
    url: str
    token: Optional[str] = field(repr=False)
    generation: int
    epoch: int


class RanobeLibAPI:
    """Класс для работы с API RanobeLIB"""

    def __init__(self):
        self._endpoint = APIEndpoint(DEFAULT_API_BASE_URL, "default")
        self._endpoint_init_lock = threading.Lock()
        self._endpoint_initialized = False
        self._endpoint_cache_path: Optional[str] = None
        self._endpoint_recovery_attempted = False
        self._previous_api_base_url: Optional[str] = None
        self.site_url = SITE_URL
        
        self._local = threading.local()
        self._token: Optional[str] = None
        self._token_lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._token_generation = 0
        self._auth_epoch = 0
        self._last_failed_refresh_time = 0.0
        self._last_failed_refresh_generation = -1

        self.cancellation_event = threading.Event()
        self.backpressure = SharedBackpressure(REQUESTS_PERIOD)
        self._anonymous_lock = threading.Lock()
        self.authenticated_rate_limiter = RateLimiter(
            DEFAULT_REQUESTS_LIMIT, REQUESTS_PERIOD, name="api_authenticated",
            guard=self.backpressure, identity_budget=True,
        )
        self.anonymous_rate_limiter = RateLimiter(
            DEFAULT_REQUESTS_LIMIT, REQUESTS_PERIOD, name="api_anonymous",
            guard=self.backpressure, identity_budget=True,
        )
        self.image_limiter = RateLimiter(
            IMAGE_REQUESTS_LIMIT, REQUESTS_PERIOD, name="images", guard=self.backpressure
        )
        self.token_refresh_callback: Optional[Callable[[int], bool]] = None
        self._anonymous_denied: set[tuple[str, str, str, str]] = set()

    @property
    def rate_limiter(self) -> RateLimiter:
        """Бюджет обычных запросов с текущим состоянием авторизации."""
        with self._token_lock:
            return self.authenticated_rate_limiter if self._token else self.anonymous_rate_limiter

    @rate_limiter.setter
    def rate_limiter(self, limiter: RateLimiter) -> None:
        with self._token_lock:
            if self._token:
                self.authenticated_rate_limiter = limiter
            else:
                self.anonymous_rate_limiter = limiter

    @property
    def api_base_url(self) -> str:
        return self._endpoint.base_url

    @property
    def api_url(self) -> str:
        return self.api_base_url + "/manga/"

    @property
    def oauth_token_url(self) -> str:
        return self.api_base_url + "/auth/oauth/token"

    def initialize_api(
        self, cache_path: Optional[str] = None, *,
        on_discovery_start: Optional[Callable[[], None]] = None,
    ) -> APIEndpoint:
        """Однократное обнаружение API до авторизации и запуска загрузок."""
        while not self._endpoint_init_lock.acquire(timeout=0.1):
            if self.cancellation_event.is_set():
                raise OperationCancelledError("Операция отменена")
        try:
            if self.cancellation_event.is_set():
                raise OperationCancelledError("Операция отменена")
            if self._endpoint_initialized:
                return self._endpoint
            try:
                endpoint = resolve_api_endpoint(
                    self.cancellation_event, cache_path, on_discovery_start=on_discovery_start
                )
            except DiscoveryCancelledError as exc:
                raise OperationCancelledError("Операция отменена") from exc
            if self.cancellation_event.is_set():
                raise OperationCancelledError("Операция отменена")
            self._endpoint = endpoint
            self._endpoint_cache_path = cache_path
            self._endpoint_initialized = True
            if endpoint.source != "cache":
                logger.info(
                    "Адрес API: %s (источник: %s)",
                    endpoint.base_url,
                    {"site": "сайт", "default": "адрес по умолчанию"}.get(endpoint.source, endpoint.source),
                )
            return endpoint
        finally:
            self._endpoint_init_lock.release()

    def _current_api_url(self, url: str) -> str:
        previous = self._previous_api_base_url
        if previous and (url == previous or url.startswith((previous + "/", previous + "?"))):
            return self.api_base_url + url[len(previous):]
        return url

    def _recover_api_url(self, url: str, failed_endpoint: APIEndpoint, event: threading.Event) -> Optional[str]:
        """Одна попытка восстановления за запуск; остальные потоки используют её результат."""
        base = failed_endpoint.base_url
        if not self._endpoint_initialized or not (url == base or url.startswith((base + "/", base + "?"))):
            return None
        while not self._endpoint_init_lock.acquire(timeout=0.1):
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
        try:
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            if self._endpoint is not failed_endpoint:
                return self._current_api_url(url) if self._previous_api_base_url == base else None
            if self._endpoint_recovery_attempted:
                return None
            self._endpoint_recovery_attempted = True
            logger.warning("API недоступен. Выполняется досрочное обнаружение адреса...")
            try:
                endpoint = resolve_api_endpoint(event, self._endpoint_cache_path, force_discovery=True)
            except DiscoveryCancelledError as exc:
                raise OperationCancelledError("Операция отменена") from exc
            except requests.RequestException as exc:
                if event.is_set():
                    raise OperationCancelledError("Операция отменена") from exc
                logger.warning("Не удалось восстановить API: %s", exc)
                return None
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            self._previous_api_base_url = base
            self._endpoint = endpoint
            logger.info("Адрес API после восстановления: %s", endpoint.base_url)
            return self.api_base_url + url[len(base):]
        finally:
            self._endpoint_init_lock.release()

    def _request_with_recovery(
        self, url: str, *args, retry: bool, event_sink=None, operation_id=None, **kwargs,
    ):
        """Восстановление после обычных повторов применяется только к транспортным ошибкам GET."""
        event = kwargs.get("cancel_event") or self.cancellation_event
        failed_endpoint = self._endpoint
        url = self._current_api_url(url)
        perform_request = self._perform_request
        if event_sink is not None:
            perform_request = partial(perform_request, event_sink=event_sink, operation_id=operation_id)
        try:
            if retry:
                return self._retry_request(
                    perform_request, url, *args,
                    event_sink=event_sink, operation_id=operation_id, **kwargs,
                )
            return perform_request(url, *args, **kwargs)
        except (requests.ConnectionError, requests.Timeout) as exc:
            if event.is_set():
                raise OperationCancelledError("Операция отменена") from exc
            failed_url = getattr(getattr(exc, "request", None), "url", None) or getattr(exc, "_api_get_failure", None)
            if (not getattr(exc, "_api_get_failure", None)
                    or isinstance(exc, (requests.exceptions.SSLError, requests.exceptions.ProxyError))
                    or https_origin(failed_url) != failed_endpoint.origin):
                raise
            recovered = self._recover_api_url(url, failed_endpoint, event)
            if recovered is None:
                raise
            return perform_request(recovered, *args, **kwargs)

    def _allows_bearer(self, url: str) -> bool:
        return may_send_bearer(url, self._endpoint.origin)

    def _build_session(self) -> requests.Session:
        s = TokenSafeSession(self._allows_bearer)
        s.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36",
                "Origin": self.site_url,
                "Referer": f"{self.site_url}/",
                "Site-Id": "3",
            }
        )
        adapter = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=8)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        return s

    def _get_session_and_generation(self) -> tuple[requests.Session, int]:
        """Возвращает сессию для текущего потока и актуальное поколение токена атомарно."""
        s = getattr(self._local, "session", None)
        if s is None:
            s = self._local.session = self._build_session()
            self._local.token_generation = -1
            scope: Optional[_ThreadSessionScope] = getattr(self._local, "session_scope", None)
            if scope is not None:
                scope.register(s)
            
        with self._token_lock:
            generation = self._token_generation
            local_generation = getattr(self._local, "token_generation", -1)
            
            if local_generation != generation:
                s.auth = DomainRestrictedAuth(self._token, self._allows_bearer) if self._token else None
                if self._token is None:
                    s.cookies.clear()
                    s.headers.pop("Authorization", None)
                    s.headers.pop("Cookie", None)
                self._local.token_generation = generation
                
            return s, generation

    @property
    def session(self) -> requests.Session:
        """Отдельная Session на каждый поток."""
        return self._get_session_and_generation()[0]

    def _get_anonymous_session(self) -> requests.Session:
        session = getattr(self._local, "anonymous_session", None)
        if session is None:
            session = self._local.anonymous_session = self._build_session()
            session._anonymous = True
            session.auth = NoAuthorization()
            session.headers.pop("Authorization", None)
            session.headers.pop("Cookie", None)
            session.cookies.clear()
            scope = getattr(self._local, "session_scope", None)
            if scope is not None:
                scope.register(session)
        return session

    def close_thread_session(self) -> None:
        """Закрывает сессию текущего потока и освобождает ресурсы (сокеты)."""
        error = None
        for name in ("session", "anonymous_session"):
            session = getattr(self._local, name, None)
            if session is not None:
                delattr(self._local, name)
                try:
                    session.close()
                except Exception as exc:
                    if error is None:
                        error = exc
        if hasattr(self._local, "token_generation"):
            del self._local.token_generation
        if error is not None:
            raise error

    @contextmanager
    def worker_pool(
        self, max_workers: int = 8, thread_name_prefix: str = "api_worker"
    ) -> Iterator[ThreadPoolExecutor]:
        """Контекстный менеджер пула потоков с изолированной областью сессий."""
        scope = _ThreadSessionScope()

        def _init_thread(current_scope: _ThreadSessionScope) -> None:
            self._local.session_scope = current_scope

        executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix=thread_name_prefix,
            initializer=_init_thread,
            initargs=(scope,),
        )
        try:
            yield executor
        finally:
            try:
                executor.shutdown(wait=True, cancel_futures=True)
            finally:
                scope.close()

    def cancel_pending_requests(self):
        """Установка флага отмены для ожидающих запросов."""
        self.cancellation_event.set()

    def reset_cancellation(self) -> None:
        """Сброс флага отмены для новых запросов."""
        self.cancellation_event.clear()

    def set_token_refresh_callback(self, callback: Callable[[int], bool]):
        """Установка функции-обработчика для обновления токена."""
        self.token_refresh_callback = callback

    def set_token(
        self,
        token: str,
        expected_epoch: Optional[int] = None,
        bump_epoch: bool = False,
    ) -> bool:
        """Установка токена для авторизованных запросов."""
        token = token.strip()
        if not token:
            return False
        with self._token_lock:
            if expected_epoch is not None and expected_epoch != self._auth_epoch:
                return False
            self._token = token
            self._token_generation += 1
            if bump_epoch:
                self._auth_epoch += 1
            return True

    def switch_token(self, token: str, expected_epoch: Optional[int] = None) -> bool:
        """Атомарная установка нового токена с увеличением эпохи авторизации."""
        return self.set_token(token, expected_epoch=expected_epoch, bump_epoch=True)

    def get_token(self) -> Optional[str]:
        """Возвращает текущий токен авторизации."""
        with self._token_lock:
            return self._token

    def get_token_generation(self) -> int:
        """Возвращает текущее поколение токена."""
        with self._token_lock:
            return self._token_generation

    def get_auth_epoch(self) -> int:
        """Возвращает текущую эпоху авторизации (увеличивается при каждом выходе или смене аккаунта)."""
        with self._token_lock:
            return self._auth_epoch

    def clear_token(self) -> None:
        """Очистка токена из заголовков сессии."""
        with self._token_lock:
            self._token = None
            self._token_generation += 1
            self._auth_epoch += 1

    def _refresh_token_once(self, failed_generation: int) -> bool:
        """Гарантирует, что refresh выполняет только один поток."""
        if getattr(self._local, "refresh_in_progress", False):
            return False

        with self._refresh_lock:
            with self._token_lock:
                if self._token_generation != failed_generation:
                    return self._token is not None
                    
                now = time.monotonic()
                if self._last_failed_refresh_generation == failed_generation and (now - self._last_failed_refresh_time) < 10.0:
                    return False
                    
                current_epoch = self._auth_epoch

            self._local.refresh_in_progress = True
            try:
                callback = self.token_refresh_callback
                if not callback:
                    return False
                    
                success = callback(current_epoch)
            finally:
                self._local.refresh_in_progress = False

            with self._token_lock:
                if not success:
                    self._last_failed_refresh_generation = failed_generation
                    self._last_failed_refresh_time = time.monotonic()
                    return False
                    
                if self._auth_epoch != current_epoch:
                    return False
                return self._token_generation != failed_generation

    def make_request(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        retry: bool = True,
        raise_on_error: bool = False,
        event_sink: Optional[Any] = None,
        operation_id: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
        auto_refresh: bool = True,
        allow_anonymous_fallback: bool = False,
        anonymous_validator: Optional[Callable[[Any], bool]] = None,
    ) -> Dict[str, Any]:
        """Выполнение запроса к API с контролем частоты, обработкой ошибок и повторными попытками."""
        event = cancel_event if cancel_event is not None else self.cancellation_event
        if event.is_set():
            raise OperationCancelledError("Операция отменена")

        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        kwargs: Dict[str, Any] = {"auto_refresh": auto_refresh}
        if allow_anonymous_fallback:
            kwargs["allow_anonymous_fallback"] = True
            kwargs["anonymous_validator"] = anonymous_validator
        if cancel_event is not None:
            kwargs["cancel_event"] = cancel_event

        if raise_on_error:
            kwargs["raise_on_404"] = True
        try:
            res = self._request_with_recovery(
                url, params, retry=retry, event_sink=event_sink,
                operation_id=operation_id, **kwargs,
            )
        except requests.RequestException:
            if retry or raise_on_error:
                raise
            return {}
        return res if not retry or res is not None else {}

    def extract_slug_from_url(self, url: str) -> Optional[str]:
        """Извлечение slug из URL новеллы."""
        parsed_url = urlparse(url)
        path_parts = parsed_url.path.strip("/").split("/")

        if len(path_parts) >= 3 and path_parts[0] == "ru" and path_parts[1] == "book":
            return path_parts[2]
        return None

    def get_novel_info(
        self,
        slug: str,
        raise_on_error: bool = False,
        event_sink: Optional[Any] = None,
        operation_id: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Получение информации о новелле."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        fields = [
            "summary",
            "genres",
            "tags",
            "teams",
            "authors",
            "status_id",
            "artists",
            "format",
            "publisher",
        ]

        url_params = "&".join([f"fields[]={field}" for field in fields])
        url = f"{self.api_url}{slug}?{url_params}"

        kwargs: Dict[str, Any] = {
            "raise_on_error": raise_on_error,
            "event_sink": event_sink,
            "operation_id": operation_id,
        }
        if cancel_event is not None:
            kwargs["cancel_event"] = cancel_event

        data = self.make_request(url, **kwargs)
        return data.get("data", {})

    def get_novel_covers(
        self,
        slug_url: str,
        event_sink: Optional[Any] = None,
        operation_id: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[Dict[str, Any]]:
        """Получение списка обложек новеллы."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)
            event_sink = ContextEventSink(event_sink, {"resource_kind": "cover_metadata"})

        url = f"{self.api_url}{slug_url}/covers"
        kwargs: Dict[str, Any] = {"event_sink": event_sink, "operation_id": operation_id}
        if cancel_event is not None:
            kwargs["cancel_event"] = cancel_event
        data = self.make_request(url, **kwargs)
        event = cancel_event if cancel_event is not None else self.cancellation_event
        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        covers = data.get("data") if isinstance(data, dict) else None
        if not isinstance(covers, list) or any(not isinstance(cover, dict) for cover in covers):
            raise ValueError("API вернул некорректный список обложек")
        return covers

    def get_novel_chapters(
        self,
        slug: str,
        raise_on_error: bool = False,
        event_sink: Optional[Any] = None,
        operation_id: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[Dict[str, Any]]:
        """Получение списка глав новеллы."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        url = f"{self.api_url}{slug}/chapters"
        kwargs: Dict[str, Any] = {
            "raise_on_error": raise_on_error,
            "event_sink": event_sink,
            "operation_id": operation_id,
        }
        if cancel_event is not None:
            kwargs["cancel_event"] = cancel_event

        data = self.make_request(url, **kwargs)

        event = cancel_event if cancel_event is not None else self.cancellation_event
        if event.is_set():
            raise OperationCancelledError("Операция отменена")

        chapters: List[Dict[str, Any]] = data.get("data", [])
        if not isinstance(chapters, list):
            return chapters

        filtered_chapters: List[Dict[str, Any]] = []
        for chapter in chapters:
            if not isinstance(chapter, dict):
                filtered_chapters.append(chapter)
                continue

            valid_branches = []
            for branch in chapter.get("branches", []) or []:
                if isinstance(branch, dict):
                    moderation = branch.get("moderation") or {}
                    if moderation.get("id") == 0:
                        continue

                    restricted = branch.get("restricted_view")
                    if restricted and restricted.get("is_open") is False:
                        continue

                valid_branches.append(branch)

            if valid_branches:
                filtered_chapters.append({**chapter, "branches": valid_branches})

        if event.is_set():
            raise OperationCancelledError("Операция отменена")

        return filtered_chapters

    def get_chapter_content(
        self,
        slug: str,
        volume: str,
        number: str,
        branch_id: Optional[str] = None,
        event_sink: Optional[Any] = None,
        operation_id: Optional[str] = None,
        raise_on_error: bool = True,
        content_validator: Optional[Callable[[Any], Any]] = None,
    ) -> Dict[str, Any]:
        """Получение содержимого главы."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)
            event_sink = ContextEventSink(
                event_sink,
                {"resource_kind": "chapter", "volume": volume, "number": number, "branch_id": branch_id},
            )

        url = f"{self.api_url}{slug}/chapter"
        params = {"volume": volume, "number": number}
        if branch_id:
            params["branch_id"] = branch_id

        def validate_anonymous(data: Any) -> bool:
            payload = data.get("data") if isinstance(data, dict) else None
            if not isinstance(payload, dict):
                return False
            restricted = payload.get("restricted_view")
            if isinstance(restricted, dict) and restricted.get("is_open") is False:
                return False
            content = payload.get("content")
            if isinstance(content, str):
                if not content.strip():
                    return False
            elif isinstance(content, dict):
                if content.get("type") != "doc" or not isinstance(content.get("content"), list) or not content["content"]:
                    return False
            else:
                return False
            if content_validator is not None:
                try:
                    if content_validator(payload) is False:
                        return False
                except OperationCancelledError:
                    raise
                except Exception:
                    return False
            return True

        data = self.make_request(
            url,
            params=params,
            raise_on_error=raise_on_error,
            event_sink=event_sink,
            operation_id=operation_id,
            allow_anonymous_fallback=True,
            anonymous_validator=validate_anonymous,
        )
        return data.get("data", {})

    def get_current_user(
        self,
        raise_on_error: bool = False,
        auto_refresh: bool = True,
        token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Получение информации о текущем пользователе (или проверка токена-кандидата token)."""
        url = self.api_base_url + "/auth/me"
        effective_auto_refresh = auto_refresh if token is None else False
        try:
            data = self._request_with_recovery(
                url, retry=False, auto_refresh=effective_auto_refresh, auth_token=token
            )
            return data.get("data", {})
        except requests.exceptions.RequestException:
            if raise_on_error:
                raise
            return {}

    def _interruptible_sleep(self, duration: float, cancel_event: Optional[threading.Event] = None):
        """Приостанавливает выполнение на заданное время, но может быть прервано событием отмены."""
        if duration <= 0:
            return

        event = cancel_event if cancel_event is not None else self.cancellation_event
        end_time = time.monotonic() + duration
        while time.monotonic() < end_time:
            if event.wait(timeout=0.1):
                raise OperationCancelledError("Операция отменена")

    def _retry_request(
        self,
        func: Callable,
        *args,
        event_sink: Optional[Any] = None,
        operation_id: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
        **kwargs,
    ) -> Any:
        """Выполнение функции с экспоненциальным backoff и джиттером."""
        event = cancel_event if cancel_event is not None else self.cancellation_event
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        MAX_ATTEMPTS = 5
        BASE_DELAY = 2.0
        BASE_DELAY_429 = 4.0

        def sleep_before_retry(delay: float, error: requests.RequestException) -> None:
            if event_sink is None:
                self._interruptible_sleep(delay, cancel_event=cancel_event)
                return
            reason, budget = "retry", ""
            limiters = getattr(error, "_api_rate_limiters", (self.rate_limiter,))
            limiter = min(limiters, key=lambda item: item.blocked_for())
            blocked = limiter.blocked_for()
            if blocked > 0 and blocked >= delay - 0.1:
                if isinstance(limiter, RateLimiter):
                    _, reason = limiter.wait_details()
                    budget = limiter.name
                elif isinstance(limiter, SharedBackpressure):
                    reason = "backpressure"
            with _NetworkWaitReporter(event_sink, operation_id) as reporter:
                reporter.update(delay, reason, budget)
                self._interruptible_sleep(delay, cancel_event=cancel_event)

        call_kwargs = kwargs
        if cancel_event is not None and "cancel_event" not in kwargs:
            try:
                sig = inspect.signature(func)
                if "cancel_event" in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                    call_kwargs = {**kwargs, "cancel_event": cancel_event}
            except (ValueError, TypeError):
                call_kwargs = kwargs

        for attempt in range(MAX_ATTEMPTS):
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            try:
                result = func(*args, **call_kwargs)
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                return result
            except requests.exceptions.HTTPError as e:
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                status = e.response.status_code if e.response is not None else 0
                if 400 <= status < 500 and status not in (408, 429):
                    raise
                if attempt == MAX_ATTEMPTS - 1:
                    raise
                base = BASE_DELAY_429 if status == 429 else BASE_DELAY
                delay = base * (2 ** attempt) + random.uniform(0, 1)
                if hasattr(self, "rate_limiter") and self.rate_limiter:
                    limiters = getattr(e, "_api_rate_limiters", (self.rate_limiter,))
                    blocked = min(limiter.blocked_for() for limiter in limiters)
                    if blocked > delay:
                        delay = blocked
                if event_sink:
                    event_sink.emit(
                        NetworkRetryEvent(
                            operation_id=operation_id,
                            attempt=attempt + 2,
                            max_attempts=MAX_ATTEMPTS,
                            delay=delay,
                            status_code=status,
                            error=str(e),
                        )
                    )
                else:
                    logger.warning(
                        "Ошибка HTTP %s: %s. Попытка %s/%s через %.1f сек...",
                        status,
                        e,
                        attempt + 2,
                        MAX_ATTEMPTS,
                        delay,
                    )
                sleep_before_retry(delay, e)
            except requests.exceptions.RequestException as e:
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                if attempt == MAX_ATTEMPTS - 1:
                    logger.error("Соединение не установлено: %s. Проверьте подключение к сети или попробуйте позже.", e)
                    raise
                delay = BASE_DELAY * (2 ** attempt) + random.uniform(0, 1)
                if hasattr(self, "rate_limiter") and self.rate_limiter:
                    limiters = getattr(e, "_api_rate_limiters", (self.rate_limiter,))
                    blocked = min(limiter.blocked_for() for limiter in limiters)
                    if blocked > delay:
                        delay = blocked
                if event_sink:
                    event_sink.emit(
                        NetworkRetryEvent(
                            operation_id=operation_id,
                            attempt=attempt + 2,
                            max_attempts=MAX_ATTEMPTS,
                            delay=delay,
                            status_code=None,
                            error=str(e),
                        )
                    )
                else:
                    logger.warning(
                        "Ошибка соединения: %s. Попытка %s/%s через %.1f сек...",
                        e,
                        attempt + 2,
                        MAX_ATTEMPTS,
                        delay,
                    )
                sleep_before_retry(delay, e)

        return None

    def _get_buffered_response(
        self,
        session: Optional[requests.Session],
        url: str,
        req_id: int,
        cancel_event: threading.Event,
        limiter: Optional[RateLimiter] = None,
        reservation: Optional[_RequestReservation] = None,
        **get_kwargs: Any,
    ) -> requests.Response:
        """Полное чтение ответа с кооперативной отменой и сохранением семантики JSON в Requests."""
        response = None
        try:
            if cancel_event.is_set():
                raise OperationCancelledError("Операция отменена")
            url = self._current_api_url(url)
            context = self._request_session(reservation, cancel_event) if reservation is not None else nullcontext(session)
            with context as request_session:
                response = request_session.get(url, stream=True, **get_kwargs)
            if cancel_event.is_set():
                raise OperationCancelledError("Операция отменена")
            (limiter if limiter is not None else self.rate_limiter).observe(response, req_id)

            content = bytearray()
            chunks = response.iter_content(8 * 1024)
            while True:
                if cancel_event.is_set():
                    raise OperationCancelledError("Операция отменена")
                try:
                    chunk = next(chunks)
                except StopIteration:
                    break
                if cancel_event.is_set():
                    raise OperationCancelledError("Операция отменена")
                content.extend(chunk)
            if cancel_event.is_set():
                raise OperationCancelledError("Операция отменена")

            response._content = bytes(content)
            response._content_consumed = True
            return response
        except requests.exceptions.RequestException as exc:
            if cancel_event.is_set():
                raise OperationCancelledError("Операция отменена")
            setattr(exc, "_api_get_failure", url)
            raise
        finally:
            if response is not None:
                response.close()

    def _validate_request_auth(self, generation: int, epoch: int) -> None:
        with self._token_lock:
            if self._token_generation != generation or self._auth_epoch != epoch:
                raise _RequestAuthChanged()

    @contextmanager
    def _request_session(self, reservation: _RequestReservation, event: threading.Event) -> Iterator[requests.Session]:
        def validate() -> None:
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            self._validate_request_auth(reservation.generation, reservation.epoch)

        try:
            with self._token_lock:
                self._validate_request_auth(reservation.generation, reservation.epoch)
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                session = self._get_anonymous_session() if reservation.anonymous else self._get_session_and_generation()[0]
                self._validate_request_auth(reservation.generation, reservation.epoch)
                auth = DomainRestrictedAuth(reservation.token, self._allows_bearer) if reservation.token is not None else NoAuthorization()
                previous_auth = getattr(session, "_request_auth", None)
                previous_validate = getattr(session, "_request_validate", None)
                previous_commit = getattr(session, "_request_commit", None)
                session._request_auth = auth
                if isinstance(session, TokenSafeSession):
                    session._request_validate = validate
                    session._request_commit = lambda: reservation.limiter.commit(reservation.req_id)
                else:
                    reservation.limiter.commit(reservation.req_id)
        except (_RequestAuthChanged, OperationCancelledError):
            reservation.limiter.release(reservation.req_id)
            raise
        try:
            yield session
        except (_RequestAuthChanged, OperationCancelledError):
            reservation.limiter.release(reservation.req_id)
            raise
        finally:
            session._request_auth = previous_auth
            session._request_validate = previous_validate
            session._request_commit = previous_commit

    def _acquire_request_budget(
        self, event: threading.Event, auth_token: Optional[str], allow_anonymous: bool,
        url: str, *, wait: bool = True, event_sink=None, operation_id: Optional[str] = None,
    ) -> Optional[_RequestReservation]:
        wait_kwargs = {"event_sink": event_sink, "operation_id": operation_id} if event_sink is not None else {}
        with _NetworkWaitReporter(event_sink, operation_id) as reporter:
            while True:
                current_url = self._current_api_url(url)
                with self._token_lock:
                    token = auth_token if auth_token is not None else self._token
                    generation, epoch = self._token_generation, self._auth_epoch
                authenticated = token is not None
                anonymous_limiter = self.anonymous_rate_limiter
                primary = self.authenticated_rate_limiter if authenticated else anonymous_limiter
                if wait and (not allow_anonymous or not authenticated):
                    reporter.finish("cancelled")
                    try:
                        req_id = primary.acquire(
                            event, validate=lambda: self._validate_request_auth(generation, epoch), **wait_kwargs,
                        )
                    except _RequestAuthChanged:
                        continue
                    return _RequestReservation(primary, req_id, False, current_url, token, generation, epoch)
                routes = [(primary, False, current_url)]
                if allow_anonymous and authenticated:
                    routes.append((anonymous_limiter, True, current_url))
                delays = []
                for limiter, anonymous, target_url in routes:
                    req_id = limiter.try_acquire(event)
                    if req_id is not None:
                        return _RequestReservation(limiter, req_id, anonymous, target_url, None if anonymous else token, generation, epoch)
                    delays.append(limiter.blocked_for())
                if not wait:
                    return None
                if event_sink is not None:
                    limiter = routes[delays.index(min(delays))][0]
                    delay, reason = limiter.wait_details()
                    reporter.update(delay, reason, limiter.name)
                if event.wait(timeout=min(*delays, 0.5)):
                    raise OperationCancelledError("Операция отменена")

    def _perform_request(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        auto_refresh: bool = True,
        raise_on_404: bool = False,
        cancel_event: Optional[threading.Event] = None,
        auth_token: Optional[str] = None,
        allow_anonymous_fallback: bool = False,
        anonymous_validator: Optional[Callable[[Any], bool]] = None,
        event_sink=None,
        operation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Непосредственное выполнение запроса и обработка ответа."""
        event = cancel_event if cancel_event is not None else self.cancellation_event
        if event.is_set():
            raise OperationCancelledError("Операция отменена")

        url = self._current_api_url(url)
        path = urlparse(url).path
        key = (
            url, str((params or {}).get("volume")), str((params or {}).get("number")),
            str((params or {}).get("branch_id")),
        )
        with self._anonymous_lock:
            allow_anonymous = (
                allow_anonymous_fallback and anonymous_validator is not None and auth_token is None
                and https_origin(url) == self._endpoint.origin
                and path.startswith(urlparse(self.api_url).path) and path.endswith("/chapter")
                and key not in self._anonymous_denied
            )
        limiter = self.rate_limiter
        reserved_route = None
        tried_anonymous = False
        refresh_attempted = False
        wait_kwargs = {"event_sink": event_sink, "operation_id": operation_id} if event_sink is not None else {}

        def reject_anonymous() -> None:
            with self._anonymous_lock:
                self._anonymous_denied.add(key)

        try:
            while True:
                route = reserved_route or self._acquire_request_budget(event, auth_token, allow_anonymous, url, **wait_kwargs)
                assert route is not None
                limiter, req_id, anonymous, target_url = route.limiter, route.req_id, route.anonymous, route.url
                reserved_route = None
                if event.is_set():
                    limiter.release(req_id)
                    raise OperationCancelledError("Операция отменена")

                if anonymous:
                    tried_anonymous = True
                request_generation = route.generation
                get_kwargs: Dict[str, Any] = {"params": params, "timeout": REQUEST_TIMEOUT}
                if auth_token is not None:
                    get_kwargs["auth"] = DomainRestrictedAuth(auth_token, self._allows_bearer)
                try:
                    response = self._get_buffered_response(
                        None, target_url, req_id, event, limiter=limiter, reservation=route, **get_kwargs,
                    )
                except _RequestAuthChanged:
                    continue
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")

                effective_auto_refresh = auto_refresh and auth_token is None and not anonymous and not refresh_attempted
                if response.status_code == 401 and self.token_refresh_callback and effective_auto_refresh:
                    refresh_attempted = True
                    logger.info("Токен недействителен. Попытка обновления...")
                    try:
                        refreshed = self._refresh_token_once(request_generation)
                    finally:
                        if event.is_set():
                            raise OperationCancelledError("Операция отменена")
                    if refreshed:
                        logger.info("Токен обновлен. Повторяем запрос...")
                        reserved_route = self._acquire_request_budget(event, auth_token, allow_anonymous, url, **wait_kwargs)
                        if event.is_set():
                            raise OperationCancelledError("Операция отменена")
                        continue
                    else:
                        logger.warning("Не удалось обновить токен.")

                if (response.status_code == 429 and not anonymous and allow_anonymous and not tried_anonymous
                        and response.headers.get("X-RateLimit-Remaining") == "0" and self.get_token()
                        and self.backpressure.blocked_for() <= 0):
                    reserved_route = self._acquire_request_budget(
                        event, auth_token, allow_anonymous, url, wait=False, **wait_kwargs,
                    )
                    if reserved_route is not None:
                        continue

                if anonymous and 400 <= response.status_code < 500 and response.status_code not in (408, 429):
                    reject_anonymous()
                    allow_anonymous = False
                    if self.get_token():
                        continue

                if response.status_code == 404:
                    if raise_on_404:
                        response.raise_for_status()
                    try:
                        data = response.json()
                    except requests.exceptions.JSONDecodeError:
                        data = {}
                    if event.is_set():
                        raise OperationCancelledError("Операция отменена")
                    return data

                response.raise_for_status()
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                try:
                    data = response.json()
                except requests.exceptions.JSONDecodeError:
                    if not anonymous or not self.get_token():
                        raise
                    reject_anonymous()
                    allow_anonymous = False
                    continue
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                if anonymous and not anonymous_validator(data):
                    reject_anonymous()
                    allow_anonymous = False
                    if self.get_token():
                        continue
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                return data
        except requests.exceptions.RequestException as exc:
            limiters = [limiter]
            if allow_anonymous:
                limiters = [self.anonymous_rate_limiter]
                if self.get_token():
                    limiters.insert(0, self.authenticated_rate_limiter)
            exc._api_rate_limiters = tuple(limiters)
            if isinstance(exc, requests.exceptions.JSONDecodeError):
                logger.warning("Ошибка декодирования JSON ответа для URL: %s", url)
            raise


class ScopedAPI:
    """Адаптер загрузки глав и изображений с локальной отменой."""

    def __init__(self, api: RanobeLibAPI, stop_event: Optional[threading.Event] = None):
        self._api = api
        self._stop = stop_event if stop_event is not None else threading.Event()

    def __getattr__(self, name: str) -> Any:
        try:
            api = object.__getattribute__(self, "_api")
        except AttributeError:
            raise AttributeError(name) from None
        return getattr(api, name)

    @property
    def cancellation_event(self) -> threading.Event:
        return self._stop

    def cancel_pending_requests(self) -> None:
        self._stop.set()

    def reset_cancellation(self) -> None:
        self._stop.clear()

    def make_request(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        if kwargs.get("cancel_event") is None:
            kwargs["cancel_event"] = self._stop
        return self._api.make_request(*args, **kwargs)

    def _retry_request(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("cancel_event") is None:
            kwargs["cancel_event"] = self._stop
        return self._api._retry_request(func, *args, **kwargs)

    def get_chapter_content(
        self,
        slug: str,
        volume: str,
        number: str,
        branch_id: Optional[str] = None,
        event_sink: Optional[Any] = None,
        operation_id: Optional[str] = None,
        raise_on_error: bool = True,
        content_validator: Optional[Callable[[Any], Any]] = None,
    ) -> Dict[str, Any]:
        return RanobeLibAPI.get_chapter_content(
            self,
            slug,
            volume,
            number,
            branch_id,
            event_sink=event_sink,
            operation_id=operation_id,
            raise_on_error=raise_on_error,
            content_validator=content_validator,
        )
