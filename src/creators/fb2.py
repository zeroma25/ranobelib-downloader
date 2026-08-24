"""
Модуль для создания FB2 файлов
"""

import base64
import datetime
import mimetypes
import os
import re
import xml.sax.saxutils as saxutils
from typing import Any, Dict, List, Optional, Set, Tuple

from bs4 import BeautifulSoup, Tag

from ..events import ImageWarningEvent, StatusEvent
from .base import BookCreator


_EMPTY_P_BR_RE = re.compile(r"<p>\s*<br\s*/?>\s*</p>", re.IGNORECASE)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_EMPTY_P_RE = re.compile(r"<p>\s*</p>", re.IGNORECASE)


class Fb2Creator(BookCreator):
    """Генератор книг в формате FB2."""

    format_name = "FB2"
    extension = "fb2"
    description = "Популярный в России формат на основе XML"

    _FB2_NAMESPACE = "http://www.gribuser.ru/xml/fictionbook/2.0"
    _XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"

    _INLINE_TAG_MAP = {
        "i": "emphasis",
        "em": "emphasis",
        "b": "strong",
        "strong": "strong",
        "s": "strikethrough",
        "strike": "strikethrough",
        "del": "strikethrough",
        "sub": "sub",
        "sup": "sup",
        "code": "code",
    }

    _INLINE_UNWRAP_TAGS = ["u", "ins", "mark", "span", "font", "small", "big", "abbr"]

    _HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")

    _GENRE_MAP = {
        "боевик": "det_action",
        "боевые искусства": "det_action",
        "вампиры": "vampire_book",
        "военное": "prose_military",
        "героическое фэнтези": "sf_heroic",
        "детектив": "detective",
        "исекай": "popadanec",
        "история": "prose_history",
        "киберпанк": "sf_cyberpunk",
        "комедия": "humor",
        "космос": "sf_space",
        "магия": "sf_fantasy",
        "мистика": "sf_horror",
        "научная фантастика": "sf",
        "полиция": "det_police",
        "постапокалиптика": "sf_social",
        "приключения": "adventure",
        "романтика": "love_contemporary",
        "самурайский боевик": "det_action",
        "сверхъестественное": "sf_horror",
        "триллер": "thriller",
        "ужасы": "sf_horror",
        "фантастика": "sf",
        "фэнтези": "sf_fantasy",
        "эротика": "love_erotica",
        "этти": "love_erotica",
        "апокалипсис": "sf",
        "армия": "prose_military",
        "военные": "prose_military",
        "драконы": "dragon_fantasy",
        "исторические": "prose_history",
        "преступники / криминал": "det_crime",
        "призраки / духи": "sf_horror",
        "путешествие в другой мир": "popadanec",
        "прыжки между мирами": "popadanec",
        "воспоминания из другого мира": "popadanec",
        "реинкарнация": "popadanec",
        "регрессия": "popadanec",
        "самураи": "adventure",
        "средневековье": "prose_history",
        "викторианская эпоха": "prose_history",
        "древний мир": "prose_history",
        "фэнтези мир": "sf_fantasy",
        "эльфы": "sf_fantasy",
        "демоны": "sf_fantasy",
        "боги": "sf_fantasy",
        "ведьма": "sf_fantasy",
        "зомби": "sf_horror",
        "межгалактическая война": "sf_space",
    }

    _FALLBACK_GENRE = "unrecognised"

    _PROGRAM_NAME = "RanobeLIB Downloader"

    _BLOCK_TAGS = {
        "p", "div", "ul", "ol", "li", "blockquote", "figure", "figcaption",
        "hr", "empty-line", "pre", "table", "thead", "tbody", "tr", "td", "th",
        "section", "article", "h1", "h2", "h3", "h4", "h5", "h6",
    }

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
        """Создание FB2-файла с главами новеллы."""
        self._check_cancelled()
        _, image_folder = self.processor.file_manager.prepare_dirs(novel_info.get("id"))

        if prepared_chapters is None:
            prepared_chapters = self.processor.chapter_loader.prepare_chapters(
                novel_info, chapters_data, selected_branch_id, image_folder
            )
        cover_filename = novel_info.get("cover_filename")

        description_xml = self._build_description_xml(novel_info, cover_filename)

        title = self.processor.metadata_extractor.extract_title_author_summary(novel_info)[0]
        
        with self.processor.file_manager.safe_filename_context(title, self.extension, save_dir) as fb2_filename:
            with open(fb2_filename, "w", encoding="utf-8") as f:
                f.write('<?xml version="1.0" encoding="utf-8"?>\n')
                f.write(f'<FictionBook xmlns="{self._FB2_NAMESPACE}" xmlns:l="{self._XLINK_NAMESPACE}">\n')
                f.write(description_xml + "\n")
                referenced_images = self._write_body_xml(
                    f, prepared_chapters, novel_info, total_volumes
                )
                self._write_binaries(f, image_folder, referenced_images, cover_filename)
                f.write("</FictionBook>")
                self._check_cancelled()

        return fb2_filename

    def _html_to_fb2(self, html: str) -> Tuple[str, Set[str]]:
        """Базовое преобразование HTML-контента в FB2-разметку."""
        html = _EMPTY_P_BR_RE.sub("<empty-line/>", html)
        html = _BR_RE.sub("</p><p>", html)
        html = _EMPTY_P_RE.sub("", html)

        soup = BeautifulSoup(html, "lxml")
        referenced_images: Set[str] = set()

        for img in soup.find_all("img"):
            if isinstance(img, Tag) and img.has_attr("src"):
                src = os.path.basename(str(img["src"]))
                referenced_images.add(src)
                new_tag = soup.new_tag("image", attrs={"l:href": f"#{src}"})
                img.replace_with(new_tag)

        for tag in soup.find_all(list(self._INLINE_TAG_MAP)):
            if isinstance(tag, Tag):
                tag.name = self._INLINE_TAG_MAP[tag.name]
        for tag in soup.find_all(self._INLINE_UNWRAP_TAGS):
            if isinstance(tag, Tag):
                tag.unwrap()
        for link in soup.find_all("a"):
            if isinstance(link, Tag):
                href = str(link.get("href", "")).strip()
                if href:
                    link.attrs = {"l:href": href}
                else:
                    link.unwrap()

        container = soup.body or soup

        output_parts: List[str] = []
        for element in container.contents:
            output_parts.extend(self._block_to_fb2(element))

        return "\n".join(output_parts), referenced_images

    def _block_to_fb2(self, element: Any) -> List[str]:
        """Преобразование узла HTML в элементы, допустимые внутри <section>."""
        if not isinstance(element, Tag):
            text = element.output_ready(formatter="minimal").strip()
            return [f"<p>{text}</p>"] if text else []

        name = element.name

        if name == "p" and "translator" in element.get("class", []):
            inner = element.decode_contents().strip()
            return [f"<epigraph><text-author>{inner}</text-author></epigraph>"] if inner else []

        if name == "image":
            return [f"<p>{str(element)}</p>"]

        if name in ("empty-line", "hr"):
            return ["<empty-line/>"] + self._children_to_fb2(element)

        if name == "figure":
            parts = [f"<p>{str(img)}</p>" for img in element.find_all("image")]
            caption = element.find("figcaption")
            if isinstance(caption, Tag):
                inner = caption.decode_contents().strip()
                if inner:
                    parts.append(f"<p>{inner}</p>")
            return parts

        if name in self._HEADING_TAGS:
            inner = element.decode_contents().strip()
            return [f"<subtitle>{inner}</subtitle>"] if inner else []

        if name == "blockquote":
            inner = "".join(self._paragraphs_from(element))
            return [f"<cite>{inner}</cite>"] if inner else []

        if name == "li":
            paragraphs = self._paragraphs_from(element)
            if paragraphs and paragraphs[0].startswith("<p>"):
                parent_name = element.parent.name if element.parent else "ul"
                if parent_name == "ol":
                    try:
                        idx = element.parent.find_all("li", recursive=False).index(element) + 1
                        bullet = f"{idx}. "
                    except ValueError:
                        bullet = "• "
                else:
                    bullet = "• "
                paragraphs[0] = paragraphs[0].replace("<p>", f"<p>{bullet}", 1)
            return paragraphs

        if name in ("ul", "ol"):
            if element.find_parent(["ul", "ol", "blockquote"]):
                return self._children_to_fb2(element)
            inner = "".join(self._children_to_fb2(element))
            return [f"<cite>{inner}</cite>"] if inner else []

        if name in ("thead", "tbody"):
            return self._children_to_fb2(element)

        if name in ("table", "tr"):
            inner = "".join(self._children_to_fb2(element))
            return [f"<{name}>{inner}</{name}>"] if inner else []

        if name in ("td", "th"):
            for block in element.find_all(list(self._BLOCK_TAGS)):
                if isinstance(block, Tag):
                    block.unwrap()
            inner = element.decode_contents().strip()
            return [f"<{name}>{inner}</{name}>"] if inner else [f"<{name}></{name}>"]

        return self._paragraphs_from(element)

    def _children_to_fb2(self, element: Tag) -> List[str]:
        """Преобразование всех потомков узла."""
        parts: List[str] = []
        for child in element.contents:
            parts.extend(self._block_to_fb2(child))
        return parts

    def _paragraphs_from(self, element: Tag) -> List[str]:
        """Содержимое узла как абзац FB2; вложенные блоки разбираются отдельно."""
        if any(isinstance(c, Tag) and c.name in self._BLOCK_TAGS for c in element.contents):
            return self._children_to_fb2(element)

        inner = element.decode_contents().strip()
        return [f"<p>{inner}</p>"] if inner else []

    def _build_description_xml(self, novel_info: Dict[str, Any], cover_filename: Optional[str]) -> str:
        """Создание XML-блока <description> для FB2."""
        title, author, annotation, genres = self.processor.metadata_extractor.extract_title_author_summary(novel_info)
        year = self.processor.metadata_extractor.extract_year(novel_info) or str(datetime.datetime.now().year)

        source_genres: List[str] = []
        fb2_genres: List[str] = []
        seen_genres: Set[str] = set()
        for raw_genre in genres:
            genre_name = str(raw_genre).strip() if raw_genre else ""
            key = genre_name.casefold()
            if not genre_name or key in seen_genres:
                continue
            seen_genres.add(key)
            source_genres.append(genre_name)

            code = self._GENRE_MAP.get(key)
            if code and code not in fb2_genres:
                fb2_genres.append(code)

        if not fb2_genres:
            fb2_genres.append(self._FALLBACK_GENRE)

        genres_xml = "\n    ".join(f"<genre>{g}</genre>" for g in fb2_genres)
        keywords_xml = (
            f"<keywords>{saxutils.escape(', '.join(source_genres))}</keywords>"
            if source_genres
            else ""
        )

        author_name = author.strip() if author else ""
        author_xml = (
            f"<author>\n      <nickname>"
            f"{saxutils.escape(author_name or 'Неизвестный автор')}"
            f"</nickname>\n    </author>"
        )
        cover_xml = (
            f"<coverpage>\n      <image l:href={saxutils.quoteattr('#' + cover_filename)}/>"
            f"\n    </coverpage>"
            if cover_filename
            else ""
        )

        if annotation:
            plain_annotation = BeautifulSoup(annotation, "lxml").get_text(separator="\n")
            annotation_lines = [
                f"      <p>{saxutils.escape(line.strip())}</p>" for line in plain_annotation.split("\n") if line.strip()
            ]
            annotation_body = "\n".join(annotation_lines)
            annotation_xml = f"<annotation>\n{annotation_body}\n    </annotation>"
        else:
            annotation_xml = ""

        year_xml = f"<date>{saxutils.escape(year)}</date>"
        doc_date = datetime.date.today().isoformat()

        slug = novel_info.get("slug_url") or f"{novel_info.get('id')}--{novel_info.get('slug')}"
        src_url_xml = f"<src-url>https://ranobelib.me/ru/book/{saxutils.escape(slug)}</src-url>"

        return f"""\
<description>
  <title-info>
    {genres_xml}
    {author_xml}
    <book-title>{saxutils.escape(title)}</book-title>
    {annotation_xml}
    {keywords_xml}
    {year_xml}
    {cover_xml}
    <lang>ru</lang>
  </title-info>
  <document-info>
    <author>
      <nickname>{self._PROGRAM_NAME}</nickname>
    </author>
    <program-used>{self._PROGRAM_NAME}</program-used>
    <date value="{doc_date}">{doc_date}</date>
    {src_url_xml}
    <id>ranobelib-{novel_info.get('id')}</id>
    <version>1.0</version>
  </document-info>
</description>"""

    def _write_body_xml(
        self,
        f,
        prepared_chapters: List[Dict[str, Any]],
        novel_info: Dict[str, Any],
        total_volumes: Optional[int] = None,
    ) -> Set[str]:
        """Потоковая запись XML-блока <body> и возвращение множества всех использованных изображений."""
        volume_chapters: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
        all_referenced_images: Set[str] = set()

        total_volumes = self._resolve_total_volumes(novel_info, total_volumes)

        self.event_sink.emit(
            StatusEvent(
                operation_id=self.operation_id,
                code="format.creating",
                message="📦 Создание FB2...",
                context={"format": "FB2"},
            )
        )
        
        for i, prep in enumerate(prepared_chapters, 1):
            self._check_cancelled()
            vol_num = str(prep["volume"])
            volume_chapters.setdefault(vol_num, []).append((i, prep))

        f.write("<body>\n")
        
        def process_and_write_chapter(index: int, prep: Dict[str, Any], v_num: str):
            self._check_cancelled()
            chapter_title = self._chapter_title(prep, v_num, total_volumes)
            fb2_fragment, images = self._html_to_fb2(prep["html"])
            self._check_cancelled()
            all_referenced_images.update(images)
            
            f.write(f'<section id="ch{index}"><title><p>{saxutils.escape(chapter_title)}</p></title>\n')
            f.write(f"{fb2_fragment}\n")
            f.write("</section>\n")

        sorted_volumes = self._group_by_volume(prepared_chapters)
        if self.options.group_by_volumes and total_volumes > 1 and volume_chapters:
            for vol_num, _ in sorted_volumes:
                f.write(f'<section id="vol{vol_num}"><title><p>Том {vol_num}</p></title>\n')
                for idx, prep in volume_chapters[vol_num]:
                    process_and_write_chapter(idx, prep, vol_num)
                f.write("</section>\n")
        elif volume_chapters:
            for vol_num, _ in sorted_volumes:
                for idx, prep in volume_chapters[vol_num]:
                    process_and_write_chapter(idx, prep, vol_num)
        f.write("</body>\n")

        return all_referenced_images

    def _write_binaries(
        self, f, image_folder: str, referenced_images: Set[str], cover_filename: Optional[str]
    ) -> None:
        """Потоковая запись блоков <binary> без удержания base64 в памяти."""
        if not os.path.exists(image_folder):
            return

        all_images = set(referenced_images)
        if cover_filename:
            all_images.add(cover_filename)

        for filename in sorted(all_images):
            self._check_cancelled()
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
            mime = mimetypes.guess_type(image_path)[0] or "image/jpeg"
            try:
                f.write(f'<binary id={saxutils.quoteattr(filename)} content-type="{mime}">')
                with open(image_path, "rb") as img:
                    while chunk := img.read(57 * 1024):
                        self._check_cancelled()
                        f.write(base64.b64encode(chunk).decode("ascii"))
                f.write("</binary>\n")
            except OSError as e:
                self.event_sink.emit(
                    ImageWarningEvent(
                        operation_id=self.operation_id,
                        reason=f"Не удалось добавить изображение {filename} в FB2: {e}",
                        filename=filename,
                    )
                )
