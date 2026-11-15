"""
Модуль для обработки и подготовки контента новеллы
"""

import ast
import html as html_lib
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from bs4 import BeautifulSoup, Tag

from .api import OperationCancelledError, RanobeLibAPI
from .branches import (
    extract_branch_id,
    extract_team_names,
    find_branch,
    format_chapter_count,
    format_team_names,
    normalize_volume_key,
    parse_chapter_number,
    parse_volume_number,
)
from .cache import ChapterCache, extract_local_image_filename, valid_image_basename
from .events import (
    ChapterProgressEvent,
    ChapterSkippedEvent,
    EventLevel,
    EventSink,
    ImageWarningEvent,
    MessageEvent,
    NULL_EVENT_SINK,
    SafeEventSink,
    StageEvent,
    ensure_operation_id,
)
from .img import ImageHandler
from .novel_service import (
    extract_summary_html,
    format_novel_title,
)
from .parser import RanobeLibParser
from .settings import DownloadOptions, settings

logger = logging.getLogger(__name__)

_SAVE_BATCH_SIZE = 20
_MULTI_SPACE_RE = re.compile(r" +")
IMAGE_DOWNLOAD_WORKERS = 8


class IncompleteDownloadError(RuntimeError):
    """Исключение при неполной загрузке глав пакета."""
    pass


def _is_meaningful_html(html: Optional[str]) -> bool:
    """Проверяет, содержит ли HTML содержательный контент (текст или валидные изображения)."""
    if not isinstance(html, str) or not html.strip():
        return False
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.find_all(["head", "script", "style", "template"]):
        tag.decompose()
    container = soup.body if soup.body is not None else soup
    for img in container.find_all("img"):
        if isinstance(img, Tag):
            src = img.get("src")
            if isinstance(src, str) and src.strip():
                return True
    return bool(container.get_text(strip=True))


def without_images(content: str) -> str:
    """Удаляет теги <img> из HTML, сохраняя текст и подписи (например, <figcaption>)."""
    if not isinstance(content, str) or "<img" not in content.lower():
        return content
    soup = BeautifulSoup(content, "lxml")
    for image in soup.find_all("img"):
        image.decompose()
    return (soup.body or soup).decode_contents()


def _is_malformed_cached_dict(cached_html: str) -> bool:
    """Проверяет, не является ли кэш старым строковым артефактом Python-словаря TipTap."""
    stripped = cached_html.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return False
    data = None
    try:
        data = json.loads(stripped)
    except Exception:
        try:
            data = ast.literal_eval(stripped)
        except Exception:
            return False
    return (
        isinstance(data, dict)
        and data.get("type") == "doc"
        and not data.get("content")
    )


def extract_image_filenames_from_html(html: str) -> List[str]:
    """Извлечение всех безопасных имён файлов изображений из тегов <img> HTML-разметки."""
    if not html or "<img" not in html.lower():
        return []

    names: List[str] = []
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.find_all("img"):
        filename = extract_local_image_filename(tag.get("src"), prefix="images/")
        if filename:
            names.append(filename)

    return list(dict.fromkeys(names))


def extract_referenced_image_filenames(
    prepared_chapters: Sequence[Mapping[str, Any]],
    cover_filename: Optional[str] = None,
) -> Set[str]:
    """Сбор всех используемых имён файлов изображений из подготовленных глав и обложки."""
    filenames: Set[str] = set()
    if cover_filename and valid_image_basename(cover_filename):
        filenames.add(cover_filename)
    for prep in prepared_chapters:
        html_content = prep.get("html", "") or ""
        filenames.update(extract_image_filenames_from_html(html_content))
    return filenames


class FileManager:
    """Управление файлами и директориями."""

    _WINDOWS_RESERVED = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    _MAX_STEM_UTF8_BYTES = 200

    def __init__(self, options: DownloadOptions, cache_dir: str):
        self.options = options
        self.cache_dir = cache_dir
        self.override_image_folder = None

    def prepare_dirs(self, novel_id: Any) -> Tuple[str, str]:
        """Подготовка каталога загрузок и временного каталога."""
        downloads_dir = settings.get("save_directory")
        os.makedirs(downloads_dir, exist_ok=True)
        
        if self.override_image_folder:
            return downloads_dir, self.override_image_folder
            
        temp_dir = self.cache_dir
        os.makedirs(temp_dir, exist_ok=True)
        image_folder = ChapterCache.resolve_image_dir(
            temp_dir, novel_id, is_cached=self.options.cache_chapters
        )
        return downloads_dir, image_folder

    def _sanitize_stem(self, title: str, *, name_suffix: str = "") -> str:
        """Очистка имени файла от запрещенных символов и ограничение длины с защищенным суффиксом."""
        clean_suffix = re.sub(r'[\\/*?:"<>|\x00-\x1f]', "", name_suffix)
        if clean_suffix:
            has_leading_space = clean_suffix.startswith(" ")
            clean_suffix = re.sub(r"\s+", " ", clean_suffix).rstrip(" .")
            if has_leading_space and not clean_suffix.startswith(" "):
                clean_suffix = f" {clean_suffix}"
        else:
            clean_suffix = ""

        suffix_bytes = len(clean_suffix.encode("utf-8"))
        max_title_bytes = self._MAX_STEM_UTF8_BYTES - suffix_bytes
        if max_title_bytes < 1:
            raise ValueError(
                f"Суффикс имени файла слишком длинный ({suffix_bytes} байт) "
                f"и не оставляет места для названия в лимите {self._MAX_STEM_UTF8_BYTES} байт."
            )

        clean_title = re.sub(r'[\\/*?:"<>|\x00-\x1f]', "", title)
        clean_title = re.sub(r"\s+", " ", clean_title).strip(" .")
        clean_title = clean_title or "Без названия"

        encoded_title = clean_title.encode("utf-8")
        if len(encoded_title) > max_title_bytes:
            truncated = encoded_title[:max_title_bytes].decode("utf-8", errors="ignore").strip(" .")
            clean_title = truncated or encoded_title[:max_title_bytes].decode("utf-8", errors="ignore")
            if not clean_title:
                raise ValueError("Суффикс имени файла не оставляет места для названия.")

        stem = f"{clean_title}{clean_suffix}"
        if stem.split(".")[0].upper() in self._WINDOWS_RESERVED:
            if len(f"_{stem}".encode("utf-8")) > self._MAX_STEM_UTF8_BYTES:
                allowed_title_bytes = max_title_bytes - 1
                if allowed_title_bytes < 1:
                    raise ValueError("Суффикс имени файла не оставляет места для названия.")
                truncated = encoded_title[:allowed_title_bytes].decode("utf-8", errors="ignore").strip(" .")
                clean_title = truncated or encoded_title[:allowed_title_bytes].decode("utf-8", errors="ignore")
                if not clean_title:
                    raise ValueError("Суффикс имени файла не оставляет места для названия.")
            stem = f"_{clean_title}{clean_suffix}"
        return stem or "Без названия"

    def prepare_novel_directory(
        self,
        novel_title: str,
        save_dir: Optional[str] = None,
    ) -> str:
        """Подготовка каталога для сохранения файлов конкретной новеллы."""
        downloads_dir = save_dir if save_dir else settings.get("save_directory")
        stem = self._sanitize_stem(novel_title)
        target_dir = os.path.join(downloads_dir, stem)

        real_base = os.path.realpath(downloads_dir)
        real_target = os.path.realpath(target_dir)

        norm_base = os.path.normcase(real_base)
        norm_target = os.path.normcase(real_target)

        try:
            common = os.path.commonpath([norm_base, norm_target])
        except ValueError as exc:
            raise ValueError(
                f"Недопустимый каталог для сохранения новеллы '{target_dir}': {exc}"
            ) from exc

        if common != norm_base or norm_target == norm_base:
            raise ValueError(
                f"Каталог новеллы '{target_dir}' должен находиться внутри базового каталога '{downloads_dir}'."
            )

        if os.path.exists(target_dir) and not os.path.isdir(target_dir):
            raise OSError(f"Путь '{target_dir}' уже существует и является файлом, а не каталогом.")

        try:
            os.makedirs(target_dir, exist_ok=True)
        except OSError as exc:
            raise OSError(f"Не удалось создать каталог для новеллы '{target_dir}': {exc}") from exc

        if not os.path.isdir(target_dir):
            raise OSError(f"Каталог новеллы не был создан: '{target_dir}'.")

        return target_dir

    def get_safe_filename(
        self,
        title: str,
        extension: str,
        save_dir: Optional[str] = None,
        *,
        name_suffix: str = "",
    ) -> str:
        """Создание безопасного имени файла и обеспечение его уникальности."""
        downloads_dir = save_dir if save_dir else settings.get("save_directory")
        os.makedirs(downloads_dir, exist_ok=True)
        
        stem = self._sanitize_stem(title, name_suffix=name_suffix)
        
        for counter in range(0, 1000):
            suffix = "" if counter == 0 else f" ({counter})"
            path = os.path.join(downloads_dir, f"{stem}{suffix}.{extension}")
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                continue
            os.close(fd)
            return path
            
        raise OSError(f"Не удалось подобрать уникальное имя для «{stem}»")

    @contextmanager
    def safe_filename_context(
        self,
        title: str,
        extension: str,
        save_dir: Optional[str] = None,
        *,
        name_suffix: str = "",
    ):
        """Контекстный менеджер для безопасного создания файла с удалением при ошибке."""
        path = self.get_safe_filename(title, extension, save_dir, name_suffix=name_suffix)
        try:
            yield path
        except Exception:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise


class MetadataExtractor:
    """Извлечение метаданных о новелле."""
    
    _cache_lock = threading.Lock()
    _volumes_count_cache: "OrderedDict[Any, int]" = OrderedDict()
    _MAX_CACHED_VOLUMES = 20

    def __init__(self, parser: RanobeLibParser, api: RanobeLibAPI):
        self.parser = parser
        self.api = api

    @classmethod
    def clear_cache(cls, novel_id: Any) -> None:
        with cls._cache_lock:
            cls._volumes_count_cache.pop(novel_id, None)

    def extract_title_author_summary(self, novel_info: Dict[str, Any]) -> Tuple[str, str, str, List[str]]:
        """Получение метаданных из информации о новелле."""
        title = format_novel_title(novel_info)

        author = ""
        if novel_info.get("authors"):
            author = novel_info["authors"][0].get("name", "")

        summary = extract_summary_html(novel_info, parser=self.parser)

        genres: List[str] = []
        if novel_info.get("genres"):
            genres.extend([g.get("name") for g in novel_info["genres"]])
        if novel_info.get("tags"):
            genres.extend([g.get("name") for g in novel_info["tags"]])

        return title, author, summary, genres

    def extract_year(self, novel_info: Dict[str, Any]) -> str | None:
        """Попытка извлечения года публикации."""
        release_raw = novel_info.get("releaseDateString")
        if release_raw:
            m = re.search(r"\d{4}", str(release_raw))
            if m:
                return m.group(0)
        return None

    def get_total_volume_count(
        self,
        novel_info: Dict[str, Any],
        chapters_data: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> int:
        """Возвращает количество уникальных томов во всей новелле."""
        novel_id = novel_info.get("id")
        if chapters_data is None:
            with self._cache_lock:
                if novel_id in self._volumes_count_cache:
                    return self._volumes_count_cache[novel_id]

            slug = novel_info.get("slug_url") or f"{novel_info.get('id')}--{novel_info.get('slug')}"
            try:
                chapters_data = self.api.get_novel_chapters(slug)
            except Exception:
                chapters_data = []

        volumes_set = set()
        for item in chapters_data or []:
            if isinstance(item, Mapping):
                ch = item.get("chapter", item) if isinstance(item.get("chapter"), Mapping) else item
                volumes_set.add(str(ch.get("volume", "0")))

        total_volumes = len(volumes_set)
        if total_volumes == 0:
            total_volumes = 1

        if novel_id is not None:
            with self._cache_lock:
                self._volumes_count_cache.pop(novel_id, None)
                self._volumes_count_cache[novel_id] = total_volumes
                while len(self._volumes_count_cache) > self._MAX_CACHED_VOLUMES:
                    self._volumes_count_cache.popitem(last=False)

        return total_volumes


_PARAGRAPH_BOUNDARY_TAGS = frozenset({
    "p", "div", "hr", "pre",
    "h1", "h2", "h3", "h4", "h5", "h6", "hgroup",
    "figure", "figcaption",
    "blockquote",
    "ul", "ol", "menu",
    "dl", "dt", "dd",
    "table",
    "section", "article", "aside",
    "header", "footer", "nav", "main",
    "details", "summary", "dialog",
    "address", "form", "fieldset",
})


class HtmlProcessor:
    """Обработка HTML контента."""
    
    def __init__(
        self,
        image_handler: ImageHandler,
        parser: RanobeLibParser,
        options: DownloadOptions,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ):
        self.image_handler = image_handler
        self.parser = parser
        self.options = options
        self.event_sink: EventSink = event_sink if event_sink is not None else NULL_EVENT_SINK
        self.operation_id: str = ensure_operation_id(operation_id)

    def process_html_images(
        self,
        soup: BeautifulSoup,
        image_folder: Optional[str],
        branch_id: str,
        executor_factory: Optional[Callable[[], ThreadPoolExecutor]] = None,
    ) -> None:
        """Обработка HTML-контента: скачивание изображений, обновление путей и обработка дубликатов."""
        event = self.image_handler.api.cancellation_event
        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        if not self.options.download_images:
            for img in soup.find_all("img"):
                if isinstance(img, Tag):
                    img.decompose()
            return

        if not image_folder:
            for img in soup.find_all("img"):
                if isinstance(img, Tag):
                    img.insert_before(soup.new_tag("br"))
                    img.insert_after(soup.new_tag("br"))
            return

        valid_images: List[Tuple[Tag, str]] = []
        for img in soup.find_all("img"):
            if not isinstance(img, Tag):
                continue

            img_src = img.get("src")
            if not isinstance(img_src, str) or not img_src.strip():
                img.decompose()
                continue

            valid_images.append((img, img_src))

        if not valid_images:
            return

        def _apply_download_result(img: Tag, filename: Optional[str]) -> None:
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            if filename:
                img["src"] = f"images/{filename}"
                img.insert_before(soup.new_tag("br"))
                img.insert_after(soup.new_tag("br"))
            else:
                img.decompose()

        if len(valid_images) == 1 or executor_factory is None:
            for img, img_src in valid_images:
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                filename = self.image_handler.download_image(
                    url=img_src,
                    folder=image_folder,
                    deduplicate=True,
                    filename_prefix=f"img_b{branch_id}",
                    event_sink=self.event_sink,
                    operation_id=self.operation_id,
                )
                _apply_download_result(img, filename)
            return

        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        executor = executor_factory()
        tasks = []
        try:
            for img, img_src in valid_images:
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                future = executor.submit(
                    self.image_handler.download_image,
                    url=img_src,
                    folder=image_folder,
                    deduplicate=True,
                    filename_prefix=f"img_b{branch_id}",
                    event_sink=self.event_sink,
                    operation_id=self.operation_id,
                )
                tasks.append((img, future))

            for img, future in tasks:
                while True:
                    if event.is_set():
                        raise OperationCancelledError("Операция отменена")
                    done, _ = wait((future,), timeout=0.1)
                    if done:
                        break
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                filename = future.result()
                _apply_download_result(img, filename)
        except OperationCancelledError:
            for _, future in tasks:
                future.cancel()
            raise

    def convert_br_to_paragraphs(self, soup: BeautifulSoup) -> str:
        """Замена разрывов строк <br> вне абзацев на абзацы <p>...</p>."""
        if not soup:
            return ""

        output_parts = []
        current_p_content = []

        def flush_p_content():
            inner = "".join(current_p_content).strip()
            if inner:
                output_parts.append(f"<p>{inner}</p>")
            current_p_content.clear()

        container = soup.body if soup.body else soup
        for child in container.contents:
            if isinstance(child, Tag):
                if child.name == "br":
                    flush_p_content()
                elif child.name in _PARAGRAPH_BOUNDARY_TAGS:
                    flush_p_content()
                    output_parts.append(str(child))
                else:
                    current_p_content.append(str(child))
            else:
                current_p_content.append(str(child))

        flush_p_content()
        return "".join(output_parts)

    def cleanup_html_text(self, soup: BeautifulSoup) -> None:
        """Очистка текста внутри HTML от лишних переносов строк, пробелов и тегов."""
        if not soup:
            return
        for text_node in soup.find_all(string=True):
            if text_node.parent and text_node.parent.name in ["style", "script", "pre"]:
                continue

            current_text = str(text_node)
            if "\n" not in current_text and "  " not in current_text:
                continue
            new_text = _MULTI_SPACE_RE.sub(" ", current_text.replace("\n", " "))

            if new_text != current_text:
                text_node.replace_with(new_text)  # type: ignore

        for p_tag in soup.find_all("p"):
            if isinstance(p_tag, Tag) and p_tag.has_attr("data-paragraph-index"):  # type: ignore[attr-defined]
                del p_tag["data-paragraph-index"]  # type: ignore[index]


class ChapterFormatter:
    """Форматирование текстовых блоков и заголовков."""

    def __init__(self, options: DownloadOptions):
        self.options = options

    def format_chapter_title(self, chapter_name: str, chapter_number: str, volume_number: str, total_volumes: int) -> str:
        """Форматирует заголовок главы с учетом настроек (group_by_volumes)."""
        if total_volumes > 1 and not self.options.group_by_volumes and volume_number != "0":
            title = f"Том {volume_number} Глава {chapter_number}"
        else:
            title = f"Глава {chapter_number}"

        if chapter_name:
            title += f" - {chapter_name}"
            
        return title


class ChapterLoader:
    """Загрузка и подготовка глав."""
    
    _cache_lock = threading.Lock()
    _global_cache: "OrderedDict[Tuple[Any, Optional[str]], List[Dict[str, Any]]]" = OrderedDict()
    _MAX_CACHED_NOVELS = 2

    def __init__(
        self,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        html_processor: HtmlProcessor,
        options: DownloadOptions,
        cache: ChapterCache,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ):
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.html_processor = html_processor
        self.options = options
        self.cache = cache
        self.event_sink: EventSink = event_sink if event_sink is not None else NULL_EVENT_SINK
        self.operation_id: str = ensure_operation_id(operation_id)
        self._pending_saves: Optional[List[Tuple[str, str, str, str, Optional[str], str]]] = None
        self._saves_lock = threading.RLock()

    @contextmanager
    def _batch_saves(self):
        """Контекстный менеджер для пакетного сохранения глав."""
        with self._saves_lock:
            prev_saves = self._pending_saves
            self._pending_saves = []
        try:
            yield
        finally:
            try:
                self._flush_saves()
            finally:
                with self._saves_lock:
                    self._pending_saves = prev_saves

    def _flush_saves(self) -> None:
        """Сброс накопленного буфера глав в БД."""
        with self._saves_lock:
            pending = self._pending_saves
            if pending:
                rows = list(pending)
                self._pending_saves = []
                if self.cache:
                    try:
                        self.cache.save_chapters(rows)
                    except Exception:
                        if self._pending_saves is not None:
                            self._pending_saves = rows + self._pending_saves
                        raise

    def _store_chapter(
        self,
        novel_id: Any,
        branch_id: Any,
        volume: Any,
        number: Any,
        name: Optional[str],
        raw_html: str,
    ) -> None:
        """Сохранение главы в буфер батча или напрямую в кэш."""
        row = (str(novel_id), str(branch_id), str(volume), str(number), name, raw_html)
        with self._saves_lock:
            pending = self._pending_saves
            if pending is None:
                if self.cache:
                    self.cache.save_chapter(*row)
                return

            pending.append(row)
            if len(pending) >= _SAVE_BATCH_SIZE:
                self._flush_saves()

    @classmethod
    def clear_cache(cls, novel_id: Any) -> None:
        with cls._cache_lock:
            keys_to_remove = [
                key for key in cls._global_cache if key[0] == novel_id
            ]
            for key in keys_to_remove:
                del cls._global_cache[key]

    @classmethod
    def update_global_cache(cls, novel_id: Any, branch_id: Optional[str], prepared_chapters: List[Dict[str, Any]]) -> None:
        with cls._cache_lock:
            key = (novel_id, branch_id)
            cls._global_cache.pop(key, None)
            cls._global_cache[key] = prepared_chapters
            while len(cls._global_cache) > cls._MAX_CACHED_NOVELS:
                cls._global_cache.popitem(last=False)

    def download_cover(self, novel_info: Dict[str, Any], image_folder: str) -> Optional[str]:
        """Скачивание обложки."""
        if not self.options.download_cover:
            return None

        cover_filename: Optional[str] = None
        cover_info = novel_info.get("cover")
        if cover_info:
            cover_url = cover_info.get("default")
            slug_url = novel_info.get("slug_url")
            target_filename = cover_info.get("filename")
            
            if slug_url and target_filename:
                try:
                    covers_data = self.api.get_novel_covers(
                        slug_url,
                        event_sink=self.event_sink,
                        operation_id=self.operation_id,
                    )
                    for cover_item in covers_data:
                        item_cover = cover_item.get("cover", {})
                        if item_cover.get("filename") == target_filename:
                            if item_cover.get("orig"):
                                cover_url = item_cover.get("orig")
                            elif item_cover.get("default"):
                                cover_url = item_cover.get("default")
                            break
                except OperationCancelledError:
                    raise
                except Exception as e:
                    logger.warning("Не удалось получить оригинальную обложку для %s: %s", slug_url, e, exc_info=True)
                    if self.event_sink:
                        self.event_sink.emit(
                            ImageWarningEvent(
                                operation_id=self.operation_id,
                                reason=f"Не удалось получить оригинальную обложку для {slug_url} ({e}), будет использована стандартная обложка",
                            )
                        )

            if cover_url:
                try:
                    cover_filename = self.image_handler.download_image(
                        url=cover_url,
                        folder=image_folder,
                        filename="cover",
                        deduplicate=True,
                        event_sink=self.event_sink,
                        operation_id=self.operation_id,
                    )
                except OperationCancelledError:
                    raise
                except Exception as e:
                    logger.warning("Не удалось скачать обложку %s: %s", cover_url, e, exc_info=True)
                    if self.event_sink:
                        self.event_sink.emit(
                            ImageWarningEvent(
                                operation_id=self.operation_id,
                                reason=f"Не удалось скачать обложку: {e}",
                            )
                        )
                    cover_filename = None
        return cover_filename

    def prepare_chapters(
        self,
        novel_info: Dict[str, Any],
        chapters_data: List[Dict[str, Any]],
        selected_branch_id: Optional[str],
        image_folder: str,
        on_chapter_progress: Optional[Callable[[int, int, Dict[str, Any], float, float], None]] = None,
        event_sink: Optional[EventSink] = None,
        *,
        fail_fast: bool = True,
    ) -> List[Dict[str, Any]]:
        """Подготовка глав; fail_fast=False позволяет докачать кэш перед ошибкой."""
        if self.api.cancellation_event.is_set() is True:
            raise OperationCancelledError("Операция отменена")

        cache_key = (novel_info.get("id"), selected_branch_id)
        cached_list: Optional[List[Dict[str, Any]]] = None
        with self._cache_lock:
            if cache_key in self._global_cache:
                cached_list = list(self._global_cache[cache_key])

        sink = SafeEventSink(event_sink if event_sink is not None else self.event_sink)
        op_id = self.operation_id
        filtered = self._filter_chapters(chapters_data, selected_branch_id) if cached_list is None else []
        prepared_by_index: Dict[int, Dict[str, Any]] = {}
        failed: List[str] = []
        failed_details: List[str] = []
        last_error: Optional[Exception] = None
        start_time = time.monotonic()
        non_cached_done = 0
        total_dl_time = 0.0
        total_chapters = len(cached_list) if cached_list is not None else len(filtered)
        workers = min(self.options.chapter_download_threads, total_chapters)
        chapters_done = 0
        cached_done = 0
        network_done = 0
        stage_state = "completed"
        stage_error = ""
        sink.emit(StageEvent(op_id, "chapters", "started", context={"total": total_chapters}))
        try:
            if cached_list is not None:
                cached_done = len(cached_list)
                return cached_list

            with self._batch_saves(), ExitStack() as stack:
                _image_executor: Optional[ThreadPoolExecutor] = None

                def _get_image_executor() -> ThreadPoolExecutor:
                    nonlocal _image_executor
                    if _image_executor is None:
                        _image_executor = stack.enter_context(
                            self.api.worker_pool(IMAGE_DOWNLOAD_WORKERS, thread_name_prefix="img_dl")
                        )
                    return _image_executor

                def _prepare(index: int) -> Tuple[Optional[Dict[str, Any]], Optional[Exception], float]:
                    ch_start = time.monotonic()
                    try:
                        prep = self.prepare_single_chapter(
                            filtered[index], novel_info, image_folder, executor_factory=_get_image_executor
                        )
                    except OperationCancelledError:
                        raise
                    except Exception as exc:
                        return None, exc, time.monotonic() - ch_start
                    return prep, None, time.monotonic() - ch_start

                def _chapter_results():
                    if workers <= 1:
                        for index in range(total_chapters):
                            if self.api.cancellation_event.is_set() is True:
                                raise OperationCancelledError("Операция отменена")
                            prep, error, duration = _prepare(index)
                            yield index, prep, error, duration
                            if error is not None and fail_fast:
                                return
                        return

                    if self.options.download_images:
                        _get_image_executor()
                    executor = stack.enter_context(
                        self.api.worker_pool(workers, thread_name_prefix="chapter_dl")
                    )
                    pending = {}
                    next_index = 0
                    stopped = False
                    while pending or (not stopped and next_index < total_chapters):
                        if self.api.cancellation_event.is_set() is True:
                            raise OperationCancelledError("Операция отменена")
                        while not stopped and len(pending) < workers and next_index < total_chapters:
                            if self.api.cancellation_event.is_set() is True:
                                raise OperationCancelledError("Операция отменена")
                            pending[executor.submit(_prepare, next_index)] = next_index
                            next_index += 1
                        done, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                        for future in sorted(done, key=pending.get):
                            index = pending.pop(future)
                            prep, error, duration = future.result()
                            if error is not None and fail_fast:
                                stopped = True
                                for queued in list(pending):
                                    if queued.cancel():
                                        del pending[queued]
                            yield index, prep, error, duration

                for i, prep, error, ch_time in _chapter_results():
                    if self.api.cancellation_event.is_set() is True:
                        raise OperationCancelledError("Операция отменена")

                    ch_data = filtered[i]
                    ch_info = ch_data.get("chapter", {})
                    branch_id = extract_branch_id(ch_data.get("branch"))
                    chapter_id = ch_info.get("id")
                    chapter_context = {
                        "current": chapters_done + 1, "total": total_chapters,
                        "branch_id": branch_id, "chapter_id": chapter_id,
                    }
                    succeeded = error is None
                    if error is not None:
                        if last_error is None or not fail_fast:
                            last_error = error
                        num = str(ch_info.get("number", "?"))
                        raw_vol = ch_info.get("volume", "0")
                        vol = str(raw_vol)
                        reason = str(error) or type(error).__name__
                        chapter_description = f"том {vol}, глава {num}"
                        if ch_info.get("name"):
                            chapter_description += f" ({ch_info['name']})"
                        failed.append(num)
                        failed_details.append(f"{chapter_description}: {reason}")
                        sink.emit(
                            ChapterSkippedEvent(
                                operation_id=op_id, volume=vol, number=num,
                                name=ch_info.get("name"), reason=reason, context=chapter_context,
                            )
                        )
                        prep = {
                            "volume": vol, "canonical_volume": normalize_volume_key(raw_vol),
                            "number": num, "name": ch_info.get("name"),
                            "is_cached": False,
                        }

                    assert prep is not None
                    if self.api.cancellation_event.is_set() is True:
                        raise OperationCancelledError("Операция отменена")

                    is_cached = bool(prep.get("is_cached", False))
                    if succeeded:
                        prepared_by_index[i] = prep
                        if is_cached:
                            cached_done += 1
                        else:
                            network_done += 1
                            non_cached_done += 1
                            total_dl_time += ch_time

                    elapsed_time = time.monotonic() - start_time
                    chapters_done += 1
                    chapters_remaining = total_chapters - chapters_done
                    rem_time = -1.0
                    if non_cached_done > 0:
                        rem_time = (total_dl_time / non_cached_done) * chapters_remaining / workers
                    elif chapters_done > 0:
                        rem_time = (elapsed_time / chapters_done) * chapters_remaining

                    sink.emit(
                        ChapterProgressEvent(
                            operation_id=op_id, current=chapters_done, total=total_chapters,
                            chapter_id=str(chapter_id) if chapter_id is not None else None,
                            volume=str(prep.get("volume", "0")), number=str(prep.get("number", "0")),
                            name=prep.get("name"), elapsed=elapsed_time, remaining=rem_time,
                            is_cached=is_cached, succeeded=succeeded, context=chapter_context,
                        )
                    )
                    if on_chapter_progress:
                        try:
                            on_chapter_progress(chapters_done, total_chapters, prep, elapsed_time, rem_time)
                        except Exception:
                            pass

            if self.api.cancellation_event.is_set() is True:
                raise OperationCancelledError("Операция отменена")
            if failed:
                if fail_fast:
                    error_message = (
                        f"Загрузка остановлена из-за ошибки главы: {failed_details[0]}\n"
                        "Книга не создана, чтобы избежать пропущенных глав."
                    )
                else:
                    error_message = (
                        "Загрузка глав завершена не полностью. Не удалось загрузить "
                        f"{format_chapter_count(len(failed), accusative=True)}:\n"
                        + "\n".join(failed_details[:10])
                        + (f"\nИ ещё {len(failed) - 10}..." if len(failed) > 10 else "")
                    )
                error_message += f"\nУспешно подготовлено глав: {cached_done + network_done} из {total_chapters}."
                if self.options.cache_chapters:
                    error_message += (
                        "\nУспешно загруженные главы сохранены в локальном кэше. "
                        "При повторном запуске они не будут скачиваться заново."
                    )
                else:
                    error_message += (
                        "\nЛокальный кэш отключён. При повторном запуске главы будут скачиваться заново."
                    )
                sink.emit(
                    MessageEvent(
                        operation_id=op_id, code="chapters.failed_summary", level=EventLevel.ERROR,
                        message=error_message,
                        context={"failed_count": len(failed), "failed_numbers": failed[:10]},
                    )
                )
                raise IncompleteDownloadError(error_message) from last_error
            prepared = [prepared_by_index[index] for index in sorted(prepared_by_index)]
            self.update_global_cache(novel_info.get("id"), selected_branch_id, prepared)
            return prepared
        except OperationCancelledError as exc:
            stage_state, stage_error = "cancelled", str(exc)
            raise
        except Exception as exc:
            stage_state, stage_error = "failed", str(exc)
            raise
        finally:
            sink.emit(
                StageEvent(
                    op_id, "chapters", stage_state, elapsed=max(0.0, time.monotonic() - start_time),
                    context={
                        "total": total_chapters, "cached": cached_done, "network": network_done,
                        "errors": len(failed), "error": stage_error,
                        "reused_prepared": cached_list is not None,
                    },
                )
            )

    def _filter_chapters(
        self,
        chapters_data: List[Dict[str, Any]],
        selected_branch_id: Optional[str],
    ) -> List[Dict[str, Any]]:
        """Фильтрация глав по выбранной ветке и их сортировка."""
        if selected_branch_id == "default":
            from .branches import get_default_branch_chapters

            filtered = get_default_branch_chapters(chapters_data)
            return filtered

        if selected_branch_id:
            filtered = []
            for chapter in chapters_data:
                branch = find_branch(chapter, selected_branch_id)
                if branch is not None:
                    filtered.append({"chapter": chapter, "branch": branch})
        else:
            filtered = []
            for item in chapters_data:
                if isinstance(item, dict) and "chapter" in item and "branch" in item:
                    filtered.append(item)
                elif isinstance(item, dict):
                    for branch in item.get("branches", []):
                        filtered.append({"chapter": item, "branch": branch})

        filtered.sort(
            key=lambda x: (
                parse_volume_number(x["chapter"].get("volume", "0")),
                parse_chapter_number(x["chapter"].get("number", "0")),
                x["chapter"].get("index", 0),
            )
        )
        return filtered

    def chapter_html_from_payload(
        self, chapter_data: Any, *, event_sink: Optional[EventSink] = None,
    ) -> Tuple[str, Optional[str]]:
        """Извлечение и валидация HTML-контента главы из ответа API."""
        if not isinstance(chapter_data, Mapping):
            raise ValueError("Некорректный ответ сервера для главы")

        content = chapter_data.get("content")
        if isinstance(content, Mapping):
            nodes = content.get("content")
            if content.get("type") != "doc" or not isinstance(nodes, list) or not nodes:
                raise ValueError("Документ главы пуст или повреждён")
            result = self.parser.json_to_html(
                nodes,
                chapter_data.get("attachments") or [],
                event_sink=event_sink if event_sink is not None else self.event_sink,
                operation_id=self.operation_id,
            )
        elif isinstance(content, str) and content.strip():
            result = content
        else:
            raise ValueError("Содержимое главы отсутствует")

        if not _is_meaningful_html(result):
            raise ValueError("Содержимое главы пусто")

        raw_name = chapter_data.get("name")
        chapter_name = str(raw_name) if raw_name is not None else None
        return result, chapter_name

    def _fetch_chapter_html(
        self,
        novel_info: Dict[str, Any],
        volume: str,
        number: str,
        branch_id: str,
    ) -> Tuple[str, Optional[str]]:
        """Получение HTML-контента главы (без обработки изображений)."""
        extra_kwargs = {
            "content_validator": lambda payload: self.chapter_html_from_payload(payload, event_sink=NULL_EVENT_SINK),
        }
        if self.event_sink is not None and self.event_sink != NULL_EVENT_SINK:
            extra_kwargs["event_sink"] = self.event_sink
            extra_kwargs["operation_id"] = self.operation_id

        chapter_data = self.api.get_chapter_content(
            novel_info.get("slug_url") or f"{novel_info.get('id')}--{novel_info.get('slug')}",
            volume,
            number,
            branch_id if branch_id != "0" else None,
            **extra_kwargs,
        )

        return self.chapter_html_from_payload(chapter_data)

    def _prepare_chapter_content(
        self,
        html: str,
        image_folder: Optional[str],
        branch_id: str,
        executor_factory: Optional[Callable[[], ThreadPoolExecutor]] = None,
    ) -> str:
        """Скачивание изображений, замена путей и перевод <br> в параграфы."""
        if not html:
            return ""
        soup = BeautifulSoup(html, "lxml")
        if executor_factory is not None:
            self.html_processor.process_html_images(
                soup, image_folder, branch_id, executor_factory=executor_factory
            )
        else:
            self.html_processor.process_html_images(soup, image_folder, branch_id)
        self.html_processor.cleanup_html_text(soup)
        return self.html_processor.convert_br_to_paragraphs(soup)

    def prepare_single_chapter(
        self,
        ch_data: Mapping[str, Any],
        novel_info: Mapping[str, Any],
        image_folder: Optional[str] = None,
        executor_factory: Optional[Callable[[], ThreadPoolExecutor]] = None,
    ) -> Dict[str, Any]:
        """Загрузка, кэширование и подготовка содержимого одной главы."""
        event = self.api.cancellation_event
        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        ch_info = ch_data.get("chapter", {}) if isinstance(ch_data, Mapping) else {}
        branch = ch_data.get("branch") if isinstance(ch_data, Mapping) else None

        raw_volume = ch_info.get("volume", "0")
        volume = str(raw_volume)
        canonical_volume = normalize_volume_key(raw_volume)

        raw_number = ch_info.get("number", "0")
        number = str(raw_number)
        branch_id = extract_branch_id(branch)

        novel_id = str(novel_info.get("id"))
        
        chapter_name = ch_info.get("name")
        raw_html = None
        is_cached = False

        if self.options.cache_chapters:
            cached = self.cache.get_chapter(novel_id, branch_id, volume, number)
            cached_html = cached.get("html") if isinstance(cached, Mapping) else None
            if (
                isinstance(cached_html, str)
                and _is_meaningful_html(cached_html)
                and not _is_malformed_cached_dict(cached_html)
            ):
                raw_html = cached_html
                cached_name = cached.get("name")
                is_cached = True
                if cached_name:
                    chapter_name = cached_name

        if raw_html is None:
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            raw_html, fetched_name = self._fetch_chapter_html(novel_info, volume, number, branch_id)
            if fetched_name:
                chapter_name = fetched_name
            if self.options.cache_chapters:
                self._store_chapter(
                    novel_id, branch_id, volume, number, chapter_name, raw_html
                )

        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        if executor_factory is not None:
            processed_html = self._prepare_chapter_content(
                raw_html, image_folder, branch_id, executor_factory=executor_factory
            )
        else:
            processed_html = self._prepare_chapter_content(raw_html, image_folder, branch_id)

        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        if self.options.add_translator and isinstance(branch, (dict, Mapping)):
            translator_str = "Переводчик: " + format_team_names(branch)
            translator_html = (
                '<p class="translator" style="text-align: right;">'
                f"<strong><em>{html_lib.escape(translator_str)}</em></strong></p>"
            )
            processed_html = translator_html + processed_html

        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        return {
            "volume": volume,
            "canonical_volume": canonical_volume,
            "number": number,
            "name": chapter_name,
            "branch_id": branch_id,
            "team_names": extract_team_names(branch, default=None),
            "html": processed_html,
            "is_cached": is_cached,
        }


class ContentProcessor:
    """Фасад для доступа к компонентам обработки контента с явным графом зависимостей."""

    def __init__(
        self,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        options: DownloadOptions,
        cache: ChapterCache,
        file_manager: FileManager,
        metadata_extractor: MetadataExtractor,
        html_processor: HtmlProcessor,
        chapter_loader: ChapterLoader,
        chapter_formatter: ChapterFormatter,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ):
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.options = options
        self.cache = cache
        self.file_manager = file_manager
        self.metadata_extractor = metadata_extractor
        self.html_processor = html_processor
        self.chapter_loader = chapter_loader
        self.chapter_formatter = chapter_formatter
        self.event_sink: EventSink = event_sink if event_sink is not None else NULL_EVENT_SINK
        self.operation_id: str = ensure_operation_id(operation_id)

        self.image_handler.options = options

    @classmethod
    def build(
        cls,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        options: DownloadOptions,
        cache: ChapterCache,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
        *,
        file_manager: Optional[FileManager] = None,
        metadata_extractor: Optional[MetadataExtractor] = None,
        html_processor: Optional[HtmlProcessor] = None,
        chapter_loader: Optional[ChapterLoader] = None,
        chapter_formatter: Optional[ChapterFormatter] = None,
    ) -> "ContentProcessor":
        """Фабрика для сборки стандартного графа компонентов с поддержкой частичной инъекции."""
        sink = event_sink if event_sink is not None else NULL_EVENT_SINK
        op_id = ensure_operation_id(operation_id)

        fm = file_manager if file_manager is not None else FileManager(options, cache.cache_dir)
        me = metadata_extractor if metadata_extractor is not None else MetadataExtractor(parser, api)
        hp = html_processor if html_processor is not None else HtmlProcessor(
            image_handler=image_handler,
            parser=parser,
            options=options,
            event_sink=sink,
            operation_id=op_id,
        )
        cl = chapter_loader if chapter_loader is not None else ChapterLoader(
            api=api,
            parser=parser,
            image_handler=image_handler,
            html_processor=hp,
            options=options,
            cache=cache,
            event_sink=sink,
            operation_id=op_id,
        )
        cf = chapter_formatter if chapter_formatter is not None else ChapterFormatter(options=options)

        return cls(
            api=api,
            parser=parser,
            image_handler=image_handler,
            options=options,
            cache=cache,
            file_manager=fm,
            metadata_extractor=me,
            html_processor=hp,
            chapter_loader=cl,
            chapter_formatter=cf,
            event_sink=sink,
            operation_id=op_id,
        )

    @property
    def override_image_folder(self) -> Optional[str]:
        return self.file_manager.override_image_folder

    @override_image_folder.setter
    def override_image_folder(self, value: Optional[str]) -> None:
        self.file_manager.override_image_folder = value

    def prepare_single_chapter(
        self,
        ch_data: Mapping[str, Any],
        novel_info: Mapping[str, Any],
        image_folder: Optional[str] = None,
        executor_factory: Optional[Callable[[], ThreadPoolExecutor]] = None,
    ) -> Dict[str, Any]:
        """Публичный фасадный метод загрузки и подготовки одной главы."""
        if executor_factory is not None:
            return self.chapter_loader.prepare_single_chapter(
                ch_data, novel_info, image_folder, executor_factory=executor_factory
            )
        return self.chapter_loader.prepare_single_chapter(ch_data, novel_info, image_folder)

    @classmethod
    def clear_novel_cache(cls, novel_id: Any) -> None:
        """Полная очистка кэшей для указанной новеллы."""
        ChapterLoader.clear_cache(novel_id)
        MetadataExtractor.clear_cache(novel_id)
