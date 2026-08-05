"""
Модуль для создания TXT файлов
"""

import re
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup

from ..branches import parse_volume_number
from ..settings import settings


class TxtCreator:
    def __init__(self, processor):
        self.processor = processor
        self.parser = processor.parser

    """Класс для создания TXT-файлов"""

    @property
    def format_name(self) -> str:
        """Возвращает имя формата книги."""
        return "TXT"

    def create(
        self,
        novel_info: Dict[str, Any],
        chapters_data: List[Dict[str, Any]],
        selected_branch_id: Optional[str] = None,
    ) -> str:
        """Создание TXT файла с главами новеллы."""
        _, image_folder = self.processor.file_manager.prepare_dirs(novel_info.get("id"))

        prepared_chapters = self.processor.chapter_loader.prepare_chapters(
            novel_info, chapters_data, selected_branch_id, image_folder
        )

        print(f"📦 Создание {self.format_name}...")

        title, _, _, _ = self.processor.metadata_extractor.extract_title_author_summary(novel_info)
        txt_filename = self.processor.file_manager.get_safe_filename(title, "txt")

        with open(txt_filename, "w", encoding="utf-8") as f:
            self._write_text_content(f, novel_info, prepared_chapters)

        return txt_filename

    def _write_text_content(self, f, novel_info: Dict[str, Any], prepared_chapters: List[Dict[str, Any]]) -> None:
        """Потоковая сборка текстового содержимого книги."""
        title, author, _, _ = self.processor.metadata_extractor.extract_title_author_summary(novel_info)

        f.write(title + "\n")
        if author:
            f.write(f"Автор: {author}\n")
        f.write("\n" + "=" * 60 + "\n\n")

        volume_chapters: Dict[str, List[Dict[str, Any]]] = {}
        for chapter in prepared_chapters:
            volume_chapters.setdefault(str(chapter["volume"]), []).append(chapter)

        sorted_volumes = sorted(volume_chapters.keys(), key=parse_volume_number)

        total_volumes = self.processor.metadata_extractor.get_total_volume_count(novel_info)

        for vol_num in sorted_volumes:
            if settings.get("group_by_volumes") and total_volumes > 1:
                f.write(f"Том {vol_num}\n\n")
                f.write("-" * 60 + "\n\n")

            for prep in volume_chapters[vol_num]:
                f.write(self._format_chapter_to_text(prep, vol_num, total_volumes) + "\n")

    def _format_chapter_to_text(
        self, prepared_chapter: Dict[str, Any], volume: str, total_volumes: int
    ) -> str:
        """Форматирование одной главы в текстовый блок."""
        ch_name = self.parser.decode_html_entities(prepared_chapter.get("name", "").strip())
        chapter_title = self.processor.chapter_formatter.format_chapter_title(
            ch_name, prepared_chapter["number"], volume, total_volumes
        )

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