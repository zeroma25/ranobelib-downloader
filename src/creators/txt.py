"""
Модуль для создания TXT файлов
"""

import re
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup

from ..events import StatusEvent
from .base import BookCreator


class TxtCreator(BookCreator):
    """Генератор книг в формате TXT."""

    format_name = "TXT"
    extension = "txt"
    description = "Простой текст без форматирования и изображений"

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
        """Создание TXT файла с главами новеллы."""
        self._check_cancelled()
        _, image_folder = self.processor.file_manager.prepare_dirs(novel_info.get("id"))

        if prepared_chapters is None:
            prepared_chapters = self.processor.chapter_loader.prepare_chapters(
                novel_info, chapters_data, selected_branch_id, image_folder
            )

        self.event_sink.emit(
            StatusEvent(
                operation_id=self.operation_id,
                code="format.creating",
                message=f"📦 Создание {self.format_name}...",
                context={"format": self.format_name},
            )
        )

        title, _, _, _ = self.processor.metadata_extractor.extract_title_author_summary(novel_info)
        
        with self.processor.file_manager.safe_filename_context(title, self.extension, save_dir) as txt_filename:
            with open(txt_filename, "w", encoding="utf-8") as f:
                self._write_text_content(f, novel_info, prepared_chapters, total_volumes)
                self._check_cancelled()

        return txt_filename

    def _write_text_content(
        self,
        f,
        novel_info: Dict[str, Any],
        prepared_chapters: List[Dict[str, Any]],
        total_volumes: Optional[int] = None,
    ) -> None:
        """Потоковая сборка текстового содержимого книги."""
        title, author, _, _ = self.processor.metadata_extractor.extract_title_author_summary(novel_info)

        f.write(title + "\n")
        if author:
            f.write(f"Автор: {author}\n")
        f.write("\n" + "=" * 60 + "\n\n")

        sorted_volumes = self._group_by_volume(prepared_chapters)

        total_volumes = self._resolve_total_volumes(novel_info, total_volumes)

        for vol_num, chapters_in_vol in sorted_volumes:
            self._check_cancelled()
            if self.options.group_by_volumes and total_volumes > 1:
                f.write(f"Том {vol_num}\n\n")
                f.write("-" * 60 + "\n\n")

            for prep in chapters_in_vol:
                self._check_cancelled()
                chapter_text = self._format_chapter_to_text(prep, vol_num, total_volumes)
                self._check_cancelled()
                f.write(chapter_text + "\n")

    def _format_chapter_to_text(
        self, prepared_chapter: Dict[str, Any], volume: str, total_volumes: int
    ) -> str:
        """Форматирование одной главы в текстовый блок."""
        chapter_title = self._chapter_title(prepared_chapter, volume, total_volumes)

        html_content = prepared_chapter["html"]
        plain_text = self._html_to_text(html_content)

        return f"{chapter_title}\n\n{plain_text}\n\n"

    def _html_to_text(self, html: str) -> str:
        """Преобразование HTML-содержимого в простой текст."""
        if not html:
            return ""
        soup = BeautifulSoup(html, "lxml")

        for img in soup.find_all("img"):
            img.decompose()

        for figure in soup.find_all("figure"):
            figure.decompose()

        for br in soup.find_all("br"):
            br.replace_with("\n")
            
        for block in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li"]):
            block.insert_before("\n")
            block.insert_after("\n")

        text = soup.get_text()

        lines = [line.strip() for line in text.splitlines()]
        non_empty_lines = [line for line in lines if line]
        clean_text = "\n".join(non_empty_lines)

        return re.sub(r"\n{3,}", "\n\n", clean_text) 
