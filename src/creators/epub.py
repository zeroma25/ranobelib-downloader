"""
Модуль для создания EPUB файлов
"""

import html as html_lib
import os
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup
from ebooklib import epub

from ..events import ImageWarningEvent, StatusEvent
from ..processing import extract_image_filenames_from_html
from .base import BookCreator


class EpubCreator(BookCreator):
    """Генератор книг в формате EPUB."""

    format_name = "EPUB"
    extension = "epub"
    description = "Универсальный формат для большинства устройств и приложений"

    def create(
        self,
        novel_info: Dict[str, Any],
        chapters_data: List[Dict[str, Any]],
        selected_branch_id: Optional[str] = None,
        save_dir: Optional[str] = None,
        *,
        prepared_chapters: Optional[List[Dict[str, Any]]] = None,
        total_volumes: Optional[int] = None,
    ) -> str:
        """Создание EPUB файла с главами новеллы."""
        self._check_cancelled()
        book = epub.EpubBook()
        _, image_folder = self.processor.file_manager.prepare_dirs(novel_info.get("id"))

        self._set_metadata(book, novel_info)

        spine, toc = [], []
        cover_item = self._create_cover(book, novel_info, image_folder)
        if cover_item:
            spine.append(cover_item)

        chapter_spine, chapter_toc, referenced_images = self._add_chapters_and_toc(
            book,
            novel_info,
            chapters_data,
            selected_branch_id,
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

        title = self.parser.decode_html_entities(book.title)
        
        with self.processor.file_manager.safe_filename_context(title, self.extension, save_dir) as epub_filename:
            self._check_cancelled()
            epub.write_epub(epub_filename, book, {})
            self._check_cancelled()

        return epub_filename

    def _set_metadata(self, book: epub.EpubBook, novel_info: Dict[str, Any]):
        """Установка метаданных для EPUB книги."""
        title, author, summary, genres = self.processor.metadata_extractor.extract_title_author_summary(novel_info)
        book.set_identifier(f"ranobelib-{novel_info.get('id')}")
        book.set_title(title)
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

    def _create_cover(
        self, book: epub.EpubBook, novel_info: Dict[str, Any], image_folder: str
    ) -> Optional[epub.EpubCoverHtml]:
        """Скачивание и установка обложки."""
        if not self.options.download_cover:
            return None

        cover_path = novel_info.get("cover_filename")
        if not cover_path:
            return None

        full_path = os.path.join(image_folder, cover_path)
        if not os.path.exists(full_path):
            self.event_sink.emit(
                ImageWarningEvent(
                    operation_id=self.operation_id,
                    reason=f"Обложка {cover_path} не найдена на диске, пропуск",
                    filename=cover_path,
                )
            )
            return None

        try:
            _, ext = os.path.splitext(cover_path)
            with open(full_path, "rb") as f:
                book.set_cover(f"images/cover{ext}", f.read(), create_page=True)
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
        chapters_data: List[Dict[str, Any]],
        selected_branch_id: Optional[str],
        image_folder: str,
        *,
        prepared_chapters: Optional[List[Dict[str, Any]]] = None,
        total_volumes: Optional[int] = None,
    ) -> Tuple[List[Any], List[Any], List[str]]:
        """Добавление глав в книгу и формирование оглавления (TOC)."""
        toc: List[Any] = []
        spine: List[Any] = []
        referenced_images: dict[str, None] = {}
        volume_chapters: Dict[str, List[Any]] = {}

        if prepared_chapters is None:
            prepared_chapters = self.processor.chapter_loader.prepare_chapters(
                novel_info, chapters_data, selected_branch_id, image_folder
            )

        total_volumes = self._resolve_total_volumes(novel_info, total_volumes)

        self.event_sink.emit(
            StatusEvent(
                operation_id=self.operation_id,
                code="format.creating",
                message="📦 Создание EPUB...",
                context={"format": "EPUB"},
            )
        )
        for i, prep in enumerate(prepared_chapters):
            self._check_cancelled()
            vol_num = str(prep["volume"])
            chapter_title_raw = self._chapter_title(prep, vol_num, total_volumes)
            chapter_title = html_lib.escape(chapter_title_raw)

            chapter = epub.EpubHtml(
                title=chapter_title_raw, file_name=f"chapter_{i+1}.xhtml", lang="ru"
            )
            chapter.content = f"<h1>{chapter_title}</h1>{prep['html']}"

            book.add_item(chapter)
            volume_chapters.setdefault(vol_num, []).append(chapter)
            spine.append(chapter)

            for img_filename in extract_image_filenames_from_html(prep["html"]):
                referenced_images.setdefault(img_filename, None)

        sorted_volumes = self._group_by_volume(prepared_chapters)
        if self.options.group_by_volumes and total_volumes > 1 and volume_chapters:
            for vol_num, _ in sorted_volumes:
                toc.append((epub.Section(f"Том {vol_num}"), tuple(volume_chapters[vol_num])))
        elif volume_chapters:
            all_chapters = []
            for vol_num, _ in sorted_volumes:
                all_chapters.extend(volume_chapters[vol_num])
            toc.extend(all_chapters)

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
            if filename.startswith("cover."):
                continue

            ext = os.path.splitext(filename)[1].lower()
            media_type = self._MIME_MAP.get(ext)
            if not media_type:
                continue

            image_path = os.path.join(image_folder, filename)
            if not os.path.exists(image_path):
                self.event_sink.emit(
                    ImageWarningEvent(
                        operation_id=self.operation_id,
                        reason=f"Изображение {filename} не найдено, пропуск.",
                        filename=filename,
                    )
                )
                continue
            with open(image_path, "rb") as img_file:
                image_item = epub.EpubItem(
                    uid=f"image_{filename}",
                    file_name=f"images/{filename}",
                    media_type=media_type,
                    content=img_file.read(),
                )
                book.add_item(image_item)
