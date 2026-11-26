"""
Определение и управление адресом API из скриптов официального сайта.
"""

import json
import logging
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional
from urllib.parse import urldefrag, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .events import OperationCancelledError
from .settings import USER_DATA_DIR

logger = logging.getLogger(__name__)

SITE_URL = "https://ranobelib.me"
DEFAULT_API_BASE_URL = "https://api.cdnlibs.org/api"
TRUSTED_SCRIPT_ORIGINS = frozenset({SITE_URL})
DISCOVERY_TIMEOUT = 20.0
API_CACHE_TTL = 3 * 24 * 60 * 60
MAX_SCRIPTS = 8
MAX_HTML_BYTES = 512 * 1024
MAX_SCRIPT_BYTES = 4 * 1024 * 1024
MAX_API_ADDRESSES = 5
MAX_API_RECOVERY_ATTEMPTS = MAX_API_ADDRESSES + 2

_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_API_PATH_RE = re.compile(r"/api(?:/[a-zA-Z0-9_-]+)*")
_BASE_URL_RE = re.compile(
    r'''(?:["']baseUrl["']\s*,\s*|(?:\bbaseUrl|["']baseUrl["'])\s*[:=]\s*)'''
    r'''(["'])(https?:[^"'<>\s]+)\1'''
)
_JS_IMPORT_RE = re.compile(
    r'''(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)["']([^"'\s]+\.js(?:\?[^"'\s]*)?)["']'''
)


@dataclass(frozen=True)
class APIEndpoint:
    base_url: str
    source: str
    discovered_at: float = field(default=0, compare=False)

    @property
    def origin(self) -> Optional[str]:
        return https_origin(self.base_url)


class DiscoveryCancelledError(Exception):
    """Отмена не должна приводить к выбору резервного адреса или обновлению кэша."""


def https_origin(url: str) -> Optional[str]:
    """Возвращает нормализованный HTTPS-адрес сервера, отклоняя неоднозначные и небезопасные URL."""
    if not isinstance(url, str) or not url or len(url) > 4096:
        return None
    if "\\" in url or any(ord(char) <= 32 or ord(char) >= 127 for char in url):
        return None
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        labels = host.split(".")
        if (
            parts.scheme != "https"
            or parts.port not in (None, 443)
            or parts.username is not None
            or parts.password is not None
            or len(host) > 253
            or len(labels) < 2
            or any(not _HOST_LABEL_RE.fullmatch(label) for label in labels)
            or not re.search(r"[a-z]", labels[-1])
            or labels[-1] in {"localhost", "local", "internal", "lan", "home"}
        ):
            return None
        return f"https://{host}"
    except ValueError:
        return None


def normalize_api_base_url(url: str) -> str:
    origin = https_origin(url)
    if origin is None:
        raise ValueError("Небезопасный базовый адрес API")
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if "?" in url or "#" in url or not _API_PATH_RE.fullmatch(path):
        raise ValueError("Некорректный базовый путь API")
    return origin + path


def _script_url(reference: str, base: str) -> Optional[str]:
    try:
        url = urldefrag(urljoin(base, reference))[0]
        if https_origin(url) not in TRUSTED_SCRIPT_ORIGINS:
            return None
        return url if urlsplit(url).path.endswith(".js") else None
    except ValueError:
        return None


def extract_api_base_urls(script: str) -> set[str]:
    candidates = set()
    for match in _BASE_URL_RE.finditer(script):
        try:
            candidates.add(normalize_api_base_url(match.group(2).replace(r"\/", "/")))
        except ValueError:
            continue
    return candidates


def _check_cancel(cancel: threading.Event) -> None:
    if cancel.is_set():
        raise DiscoveryCancelledError()


def _discover_candidate(fetch) -> str:
    html, page_url = fetch(SITE_URL, MAX_HTML_BYTES)
    tags = BeautifulSoup(html, "html.parser").select(
        'script[src], link[rel~="modulepreload"][href], link[rel~="preload"][as="script"][href]'
    )
    urls = (_script_url(tag.get("src") or tag.get("href"), page_url) for tag in tags)
    queue = list(dict.fromkeys(url for url in urls if url))
    seen = set()
    while queue and len(seen) < MAX_SCRIPTS:
        queue.sort(key=lambda url: not urlsplit(url).path.rsplit("/", 1)[-1].startswith("common-"))
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            text, final_url = fetch(url, MAX_SCRIPT_BYTES)
        except (requests.RequestException, UnicodeError) as exc:
            logger.debug("Не удалось прочитать скрипт сайта %s: %s", url, exc)
            continue
        candidates = extract_api_base_urls(text)
        if len(candidates) > 1:
            raise requests.RequestException("В скрипте сайта найдено несколько базовых адресов API")
        if candidates:
            return candidates.pop()
        for reference in _JS_IMPORT_RE.findall(text):
            imported = _script_url(reference, final_url)
            if imported and imported not in seen and imported not in queue:
                queue.append(imported)
    raise requests.RequestException("Базовый адрес API не найден в скриптах сайта")


def _timestamp(value) -> float:
    return value if type(value) in (int, float) and 0 < value <= time.time() else 0


def _load_cache(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as file:
            record = json.loads(file.read(64 * 1024))
        if (
            not isinstance(record, dict)
            or type(record.get("version")) is not int
            or record["version"] != 2
        ):
            return None
        if record.get("site_url") != SITE_URL:
            return None
        if not isinstance(record.get("addresses"), list):
            return None
        addresses = {}
        for entry in record["addresses"]:
            if not isinstance(entry, dict):
                continue
            try:
                base_url = normalize_api_base_url(entry.get("base_url"))
            except ValueError:
                continue
            last_success = _timestamp(entry.get("last_success_at"))
            addresses[base_url] = max(addresses.get(base_url, 0), last_success)
        if not addresses:
            return None
        try:
            active = normalize_api_base_url(record.get("active_url"))
        except ValueError:
            active = None
        if active not in addresses:
            active = None
        ordered = sorted(addresses, key=lambda url: (url == active, addresses[url]), reverse=True)
        return {
            "active_url": active, "checked_at": _timestamp(record.get("checked_at")),
            "addresses": [{"base_url": url, "last_success_at": addresses[url]} for url in ordered[:MAX_API_ADDRESSES]],
        }
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _remember_address(cache: dict, base_url: str) -> None:
    now = time.time()
    cache["active_url"] = base_url
    cache["addresses"] = [
        {"base_url": base_url, "last_success_at": now},
        *(entry for entry in cache["addresses"] if entry["base_url"] != base_url),
    ][:MAX_API_ADDRESSES]


def _save_cache(path: str, cache: dict, cancel: threading.Event) -> None:
    _check_cancel(cancel)
    record = {"version": 2, "site_url": SITE_URL, **cache}
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(
            dir=os.path.dirname(os.path.abspath(path)), prefix="api_endpoint_", suffix=".tmp"
        )
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(record, file)
            file.flush()
            os.fsync(file.fileno())
        _check_cancel(cancel)
        os.replace(tmp_path, path)
    except OSError as exc:
        logger.warning("Не удалось сохранить кэш адреса API: %s", exc)
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def confirm_api_endpoint(
    endpoint: APIEndpoint, cancel: threading.Event, cache_path: Optional[str] = None,
) -> None:
    """Сохраняет адрес только после принятого ответа реального запроса к API."""
    _check_cancel(cancel)
    base_url = normalize_api_base_url(endpoint.base_url)
    path = cache_path if cache_path is not None else os.path.join(USER_DATA_DIR, "api_endpoint.json")
    cache = _load_cache(path) or {"active_url": None, "checked_at": 0, "addresses": []}
    _remember_address(cache, base_url)
    if endpoint.source == "site":
        cache["checked_at"] = _timestamp(endpoint.discovered_at)
    _check_cancel(cancel)
    _save_cache(path, cache, cancel)


def resolve_api_endpoint(
    cancel: threading.Event, cache_path: Optional[str] = None,
    on_discovery_start: Optional[Callable[[], None]] = None, *,
    force_discovery: bool = False,
    excluded_urls: Optional[set[str]] = None,
    allow_discovery: bool = True,
) -> APIEndpoint:
    """Выбирает безопасный адрес, не проверяя ненужные для загрузки маршруты API."""
    _check_cancel(cancel)
    path = cache_path if cache_path is not None else os.path.join(USER_DATA_DIR, "api_endpoint.json")
    cache = _load_cache(path) or {"active_url": None, "checked_at": 0, "addresses": []}
    active = cache["active_url"]
    excluded = set(excluded_urls or ())
    age = time.time() - cache["checked_at"]
    if (not force_discovery and active and active not in excluded
            and cache["checked_at"] > 0 and 0 <= age < API_CACHE_TTL):
        _check_cancel(cancel)
        return APIEndpoint(active, "cache")
    if allow_discovery:
        _check_cancel(cancel)
        if on_discovery_start is not None:
            on_discovery_start()
        deadline = time.monotonic() + DISCOVERY_TIMEOUT
        with requests.Session() as session:
            session.trust_env = False
            session.auth = None
            session.headers.pop("Authorization", None)
            session.headers.pop("Cookie", None)
            session.headers.update(
                {
                    "User-Agent": "Mozilla/5.0",
                    "Origin": SITE_URL,
                    "Referer": SITE_URL + "/",
                    "Site-Id": "3",
                    "Accept": "text/html, application/javascript, */*",
                }
            )

            def fetch(url: str, max_bytes: int) -> tuple[str, str]:
                origin = https_origin(url)
                if origin is None:
                    raise requests.RequestException("Небезопасный URL для определения адреса API")
                for attempt in range(4):
                    _check_cancel(cancel)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise requests.Timeout("Превышено время определения адреса API")
                    session.cookies.clear()
                    with session.get(
                        url, timeout=(min(3.0, remaining), min(5.0, remaining)),
                        stream=True, allow_redirects=False,
                    ) as response:
                        _check_cancel(cancel)
                        if 300 <= response.status_code < 400:
                            target = urljoin(url, response.headers.get("Location", ""))
                            if (
                                attempt == 3 or not response.headers.get("Location")
                                or https_origin(target) != origin
                            ):
                                raise requests.RequestException("Небезопасное перенаправление при определении адреса API")
                            url = target
                            continue
                        response.raise_for_status()
                        if response.status_code != 200:
                            raise requests.RequestException("Неожиданный статус ответа при определении адреса API")
                        body = bytearray()
                        for chunk in response.iter_content(16 * 1024):
                            _check_cancel(cancel)
                            if time.monotonic() >= deadline:
                                raise requests.Timeout("Превышено время определения адреса API")
                            if len(body) + len(chunk) > max_bytes:
                                raise requests.RequestException("Ответ при определении адреса API превышает допустимый размер")
                            body.extend(chunk)
                        _check_cancel(cancel)
                        return body.decode("utf-8"), url
                raise requests.RequestException("Слишком много перенаправлений при определении адреса API")

            try:
                base_url = _discover_candidate(fetch)
                _check_cancel(cancel)
                if base_url not in excluded:
                    return APIEndpoint(base_url, "site", discovered_at=time.time())
                logger.debug("Адрес API с сайта уже отказал в текущем запуске: %s", base_url)
            except (requests.RequestException, ValueError, RecursionError) as exc:
                logger.warning("Не удалось получить адрес API с сайта: %s", exc)

    candidates = [(entry["base_url"], "cache") for entry in cache["addresses"]]
    candidates.append((DEFAULT_API_BASE_URL, "default"))
    for base_url, source in candidates:
        _check_cancel(cancel)
        try:
            base_url = normalize_api_base_url(base_url)
        except ValueError:
            continue
        if base_url not in excluded:
            return APIEndpoint(base_url, source)
    _check_cancel(cancel)
    raise requests.RequestException("Не удалось подобрать адрес API: все известные адреса уже недоступны")


class APIEndpointManager:
    """Состояние, подтверждение и восстановление адреса одного экземпляра API."""

    def __init__(self):
        self._endpoint = APIEndpoint(DEFAULT_API_BASE_URL, "default")
        self._initialized = False
        self._cache_path: Optional[str] = None
        self._confirmed: Optional[APIEndpoint] = None
        self._recovery_attempted = False
        self._failed: set[str] = set()
        self._previous: tuple[str, ...] = ()
        self._lock = threading.Lock()

    @property
    def current(self) -> APIEndpoint:
        return self._endpoint

    @property
    def initialized(self) -> bool:
        return self._initialized

    @contextmanager
    def _locked(self, cancel: threading.Event) -> Iterator[None]:
        try:
            while not self._lock.acquire(timeout=0.1):
                _check_cancel(cancel)
            try:
                _check_cancel(cancel)
                yield
            finally:
                self._lock.release()
        except DiscoveryCancelledError as exc:
            raise OperationCancelledError("Операция отменена") from exc

    def initialize(
        self, cancel: threading.Event, cache_path: Optional[str] = None, *,
        on_discovery_start: Optional[Callable[[], None]] = None,
    ) -> APIEndpoint:
        with self._locked(cancel):
            if not self._initialized:
                endpoint = resolve_api_endpoint(cancel, cache_path, on_discovery_start=on_discovery_start)
                _check_cancel(cancel)
                self._endpoint, self._cache_path, self._initialized = endpoint, cache_path, True
                if endpoint.source != "cache":
                    logger.info(
                        "Адрес API определён: %s (источник: %s)", endpoint.base_url,
                        {"site": "сайт", "default": "адрес по умолчанию"}.get(endpoint.source, endpoint.source),
                    )
            return self._endpoint

    def current_url(self, url: str) -> str:
        base = self._endpoint.base_url
        for previous in sorted((base, *self._previous), key=len, reverse=True):
            if url == previous or url.startswith((previous + "/", previous + "?")):
                return base + url[len(previous):]
        return url

    def snapshot(self, url: str, cancel: threading.Event) -> tuple[APIEndpoint, str]:
        with self._locked(cancel):
            return self._endpoint, self.current_url(url)

    def recover(
        self, url: str, failed_endpoint: APIEndpoint, cancel: threading.Event, *, site_only: bool = False,
    ) -> Optional[str]:
        base = failed_endpoint.base_url
        if not self._initialized or not (url == base or url.startswith((base + "/", base + "?"))):
            return None
        with self._locked(cancel):
            if self._endpoint is not failed_endpoint:
                if site_only and self._endpoint.source != "site":
                    return None
                return self.current_url(url) if base in self._previous else None
            if base in self._failed or len(self._failed) >= MAX_API_RECOVERY_ATTEMPTS:
                return None
            excluded = self._failed | {base}
            allow_discovery = not self._recovery_attempted
            if site_only and not allow_discovery:
                return None
            logger.warning(
                "Повторное определение адреса API..."
                if allow_discovery else "Резервный адрес API недоступен. Выбор следующего адреса..."
            )
            error = None
            try:
                endpoint = resolve_api_endpoint(
                    cancel, self._cache_path, force_discovery=True,
                    excluded_urls=excluded, allow_discovery=allow_discovery,
                )
            except requests.RequestException as exc:
                endpoint, error = None, exc
            _check_cancel(cancel)
            self._recovery_attempted = True
            if site_only and (endpoint is None or endpoint.source != "site"):
                return None
            self._failed.add(base)
            if endpoint is None:
                logger.warning("Не удалось восстановить API: %s", error)
                return None
            if endpoint.base_url in excluded:
                logger.warning("Повторно выбран ранее недоступный адрес API: %s", endpoint.base_url)
                return None
            self._previous = (*self._previous, base)
            self._endpoint = endpoint
            logger.info("Выбран новый адрес API: %s", endpoint.base_url)
            return endpoint.base_url + url[len(base):]

    def confirm(self, endpoint: Optional[APIEndpoint], response_url: str, cancel: threading.Event) -> None:
        if not self._initialized or endpoint is not self._endpoint or self._confirmed is endpoint:
            return
        base = endpoint.base_url
        if (https_origin(response_url) != endpoint.origin
                or not (response_url == base or response_url.startswith((base + "/", base + "?")))):
            return
        with self._locked(cancel):
            if self._endpoint is endpoint and self._confirmed is not endpoint:
                confirm_api_endpoint(endpoint, cancel, self._cache_path)
                _check_cancel(cancel)
                self._confirmed = endpoint
