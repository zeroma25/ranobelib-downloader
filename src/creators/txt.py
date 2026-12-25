"""
Модуль для создания TXT файлов
"""

import re
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup

from .base import BookCreator


class TxtCreator(BookCreator):
    """Генератор книг в формате TXT."""

    format_name = "TXT"
    extension = "txt"
    description = "Простой текст без форматирования и изображений"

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
        """Создание одного TXT файла."""
        self._check_cancelled()
        title, _, _, _ = self.processor.metadata_extractor.extract_title_author_summary(novel_info)
        name_suffix = f" — {volume_label}" if volume_label else ""

        with self.processor.file_manager.safe_filename_context(
            title, self.extension, save_dir, name_suffix=name_suffix
        ) as txt_filename:
            with open(txt_filename, "w", encoding="utf-8") as f:
                self._write_text_content(f, novel_info, prepared_chapters, total_volumes, name_suffix)
                self._check_cancelled()

        return txt_filename

    def _write_text_content(
        self,
        f,
        novel_info: Dict[str, Any],
        prepared_chapters: List[Dict[str, Any]],
        total_volumes: Optional[int] = None,
        name_suffix: str = "",
    ) -> None:
        """Потоковая сборка текстового содержимого книги."""
        title, author, _, _ = self.processor.metadata_extractor.extract_title_author_summary(novel_info)

        f.write(title + name_suffix + "\n")
        if author:
            f.write(f"Автор: {author}\n")
        f.write("\n" + "=" * 60 + "\n\n")

        sorted_volumes = self._group_chapter_translations(prepared_chapters)

        total_volumes = self._resolve_total_volumes(novel_info, total_volumes)

        for vol_num, chapter_groups in sorted_volumes:
            self._check_cancelled()
            if self.options.group_by_volumes and total_volumes > 1:
                f.write(f"Том {vol_num}\n\n")
                f.write("-" * 60 + "\n\n")

            for group in chapter_groups:
                self._check_cancelled()
                if len(group) == 1:
                    chapter_text = self._format_chapter_to_text(group[0][1], vol_num, total_volumes)
                    self._check_cancelled()
                    f.write(chapter_text + "\n")
                    continue

                group_title = self._chapter_group_title(group, vol_num, total_volumes)
                f.write(f"{group_title}\n\n")
                for (_, prep), label in zip(group, self._translation_titles(group, vol_num, total_volumes)):
                    self._check_cancelled()
                    chapter_text = self._format_chapter_to_text(
                        prep, vol_num, total_volumes, translation_title=label
                    )
                    self._check_cancelled()
                    f.write(chapter_text + "\n")

    def _format_chapter_to_text(
        self,
        prepared_chapter: Dict[str, Any],
        volume: str,
        total_volumes: int,
        *,
        translation_title: Optional[str] = None,
    ) -> str:
        """Форматирование одной главы в текстовый блок."""
        heading = translation_title or self._chapter_title(prepared_chapter, volume, total_volumes)
        plain_text = self._html_to_text(prepared_chapter["html"])

        return f"{heading}\n\n{plain_text}\n\n"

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
