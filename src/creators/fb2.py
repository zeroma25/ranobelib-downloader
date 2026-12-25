"""
Модуль для создания FB2 файлов
"""

import base64
import datetime
import mimetypes
import os
import re
import tempfile
import xml.sax.saxutils as saxutils
from typing import Any, Dict, List, Optional, Set, Tuple

from bs4 import BeautifulSoup, Tag

from ..cache import extract_local_image_filename, resolve_safe_image_path, valid_image_basename
from ..events import ImageWarningEvent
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
        """Создание одного FB2-файла."""
        self._check_cancelled()
        cover_filename = novel_info.get("cover_filename")

        title = self.processor.metadata_extractor.extract_title_author_summary(novel_info)[0]
        name_suffix = f" — {volume_label}" if volume_label else ""
        description_xml = self._build_description_xml(
            novel_info, cover_filename, volume_key=volume_key, name_suffix=name_suffix
        )

        with self.processor.file_manager.safe_filename_context(
            title, self.extension, save_dir, name_suffix=name_suffix
        ) as fb2_filename:
            with open(fb2_filename, "w", encoding="utf-8") as f:
                f.write('<?xml version="1.0" encoding="utf-8"?>\n')
                f.write(f'<FictionBook xmlns="{self._FB2_NAMESPACE}" xmlns:l="{self._XLINK_NAMESPACE}">\n')
                f.write(description_xml + "\n")
                referenced_images = self._write_body_xml(
                    f, prepared_chapters, novel_info, total_volumes
                )
                self._write_binaries(f, image_folder, referenced_images, cover_filename,
                                     volume_key if volume_label else None)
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
                src_attr = str(img["src"])
                filename = extract_local_image_filename(src_attr, prefix="images/") or extract_local_image_filename(src_attr, prefix="")
                if filename:
                    referenced_images.add(filename)
                    new_tag = soup.new_tag("image", attrs={"l:href": f"#{filename}"})
                    img.replace_with(new_tag)
                else:
                    img.decompose()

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

    def _build_description_xml(
        self,
        novel_info: Dict[str, Any],
        cover_filename: Optional[str],
        *,
        volume_key: Optional[str] = None,
        name_suffix: str = "",
    ) -> str:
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
        safe_cover = cover_filename if (cover_filename and valid_image_basename(cover_filename)) else None
        cover_xml = (
            f"<coverpage>\n      <image l:href={saxutils.quoteattr('#' + safe_cover)}/>"
            f"\n    </coverpage>"
            if safe_cover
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
    <book-title>{saxutils.escape(title + name_suffix)}</book-title>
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
    <id>{self._document_id(novel_info, volume_key)}</id>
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
        all_referenced_images: Set[str] = set()

        total_volumes = self._resolve_total_volumes(novel_info, total_volumes)

        f.write("<body>\n")

        def process_and_write_chapter(
            index: int,
            prep: Dict[str, Any],
            v_num: str,
            translation_title: Optional[str] = None,
        ):
            self._check_cancelled()
            title = translation_title or self._chapter_title(prep, v_num, total_volumes)
            fb2_fragment, images = self._html_to_fb2(prep["html"])
            self._check_cancelled()
            all_referenced_images.update(images)
            
            f.write(f'<section id="ch{index}"><title><p>{saxutils.escape(title)}</p></title>\n')
            f.write(f"{fb2_fragment}\n")
            f.write("</section>\n")

        has_volumes = self.options.group_by_volumes and total_volumes > 1
        sorted_volumes = self._group_chapter_translations(prepared_chapters)
        for volume_index, (vol_num, chapter_groups) in enumerate(sorted_volumes, start=1):
            self._check_cancelled()
            if has_volumes:
                f.write(
                    f'<section id="volume-{volume_index}"><title><p>Том {saxutils.escape(vol_num)}</p></title>\n'
                )

            for group in chapter_groups:
                self._check_cancelled()
                first_index, first_prep = group[0]
                if len(group) == 1:
                    process_and_write_chapter(first_index, first_prep, vol_num)
                    continue

                group_title = self._chapter_group_title(group, vol_num, total_volumes)
                f.write(
                    f'<section id="group-ch{first_index}"><title><p>{saxutils.escape(group_title)}</p></title>\n'
                )
                for (index, prep), label in zip(group, self._translation_titles(group, vol_num, total_volumes)):
                    process_and_write_chapter(index, prep, vol_num, label)
                f.write("</section>\n")

            if has_volumes:
                f.write("</section>\n")
        f.write("</body>\n")

        return all_referenced_images

    def _write_binaries(
        self, f, image_folder: str, referenced_images: Set[str], cover_filename: Optional[str],
        volume_key: Optional[str] = None,
    ) -> None:
        """Потоковая запись блоков <binary> без удержания base64 в памяти."""
        if not os.path.exists(image_folder):
            return

        all_images: Set[str] = set()
        if cover_filename:
            if valid_image_basename(cover_filename):
                all_images.add(cover_filename)
            else:
                self.event_sink.emit(
                    ImageWarningEvent(
                        operation_id=self.operation_id,
                        reason=f"Обложка {cover_filename} недопустима, пропуск.",
                        filename=cover_filename,
                    )
                )

        for ref in referenced_images:
            if valid_image_basename(ref):
                all_images.add(ref)
            else:
                self.event_sink.emit(
                    ImageWarningEvent(
                        operation_id=self.operation_id,
                        reason=f"Изображение {ref} недопустимо, пропуск.",
                        filename=ref,
                    )
                )

        for filename in sorted(all_images):
            self._check_cancelled()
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
            mime = mimetypes.guess_type(str(safe_path))[0] or "image/jpeg"
            tmp = tempfile.SpooledTemporaryFile(max_size=512 * 1024, mode="w+", encoding="ascii")
            try:
                try:
                    with open(safe_path, "rb") as img:
                        stream = self._cover_stream(img, volume_key) if filename == cover_filename else img
                        while chunk := stream.read(57 * 1024):
                            self._check_cancelled()
                            tmp.write(base64.b64encode(chunk).decode("ascii"))
                    tmp.seek(0)
                except OSError as e:
                    self.event_sink.emit(
                        ImageWarningEvent(
                            operation_id=self.operation_id,
                            reason=f"Не удалось подготовить изображение {filename}: {e}",
                            filename=filename,
                        )
                    )
                    continue

                self._check_cancelled()
                f.write(f'<binary id={saxutils.quoteattr(filename)} content-type="{mime}">')
                while buf := tmp.read(64 * 1024):
                    self._check_cancelled()
                    f.write(buf)
                f.write("</binary>\n")
            finally:
                tmp.close()
