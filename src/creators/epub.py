"""
Модуль для создания EPUB файлов
"""

import html as html_lib
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup
from ebooklib import epub

from ..cache import resolve_safe_image_path
from ..events import ImageWarningEvent
from ..processing import extract_image_filenames_from_html
from .base import BookCreator


class EpubCreator(BookCreator):
    """Генератор книг в формате EPUB."""

    format_name = "EPUB"
    extension = "epub"
    description = "Универсальный формат для большинства устройств и приложений"

    def _create_single(
        self,
        novel_info: Dict[str, Any],
        save_dir: Optional[str] = None,
        *,
        prepared_chapters: List[Dict[str, Any]],
        total_volumes: int,
        image_folder: str,
        volume_key: Optional[str],
        volume_label: Optional[str],
    ) -> str:
        """Создание одного EPUB файла."""
        self._check_cancelled()
        book = epub.EpubBook()

        name_suffix = f" — {volume_label}" if volume_label else ""
        base_title = self._set_metadata(book, novel_info, volume_key=volume_key, name_suffix=name_suffix)
        title = self.parser.decode_html_entities(base_title)

        spine, toc = [], []
        cover_item = self._create_cover(book, novel_info, image_folder, volume_key if volume_label else None)
        if cover_item:
            spine.append(cover_item)

        chapter_spine, chapter_toc, referenced_images = self._add_chapters_and_toc(
            book,
            novel_info,
            image_folder,
            prepared_chapters=prepared_chapters,
            total_volumes=total_volumes,
        )
        spine.extend(chapter_spine)
        toc.extend(chapter_toc)

        self._add_images(book, image_folder, referenced_images)

        book.toc = toc
        book.spine = spine
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())

        with self.processor.file_manager.safe_filename_context(
            title, self.extension, save_dir, name_suffix=name_suffix
        ) as epub_filename:
            self._check_cancelled()
            with open(epub_filename, "w+b") as epub_file:
                try:
                    written = epub.write_epub(
                        epub_file, book, {"raise_exceptions": True},
                    )
                    if written is False:
                        raise OSError("EPUB writer did not complete")
                except Exception:
                    _, _, tb = sys.exc_info()
                    while tb:
                        writer = tb.tb_frame.f_locals.get("epub")
                        if writer and hasattr(writer, "out") and getattr(writer.out, "fp", None):
                            try:
                                writer.out.fp = None
                            except Exception:
                                pass
                            break
                        tb = tb.tb_next
                    raise
            self._check_cancelled()

        return epub_filename

    def _set_metadata(
        self,
        book: epub.EpubBook,
        novel_info: Dict[str, Any],
        *,
        volume_key: Optional[str] = None,
        name_suffix: str = "",
    ) -> str:
        """Установка метаданных для EPUB книги."""
        title, author, summary, genres = self.processor.metadata_extractor.extract_title_author_summary(novel_info)
        book.set_identifier(self._document_id(novel_info, volume_key))
        book.set_title(title + name_suffix)
        book.set_language("ru")
        if author:
            book.add_author(author)
        if summary:
            plain_summary = BeautifulSoup(summary, "lxml").get_text(separator="\n")
            book.add_metadata("DC", "description", plain_summary)
        seen_subjects: set[str] = set()
        for genre in genres:
            key = genre.strip().lower()
            if key and key not in seen_subjects:
                seen_subjects.add(key)
                book.add_metadata("DC", "subject", genre.strip())
        year_str = self.processor.metadata_extractor.extract_year(novel_info)
        if year_str:
            book.add_metadata("DC", "date", year_str)
        return title

    def _create_cover(
        self, book: epub.EpubBook, novel_info: Dict[str, Any], image_folder: str,
        volume_key: Optional[str] = None,
    ) -> Optional[epub.EpubCoverHtml]:
        """Скачивание и установка обложки."""
        if not self.options.download_cover:
            return None

        cover_path = novel_info.get("cover_filename")
        if not cover_path:
            return None

        safe_cover = resolve_safe_image_path(image_folder, cover_path, must_exist=True)
        if safe_cover is None:
            self.event_sink.emit(
                ImageWarningEvent(
                    operation_id=self.operation_id,
                    reason=f"Обложка {cover_path} не найдена на диске или недопустима, пропуск",
                    filename=cover_path,
                )
            )
            return None

        try:
            ext = safe_cover.suffix.lower()
            with open(safe_cover, "rb") as f:
                book.set_cover(f"images/cover{ext}", self._cover_stream(f, volume_key).read(), create_page=True)
            return book.get_item_with_id("cover")
        except OSError as e:
            self.event_sink.emit(
                ImageWarningEvent(
                    operation_id=self.operation_id,
                    reason=f"Не удалось прочитать обложку {cover_path}: {e}",
                    filename=cover_path,
                )
            )
            return None

    def _add_chapters_and_toc(
        self,
        book: epub.EpubBook,
        novel_info: Dict[str, Any],
        image_folder: str,
        *,
        prepared_chapters: List[Dict[str, Any]],
        total_volumes: int,
    ) -> Tuple[List[Any], List[Any], Dict[str, None]]:
        """Добавление глав в книгу и формирование оглавления (TOC)."""
        toc: List[Any] = []
        spine: List[Any] = []
        referenced_images: dict[str, None] = {}
        chapter_items: Dict[int, epub.EpubHtml] = {}

        for index, prep in enumerate(prepared_chapters, start=1):
            self._check_cancelled()
            vol_num = self._chapter_volume(prep)
            chapter_title_raw = self._chapter_title(prep, vol_num, total_volumes)
            chapter_title = html_lib.escape(chapter_title_raw)

            chapter = epub.EpubHtml(
                title=chapter_title_raw, file_name=f"chapter_{index}.xhtml", lang="ru"
            )
            chapter.content = f"<h1>{chapter_title}</h1>{prep['html']}"

            book.add_item(chapter)
            chapter_items[index] = chapter
            spine.append(chapter)

            for img_filename in extract_image_filenames_from_html(prep["html"]):
                referenced_images.setdefault(img_filename, None)

        for vol_num, chapter_groups in self._group_chapter_translations(prepared_chapters):
            volume_toc: List[Any] = []
            for group in chapter_groups:
                self._check_cancelled()
                first_index, _ = group[0]
                if len(group) == 1:
                    volume_toc.append(chapter_items[first_index])
                    continue

                chapter_title_raw = self._chapter_group_title(group, vol_num, total_volumes)
                translations = []
                for (index, prep), label in zip(group, self._translation_titles(group, vol_num, total_volumes)):
                    self._check_cancelled()
                    chapter = chapter_items[index]
                    chapter.title = label
                    chapter.content = f"<h2>{html_lib.escape(label)}</h2>{prep['html']}"
                    if index == first_index:
                        chapter.content = f"<h1>{html_lib.escape(chapter_title_raw)}</h1>{chapter.content}"
                    translations.append(chapter)
                volume_toc.append((
                    epub.Section(chapter_title_raw, href=chapter_items[first_index].file_name),
                    tuple(translations),
                ))

            if self.options.group_by_volumes and total_volumes > 1:
                first_index, _ = chapter_groups[0][0]
                toc.append((
                    epub.Section(f"Том {vol_num}", href=chapter_items[first_index].file_name),
                    tuple(volume_toc),
                ))
            else:
                toc.extend(volume_toc)

        return spine, toc, referenced_images

    _MIME_MAP = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".svg": "image/svg+xml",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }

    def _add_images(self, book: epub.EpubBook, image_folder: str, referenced_images: dict[str, None]):
        """Добавление изображений в книгу."""
        if not os.path.exists(image_folder):
            return

        for filename in referenced_images:
            self._check_cancelled()
            resource_name = f"images/{filename}"
            if book.get_item_with_href(resource_name) is not None:
                continue

            ext = os.path.splitext(filename)[1].lower()
            media_type = self._MIME_MAP.get(ext)
            if not media_type:
                continue

            safe_path = resolve_safe_image_path(image_folder, filename, must_exist=True)
            if safe_path is None:
                self.event_sink.emit(
                    ImageWarningEvent(
                        operation_id=self.operation_id,
                        reason=f"Изображение {filename} не найдено или недопустимо, пропуск.",
                        filename=filename,
                    )
                )
                continue
            try:
                with open(safe_path, "rb") as img_file:
                    content = img_file.read()
                image_item = epub.EpubItem(
                    uid=f"image_{filename}",
                    file_name=f"images/{filename}",
                    media_type=media_type,
                    content=content,
                )
                book.add_item(image_item)
            except OSError as e:
                self.event_sink.emit(
                    ImageWarningEvent(
                        operation_id=self.operation_id,
                        reason=f"Не удалось прочитать изображение {filename}: {e}",
                        filename=filename,
                    )
                )
