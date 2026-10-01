"""
Сервисный слой для работы с метаданными новелл и вспомогательные функции.
"""

from dataclasses import dataclass
import hashlib
import html as html_lib
import re
import threading
from typing import Any, Dict, Mapping, Optional, Tuple

import requests

from .api import OperationCancelledError, RanobeLibAPI


class NovelServiceError(Exception):
    """Базовое исключение для ошибок сервиса новелл."""


class NovelNotFoundError(NovelServiceError):
    """Исключение: новелла не найдена (HTTP 404 или отсутствие данных)."""

    def __init__(self, slug: str, message: Optional[str] = None):
        self.slug = slug
        super().__init__(message or f"Новелла '{slug}' не найдена или не содержит данных")


class LicensedContentError(NovelServiceError):
    """Исключение: контент новеллы лицензирован в РФ и недоступен."""

    def __init__(
        self,
        slug: str,
        novel_info: Optional[Mapping[str, Any]] = None,
        message: Optional[str] = None,
    ):
        self.slug = slug
        self.novel_info = novel_info or {}
        super().__init__(
            message
            or f"Новелла '{slug}' лицензирована в РФ и недоступна для скачивания"
        )


NovelLicensedError = LicensedContentError


class NoChaptersError(NovelServiceError):
    """Исключение: у новеллы нет доступных глав."""

    def __init__(
        self,
        slug: str,
        novel_info: Optional[Mapping[str, Any]] = None,
        message: Optional[str] = None,
    ):
        self.slug = slug
        self.novel_info = novel_info or {}
        super().__init__(message or f"У новеллы '{slug}' нет доступных глав")


class NovelLoadError(NovelServiceError):
    """Исключение: ошибка загрузки данных новеллы (повреждённый ответ или сбой сети/сервера)."""

    def __init__(self, slug: str, message: Optional[str] = None):
        self.slug = slug
        super().__init__(message or f"Ошибка загрузки данных новеллы '{slug}'")


@dataclass(frozen=True)
class NovelLoadResult:
    """Результат загрузки данных новеллы."""

    novel_info: Mapping[str, Any]
    chapters: Tuple[Mapping[str, Any], ...]


class NovelService:
    """Сервис загрузки и валидации данных новеллы."""

    def __init__(self, api: RanobeLibAPI):
        self.api = api

    def load(self, slug: str, cancel_event: Optional[threading.Event] = None) -> NovelLoadResult:
        """Загрузка метаданных и списка глав новеллы по slug."""
        if not isinstance(slug, str) or not slug.strip():
            raise ValueError("slug must not be empty")

        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelledError("Операция отменена")

        clean_slug = slug.strip()

        kwargs: Dict[str, Any] = {"raise_on_error": True}
        if cancel_event is not None:
            kwargs["cancel_event"] = cancel_event

        try:
            novel_info = self.api.get_novel_info(clean_slug, **kwargs)
        except OperationCancelledError:
            raise
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else 0
            if status == 404:
                raise NovelNotFoundError(clean_slug) from e
            if status == 403:
                raise NovelLoadError(clean_slug, f"Доступ к новелле '{clean_slug}' ограничен (HTTP 403)") from e
            raise NovelLoadError(clean_slug, f"HTTP-ошибка при загрузке новеллы '{clean_slug}': {e}") from e
        except requests.exceptions.RequestException as e:
            raise NovelLoadError(clean_slug, f"Сетевая ошибка при загрузке новеллы '{clean_slug}': {e}") from e
        except Exception as e:
            raise NovelLoadError(clean_slug, f"Непредвиденная ошибка при загрузке метаданных '{clean_slug}': {e}") from e

        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelledError("Операция отменена")

        if not isinstance(novel_info, Mapping):
            raise NovelLoadError(clean_slug, f"Некорректный формат ответа метаданных для '{clean_slug}'")

        if not novel_info:
            raise NovelNotFoundError(clean_slug)

        if not novel_info.get("id"):
            raise NovelLoadError(clean_slug, f"Ответ метаданных для '{clean_slug}' не содержит идентификатора новеллы")

        try:
            chapters = self.api.get_novel_chapters(clean_slug, **kwargs)
        except OperationCancelledError:
            raise
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else 0
            if status == 404:
                raise NovelNotFoundError(clean_slug) from e
            if status == 403:
                raise NovelLoadError(clean_slug, f"Доступ к главам новеллы '{clean_slug}' ограничен (HTTP 403)") from e
            raise NovelLoadError(clean_slug, f"HTTP-ошибка при загрузке глав новеллы '{clean_slug}': {e}") from e
        except requests.exceptions.RequestException as e:
            raise NovelLoadError(clean_slug, f"Сетевая ошибка при загрузке глав новеллы '{clean_slug}': {e}") from e
        except Exception as e:
            raise NovelLoadError(clean_slug, f"Непредвиденная ошибка при загрузке глав '{clean_slug}': {e}") from e

        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelledError("Операция отменена")

        if not isinstance(chapters, (list, tuple)):
            raise NovelLoadError(clean_slug, f"Некорректный формат списка глав для '{clean_slug}'")

        if any(not isinstance(chapter, Mapping) for chapter in chapters):
            raise NovelLoadError(clean_slug, f"Некорректная структура элемента главы для '{clean_slug}'")

        if not chapters:
            if novel_info.get("is_licensed") is True:
                raise LicensedContentError(clean_slug, novel_info=novel_info)
            raise NoChaptersError(clean_slug, novel_info=novel_info)

        chapters_tuple = tuple(dict(ch) for ch in chapters)
        novel_info_dict = dict(novel_info)

        return NovelLoadResult(novel_info=novel_info_dict, chapters=chapters_tuple)


def clean_novel_title(raw_title: Optional[str]) -> str:
    """Очистка названия новеллы: декодирование HTML-сущностей и удаление суффикса (Новелла)/(Novel)."""
    if not raw_title:
        return ""
    text = str(raw_title)
    for _ in range(5):
        unescaped = html_lib.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    return re.sub(r"\s*\((?:Новелла|Novel)\)\s*$", "", text, flags=re.IGNORECASE).strip()


def format_novel_title(novel_info: Mapping[str, Any]) -> str:
    """Форматирование названия новеллы для отображения."""
    if not isinstance(novel_info, (dict, Mapping)):
        return "Без названия"

    rus = clean_novel_title(novel_info.get("rus_name"))
    eng = clean_novel_title(novel_info.get("eng_name"))

    return rus or eng or clean_novel_title(novel_info.get("name")) or "Без названия"


def get_novel_title_parts(
    novel_info: Optional[Mapping[str, Any]],
) -> Tuple[str, Optional[str]]:
    """Возвращает основное (русское) и вторичное (английское) название новеллы."""
    if not isinstance(novel_info, (dict, Mapping)):
        return ("Без названия", None)

    rus = clean_novel_title(novel_info.get("rus_name"))
    eng = clean_novel_title(novel_info.get("eng_name"))
    name = clean_novel_title(novel_info.get("name"))

    if rus and eng and rus.lower() != eng.lower():
        return (rus, eng)

    main = rus or eng or name or "Без названия"
    return (main, None)


def get_novel_display_name(
    novel_info: Optional[Mapping[str, Any]] = None,
    *,
    fallback_id: Optional[Any] = None,
) -> str:
    """Получение отображаемого названия новеллы с автоматическим fallback на ID."""
    title = format_novel_title(novel_info) if novel_info else ""
    if not title or title == "Без названия":
        nid = ""
        if fallback_id is not None and str(fallback_id).strip():
            nid = str(fallback_id).strip()
        elif isinstance(novel_info, (dict, Mapping)):
            raw_id = novel_info.get("id")
            if raw_id is not None and str(raw_id).strip():
                nid = str(raw_id).strip()

        if nid:
            return f"Новелла {nid}"
        return "Без названия"

    return title


SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]")


def safe_novel_id(novel_id: Any) -> str:
    """Санитаризация novel_id для безопасного использования в файловой системе."""
    raw = str(novel_id).strip()
    if not raw:
        return "unknown"
    if not SAFE_ID_RE.search(raw) and len(raw) <= 64:
        return raw

    sanitized = SAFE_ID_RE.sub("_", raw)[:54]
    hash_suffix = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    return f"{sanitized}_{hash_suffix}"


def extract_summary_html(
    novel_info_or_summary: Any,
    parser: Optional[Any] = None,
    default_text: str = "",
) -> str:
    """Единое извлечение и нормализация описания новеллы в чистый HTML."""
    if isinstance(novel_info_or_summary, Mapping) and novel_info_or_summary.get("type") == "doc":
        raw_summary = novel_info_or_summary
    elif isinstance(novel_info_or_summary, Mapping):
        raw_summary = novel_info_or_summary.get("summary")
    else:
        raw_summary = novel_info_or_summary

    if not raw_summary:
        return default_text

    summary_html = ""
    if isinstance(raw_summary, Mapping):
        if raw_summary.get("type") == "doc" and raw_summary.get("content"):
            if parser is not None and hasattr(parser, "json_to_html"):
                summary_html = parser.json_to_html(raw_summary["content"], [])
            else:
                summary_html = html_lib.escape(str(raw_summary).strip())
        else:
            summary_html = html_lib.escape(str(raw_summary).strip())
    else:
        summary_html = html_lib.escape(str(raw_summary).strip())

    summary_html = summary_html.strip()
    summary_html = re.sub(r"^(?:<br\s*/?>\s*)+", "", summary_html, flags=re.IGNORECASE)
    return summary_html or default_text


def get_chapter_norm_key(chapter: Any) -> Tuple[str, str]:
    """Возвращает нормализованный ключ главы (volume, number) в виде кортежа строк."""
    if not isinstance(chapter, Mapping):
        return ("0", "0")
    vol_str = str(chapter.get("volume", "0"))
    num_str = str(chapter.get("number", "0"))
    return (vol_str, num_str)


def count_unique_chapters(chapters_data: Optional[Any]) -> int:
    """Подсчет количества уникальных глав по правилам нормализации списка глав (volume, number)."""
    if not chapters_data:
        return 0
    unique_keys = set()
    for raw_ch in chapters_data:
        if isinstance(raw_ch, Mapping):
            unique_keys.add(get_chapter_norm_key(raw_ch))
    return len(unique_keys)

