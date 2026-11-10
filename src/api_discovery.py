"""
Определение адреса API из скриптов официального сайта.
"""

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urldefrag, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .settings import USER_DATA_DIR

logger = logging.getLogger(__name__)

SITE_URL = "https://ranobelib.me"
DEFAULT_API_BASE_URL = "https://api.cdnlibs.org/api"
TRUSTED_SCRIPT_ORIGINS = frozenset({SITE_URL})
PROBE_PATH = "/constants?fields%5B%5D=types&fields%5B%5D=status"
DISCOVERY_TIMEOUT = 20.0
API_CACHE_TTL = 3 * 24 * 60 * 60
MAX_SCRIPTS = 8
MAX_HTML_BYTES = 512 * 1024
MAX_SCRIPT_BYTES = 4 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
MAX_API_ADDRESSES = 5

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


def _validate_constants(text: str) -> None:
    payload = json.loads(text)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ValueError("Некорректный ответ API со справочниками")
    for key in ("types", "status"):
        values = data.get(key)
        if not isinstance(values, list) or not values or not all(
            isinstance(item, dict)
            and type(item.get("id")) is int
            and isinstance(item.get("label"), str)
            and isinstance(item.get("site_ids"), list)
            and all(type(site_id) is int for site_id in item["site_ids"])
            for item in values
        ):
            raise ValueError("Неожиданная структура справочников API")
        if not any(3 in item["site_ids"] for item in values):
            raise ValueError("В справочниках API отсутствуют данные для RanobeLIB")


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


def _remember_address(cache: dict, base_url: str, *, discovered: bool) -> None:
    now = time.time()
    cache["active_url"] = base_url
    if discovered:
        cache["checked_at"] = now
    cache["addresses"] = [
        {"base_url": base_url, "last_success_at": now},
        *(entry for entry in cache["addresses"] if entry["base_url"] != base_url),
    ][:MAX_API_ADDRESSES]


def _save_cache(path: str, cache: dict) -> None:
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
        os.replace(tmp_path, path)
    except OSError as exc:
        logger.warning("Не удалось сохранить кэш адреса API: %s", exc)
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def resolve_api_endpoint(
    cancel: threading.Event, cache_path: Optional[str] = None,
    on_discovery_start: Optional[Callable[[], None]] = None, *,
    force_discovery: bool = False,
) -> APIEndpoint:
    """Использует проверенный адрес из JSON-кэша или обнаруживает API на сайте."""
    _check_cancel(cancel)
    path = cache_path if cache_path is not None else os.path.join(USER_DATA_DIR, "api_endpoint.json")
    cache = _load_cache(path) or {"active_url": None, "checked_at": 0, "addresses": []}
    active = cache["active_url"]
    age = time.time() - cache["checked_at"]
    if not force_discovery and active and cache["checked_at"] > 0 and 0 <= age < API_CACHE_TTL:
        _check_cancel(cancel)
        return APIEndpoint(active, "cache")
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
                "Accept": "application/json, text/html, */*",
            }
        )

        def fetch(url: str, max_bytes: int, redirects: bool = True) -> tuple[str, str]:
            origin = https_origin(url)
            if origin is None:
                raise requests.RequestException("Небезопасный URL для обнаружения API")
            for attempt in range(4):
                _check_cancel(cancel)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise requests.Timeout("Превышено время обнаружения API")
                session.cookies.clear()
                with session.get(
                    url, timeout=(min(3.0, remaining), min(5.0, remaining)),
                    stream=True, allow_redirects=False,
                ) as response:
                    _check_cancel(cancel)
                    if 300 <= response.status_code < 400:
                        target = urljoin(url, response.headers.get("Location", ""))
                        if (
                            not redirects or attempt == 3 or not response.headers.get("Location")
                            or https_origin(target) != origin
                        ):
                            raise requests.RequestException("Небезопасное перенаправление при обнаружении API")
                        url = target
                        continue
                    response.raise_for_status()
                    if response.status_code != 200:
                        raise requests.RequestException("Неожиданный статус ответа при обнаружении API")
                    body = bytearray()
                    for chunk in response.iter_content(16 * 1024):
                        _check_cancel(cancel)
                        if time.monotonic() >= deadline:
                            raise requests.Timeout("Превышено время обнаружения API")
                        if len(body) + len(chunk) > max_bytes:
                            raise requests.RequestException("Ответ при обнаружении API превышает допустимый размер")
                        body.extend(chunk)
                    _check_cancel(cancel)
                    return body.decode("utf-8"), url
            raise requests.RequestException("Слишком много перенаправлений при обнаружении API")

        attempted = set()

        def temporary_active_failure(exc, base_url) -> bool:
            response = getattr(exc, "response", None)
            return base_url == active and response is not None and response.status_code in (401, 403, 429)

        try:
            base_url = _discover_candidate(fetch)
            attempted.add(base_url)
            text, _ = fetch(base_url + PROBE_PATH, MAX_JSON_BYTES, redirects=False)
            _validate_constants(text)
            _check_cancel(cancel)
            _remember_address(cache, base_url, discovered=True)
            _save_cache(path, cache)
            return APIEndpoint(base_url, "site")
        except (requests.RequestException, ValueError, RecursionError) as exc:
            logger.warning("Не удалось обнаружить API, используется резервный адрес: %s", exc)
            if attempted and temporary_active_failure(exc, base_url):
                _check_cancel(cancel)
                return APIEndpoint(active, "cache")

        candidates = [(entry["base_url"], "cache") for entry in cache["addresses"]]
        candidates.append((DEFAULT_API_BASE_URL, "default"))
        for base_url, source in candidates:
            _check_cancel(cancel)
            if base_url in attempted:
                continue
            attempted.add(base_url)
            deadline = time.monotonic() + DISCOVERY_TIMEOUT
            try:
                text, _ = fetch(base_url + PROBE_PATH, MAX_JSON_BYTES, redirects=False)
                _validate_constants(text)
            except (requests.RequestException, ValueError, RecursionError) as exc:
                if temporary_active_failure(exc, base_url):
                    _check_cancel(cancel)
                    return APIEndpoint(active, "cache")
                logger.debug("Резервный API %s недоступен: %s", base_url, exc)
                continue
            _check_cancel(cancel)
            _remember_address(cache, base_url, discovered=False)
            _save_cache(path, cache)
            return APIEndpoint(base_url, source)
    _check_cancel(cancel)
    raise requests.RequestException("Не удалось найти доступный API: адрес сайта и резервные адреса не работают")
