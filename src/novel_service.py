"""
Сервисный слой для работы с метаданными новелл и вспомогательные функции.
"""

from dataclasses import dataclass
import html as html_lib
import re
from typing import Any, Mapping, Optional, Tuple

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

    def load(self, slug: str) -> NovelLoadResult:
        """Загрузка метаданных и списка глав новеллы по slug."""
        if not isinstance(slug, str) or not slug.strip():
            raise ValueError("slug must not be empty")

        clean_slug = slug.strip()

        try:
            novel_info = self.api.get_novel_info(clean_slug, raise_on_error=True)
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

        if not isinstance(novel_info, Mapping):
            raise NovelLoadError(clean_slug, f"Некорректный формат ответа метаданных для '{clean_slug}'")

        if not novel_info:
            raise NovelNotFoundError(clean_slug)

        if not novel_info.get("id"):
            raise NovelLoadError(clean_slug, f"Ответ метаданных для '{clean_slug}' не содержит идентификатора новеллы")

        try:
            chapters = self.api.get_novel_chapters(clean_slug, raise_on_error=True)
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


def format_novel_title(
    novel_info: Mapping[str, Any],
    *,
    combine_rus_eng: bool = False,
) -> str:
    """Форматирование названия новеллы для отображения."""
    if not isinstance(novel_info, (dict, Mapping)):
        return "Без названия"

    rus = clean_novel_title(novel_info.get("rus_name"))
    eng = clean_novel_title(novel_info.get("eng_name"))

    if combine_rus_eng and rus and eng and rus.lower() != eng.lower():
        return f"{rus} / {eng}"

    return rus or eng or clean_novel_title(novel_info.get("name")) or "Без названия"
