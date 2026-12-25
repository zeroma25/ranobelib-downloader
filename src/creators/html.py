"""
Модуль для создания HTML файлов
"""

import base64
import hashlib
import html as html_lib
import json
import mimetypes
import uuid
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup, Tag

from ..cache import extract_local_image_filename, resolve_safe_image_path, valid_image_basename
from ..events import ImageWarningEvent
from .base import BookCreator


class HtmlCreator(BookCreator):
    """Генератор книг в формате HTML."""

    format_name = "HTML"
    extension = "html"
    description = "Веб-страница со встроенными изображениями для чтения в браузере"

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
        """Создание одного HTML файла."""
        self._check_cancelled()
        cover_filename = novel_info.get("cover_filename")
        title, _, _, _ = self.processor.metadata_extractor.extract_title_author_summary(novel_info)
        name_suffix = f" — {volume_label}" if volume_label else ""

        with self.processor.file_manager.safe_filename_context(
            title, self.extension, save_dir, name_suffix=name_suffix
        ) as html_filename:
            with open(html_filename, "w", encoding="utf-8") as f:
                self._write_html_content(
                    f,
                    novel_info,
                    prepared_chapters,
                    cover_filename,
                    image_folder,
                    total_volumes,
                    name_suffix=name_suffix,
                    volume_key=volume_key if volume_label else None,
                )
                self._check_cancelled()

        return html_filename

    def _write_html_content(
        self,
        f,
        novel_info: Dict[str, Any],
        prepared_chapters: List[Dict[str, Any]],
        cover_filename: Optional[str],
        image_folder: str,
        total_volumes: Optional[int] = None,
        name_suffix: str = "",
        volume_key: Optional[str] = None,
    ) -> None:
        """Потоковая сборка полного HTML-содержимого книги."""
        title, author, summary, _ = self.processor.metadata_extractor.extract_title_author_summary(novel_info)
        title += name_suffix

        total_volumes = self._resolve_total_volumes(novel_info, total_volumes)
        toc_html = self._create_toc_html(prepared_chapters, total_volumes)
        image_token = uuid.uuid4().hex
        js_body, script_hash = self._get_javascript(image_token)
        head = self._create_html_head(title, js_body, script_hash)
        embedded_images: Dict[str, str] = {}

        f.write(f'<!DOCTYPE html>\n<html lang="ru">\n{head}\n')

        controls = """
<div id="controls-wrapper">
    <div id="controls">
        <button id="toggle-theme" title="Переключить тему">🌓</button>
        <button id="toggle-toc" title="Оглавление">📖</button>
    </div>
</div>"""
        sidebar = f'<nav id="toc-sidebar">{toc_html}</nav><div id="toc-overlay"></div>'

        f.write(f"<body>\n{controls}\n{sidebar}\n<main>\n")
        f.write(f"<h1>{html_lib.escape(self.parser.decode_html_entities(title))}</h1>\n")
        if author:
            f.write(f"<h2>{html_lib.escape(self.parser.decode_html_entities(author))}</h2>\n")
        if cover_filename and self.options.download_cover:
            if valid_image_basename(cover_filename):
                safe_cover_path = resolve_safe_image_path(image_folder, cover_filename, must_exist=True)
                if safe_cover_path is not None:
                    try:
                        mime_type = mimetypes.guess_type(str(safe_cover_path))[0] or "image/jpeg"
                        with open(safe_cover_path, "rb") as f_img:
                            cover = self._cover_stream(f_img, volume_key).read()
                            encoded_string = base64.b64encode(cover).decode("utf-8")
                        embedded_images[cover_filename] = f"data:{mime_type};base64,{encoded_string}"
                    except OSError as e:
                        self.event_sink.emit(
                            ImageWarningEvent(
                                operation_id=self.operation_id,
                                reason=f"Не удалось прочитать обложку {cover_filename}: {e}",
                                filename=cover_filename,
                            )
                        )
                    else:
                        image_id = html_lib.escape(cover_filename, quote=True)
                        f.write(f'<div class="cover"><img data-embedded-image="{image_id}" data-embedded-token="{image_token}" alt="Обложка"></div>\n')
                else:
                    self.event_sink.emit(
                        ImageWarningEvent(
                            operation_id=self.operation_id,
                            reason=f"Обложка {cover_filename} не найдена для встраивания, пропуск",
                            filename=cover_filename,
                        )
                    )
            else:
                self.event_sink.emit(
                    ImageWarningEvent(
                        operation_id=self.operation_id,
                        reason=f"Обложка {cover_filename} недопустима, пропуск",
                        filename=cover_filename,
                    )
                )

        if summary:
            f.write(f'<div class="summary">{summary}</div>\n')

        sorted_volumes = self._group_chapter_translations(prepared_chapters)
        for volume_index, (vol_num, chapter_groups) in enumerate(sorted_volumes, start=1):
            self._check_cancelled()
            if self.options.group_by_volumes and total_volumes > 1:
                f.write(
                    f'<h2 id="volume-{volume_index}">Том {html_lib.escape(vol_num)}</h2>\n'
                )

            for group in chapter_groups:
                self._check_cancelled()
                first_index, _ = group[0]
                group_title = self._chapter_group_title(group, vol_num, total_volumes)
                is_grouped = len(group) > 1
                if is_grouped:
                    f.write(f'<div class="chapter chapter-group" id="group-chapter-{first_index}">\n')
                    f.write(f'<h3 class="chapter-title">{html_lib.escape(group_title)}</h3>\n')

                labels = self._translation_titles(group, vol_num, total_volumes) if is_grouped else [""]
                for (index, prep), label in zip(group, labels):
                    self._check_cancelled()
                    chapter_id = f"chapter-{index}"
                    if is_grouped:
                        f.write(f'<div class="translation" id="{chapter_id}">\n')
                        f.write(f'<h4 class="translation-title">{html_lib.escape(label)}</h4>\n')
                    else:
                        f.write(f'<div class="chapter" id="{chapter_id}">\n')
                        f.write(f'<h3 class="chapter-title">{html_lib.escape(group_title)}</h3>\n')

                    embedded_html = self._embed_images_in_html(prep["html"], image_folder, embedded_images, image_token)
                    self._check_cancelled()
                    f.write(f'{embedded_html}\n</div>\n')

                if is_grouped:
                    f.write("</div>\n")

        f.write("</main>\n")
        if embedded_images:
            f.write(f'<script id="embedded-images" type="application/json" data-embedded-token="{image_token}">{{\n')
            for index, (filename, src) in enumerate(embedded_images.items()):
                self._check_cancelled()
                data_uri = self._embed_image_src(src, image_folder)
                entry = json.dumps({filename: data_uri}, ensure_ascii=True)[1:-1].replace("<", "\\u003c")
                if index:
                    f.write(",\n")
                f.write(entry)
            f.write("\n}</script>\n")
        f.write("</body>\n</html>\n")

    def _create_html_head(self, title: str, js_body: str, script_hash: str) -> str:
        """Создание секции <head> для HTML-документа."""
        decoded_title = html_lib.escape(self.parser.decode_html_entities(title))

        csp = (
            "default-src 'none'; "
            f"script-src 'sha256-{script_hash}'; "
            "style-src 'unsafe-inline'; "
            "img-src data: blob: https: http:; "
            "font-src 'none'; "
            "connect-src 'none'; "
            "frame-src 'none';"
        )

        style = """
<style>
    :root {
        --bg-color: #f9f9f9; --text-color: #333; --header-color: #1a1a1a;
        --border-color: #ddd; --summary-bg: #fff; --summary-border: #ccc;
        --button-bg: #fff; --button-shadow: rgba(0,0,0,0.15);
    }
    .dark-mode {
        --bg-color: #1e1e1e; --text-color: #ccc; --header-color: #f1f1f1;
        --border-color: #444; --summary-bg: #2a2a2a; --summary-border: #555;
        --button-bg: #333; --button-shadow: rgba(255,255,255,0.1);
    }
    body { 
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; 
        line-height: 1.6; padding: 1em; max-width: 800px; margin: auto; 
        background-color: var(--bg-color); color: var(--text-color); transition: background-color 0.3s, color 0.3s;
    }
    body.toc-is-open {
        overflow: hidden;
    }
    h1, h2, h3, h4.translation-title { text-align: center; color: var(--header-color); }
    h1 { font-size: 2.2em; }
    h2 { font-size: 1.8em; border-bottom: 2px solid var(--border-color); padding-bottom: 10px; margin-top: 1.5em;}
    h3 { font-size: 1.5em; }
    .cover img { max-width: 60%; height: auto; display: block; margin: 20px auto; border-radius: 8px; box-shadow: 0 4px 8px rgba(0,0,0,0.1); }
    .summary { background-color: var(--summary-bg); border-left: 4px solid var(--summary-border); padding: 1em; margin: 2em 0; white-space: pre-wrap; }
    .chapter { margin-top: 2em; padding-top: 1em; border-top: 1px solid var(--border-color); }
    .chapter-title { font-size: 1.5em; font-weight: bold; }
    .translation { margin-top: 1.5em; padding-top: 1em; border-top: 1px dashed var(--border-color); }
    .translation-title { font-size: 1.15em; overflow-wrap: anywhere; }
    p { margin: 1em 0; }
    img { max-width: 100%; height: auto; display: block; margin: 1em auto; border-radius: 4px; }
    
    #toc-sidebar {
        position: fixed; top: 0; left: 0; height: 100%; width: 300px;
        background-color: var(--bg-color); border-right: 1px solid var(--border-color);
        transform: translateX(-100%); transition: transform 0.3s ease-in-out, background-color 0.3s, border-color 0.3s;
        z-index: 1001; display: flex; flex-direction: column; padding: 0;
    }
    #toc-sidebar.open { transform: translateX(0); }
    #toc-header {
        position: sticky; top: 0; flex-shrink: 0;
        display: flex; align-items: center; cursor: pointer;
        padding: 1em; background-color: var(--bg-color);
        border-bottom: 1px solid var(--border-color);
        transition: background-color 0.3s, border-color 0.3s;
    }
    #toc-header h2 { text-align: left; margin: 0 0 0 1em; font-size: 1.2em; border-bottom: none; padding-bottom: 0; }
    #toc-header .back-arrow-svg { width: 1.2em; height: 1.2em; flex-shrink: 0; }
    #toc-sidebar .toc-main-list {
        list-style-type: none; padding: 1em; margin: 0;
        overflow-y: auto; flex-grow: 1; padding-bottom: 4vh;
    }
    #toc-sidebar li a { text-decoration: none; color: var(--text-color); display: block; padding: 8px 10px; border-radius: 4px; overflow-wrap: anywhere; }
    #toc-sidebar li a:hover { background-color: var(--summary-bg); }

    .toc-volume-header, .toc-chapter-header {
        cursor: pointer; padding: 8px 10px; border-radius: 4px;
        position: relative; user-select: none;
        padding-left: 25px;
    }
    .toc-chapter-header {
        display: block; width: 100%; box-sizing: border-box;
        border: none; background: none; color: var(--text-color);
        font: inherit; text-align: left; overflow-wrap: anywhere;
    }
    .toc-chapter-header:focus-visible { outline: 2px solid var(--header-color); outline-offset: 2px; }
    .toc-volume-header strong { font-weight: bold; }
    .toc-volume-header:hover, .toc-chapter-header:hover { background-color: var(--summary-bg); }
    .toc-volume-header::before, .toc-chapter-header::before {
        content: '▶'; position: absolute; left: 10px; top: 50%;
        transform: translateY(-50%) rotate(0deg);
        transition: transform 0.2s ease-in-out;
    }
    .toc-volume-header.open::before, .toc-chapter-header.open::before { transform: translateY(-50%) rotate(90deg); }
    .toc-volume-chapters, .toc-chapter-translations {
        list-style-type: none; padding-left: 15px;
        display: none;
    }
    .toc-volume-chapters.open, .toc-chapter-translations.open { display: block; }
    
    #toc-overlay {
        display: none; position: fixed; top: 0; left: 0;
        width: 100%; height: 100%; background: rgba(0,0,0,0.5); z-index: 1000;
    }
    #toc-overlay.open { display: block; }

    #controls-wrapper {
        position: fixed; bottom: 0; right: 0;
        width: 100px; height: 120px; z-index: 1002;
    }
    #controls {
        position: absolute; bottom: 20px; right: 20px;
        display: flex; flex-direction: column; gap: 10px;
        opacity: 0; pointer-events: none;
        transition: opacity 0.3s ease-in-out;
    }
    /* --- Desktop-specific rules --- */
    /* Show on hover, but NOT when scrolling */
    body:not(.is-scrolling) #controls-wrapper:hover #controls {
        opacity: 1;
        pointer-events: auto;
    }
    /* --- Touch-specific rule --- */
    /* Show when toggled via JS */
    #controls.visible {
        opacity: 1;
        pointer-events: auto;
    }
    #controls button {
        width: 50px; height: 50px; border-radius: 50%; border: none;
        background-color: var(--button-bg); color: var(--text-color);
        font-size: 24px; cursor: pointer; display: flex;
        align-items: center; justify-content: center;
        box-shadow: 0 2px 5px var(--button-shadow);
    }
</style>
"""

        return (
            "<head>\n"
            f'<meta charset="UTF-8">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{html_lib.escape(csp, quote=True)}">\n'
            f"<title>{decoded_title}</title>\n"
            f"{style}\n"
            f"<script>{js_body}</script>\n"
            "</head>"
        )



    def _create_toc_html(
        self, prepared_chapters: List[Dict[str, Any]], total_volumes: int
    ) -> str:
        """Создание HTML для оглавления."""
        header = """
<div id="toc-header">
    <svg class="back-arrow-svg" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 448 512"><path fill="currentColor" d="M9.4 233.4c-12.5 12.5-12.5 32.8 0 45.3l160 160c12.5 12.5 32.8 12.5 45.3 0s12.5-32.8 0-45.3L109.2 288 416 288c17.7 0 32-14.3 32-32s-14.3-32-32-32l-306.7 0L214.6 118.6c12.5-12.5 12.5-32.8 0-45.3s-32.8-12.5-45.3 0l-160 160z"></path></svg>
    <h2>Оглавление</h2>
</div>"""

        sorted_volumes = self._group_chapter_translations(prepared_chapters)

        has_volumes = self.options.group_by_volumes and total_volumes > 1

        toc_list_parts = ['<ul class="toc-main-list">']
        for vol_num, chapter_groups in sorted_volumes:
            self._check_cancelled()
            if has_volumes:
                toc_list_parts.append(
                    f'<li><div class="toc-volume-header open"><strong>Том {html_lib.escape(vol_num)}</strong></div><ul class="toc-volume-chapters open">'
                )

            for group in chapter_groups:
                self._check_cancelled()
                first_index, _ = group[0]
                chapter_title_raw = self._chapter_group_title(group, vol_num, total_volumes)
                chapter_title = html_lib.escape(chapter_title_raw)

                if len(group) == 1:
                    toc_list_parts.append(f'<li><a href="#chapter-{first_index}">{chapter_title}</a></li>')
                    continue

                list_id = f"toc-translations-{first_index}"
                toc_list_parts.append(
                    f'<li><button type="button" class="toc-chapter-header open" aria-expanded="true" '
                    f'aria-controls="{list_id}">{chapter_title}</button>'
                    f'<ul id="{list_id}" class="toc-chapter-translations open">'
                )
                for (index, _), label in zip(group, self._translation_titles(group, vol_num, total_volumes)):
                    toc_list_parts.append(f'<li><a href="#chapter-{index}">{html_lib.escape(label)}</a></li>')
                toc_list_parts.append("</ul></li>")

            if has_volumes:
                toc_list_parts.append("</ul></li>")
        toc_list_parts.append("</ul>")

        return header + "\n" + "\n".join(toc_list_parts)

    def _get_javascript(self, image_token: str) -> tuple[str, str]:
        """Возвращает (js_body, sha256_b64) для JS-кода интерактивности."""
        js_body = """
document.addEventListener('DOMContentLoaded', () => {
    const imageToken = __IMAGE_TOKEN__;
    const registry = document.querySelector('script#embedded-images[type="application/json"][data-embedded-token="' + imageToken + '"]');
    if (!registry) {
        return;
    }
    const imageUrls = new Map();
    for (const [filename, dataUri] of Object.entries(JSON.parse(registry.textContent))) {
        let url = dataUri;
        if (dataUri.startsWith('data:')) {
            const separator = dataUri.indexOf(',');
            const mimeType = dataUri.slice(5, separator).split(';')[0];
            const decoded = atob(dataUri.slice(separator + 1));
            const bytes = new Uint8Array(decoded.length);
            for (let index = 0; index < decoded.length; index++) {
                bytes[index] = decoded.charCodeAt(index);
            }
            url = URL.createObjectURL(new Blob([bytes], { type: mimeType }));
        }
        imageUrls.set(filename, url);
    }
    document.querySelectorAll('img[data-embedded-image]').forEach(img => {
        if (img.dataset.embeddedToken !== imageToken) {
            return;
        }
        const url = imageUrls.get(img.dataset.embeddedImage);
        if (url) {
            img.src = url;
        }
    });
});

document.addEventListener('DOMContentLoaded', () => {
    const body = document.body;
    const themeToggleButton = document.getElementById('toggle-theme');
    const tocToggleButton = document.getElementById('toggle-toc');
    const tocSidebar = document.getElementById('toc-sidebar');
    const tocOverlay = document.getElementById('toc-overlay');
    const tocHeader = document.getElementById('toc-header');
    const controls = document.getElementById('controls');
    const controlsWrapper = document.getElementById('controls-wrapper');
    const isTouch = ('ontouchstart' in window) || (navigator.maxTouchPoints > 0);

    const savedTheme = localStorage.getItem('theme');
    if (savedTheme === 'dark') {
        body.classList.add('dark-mode');
    }
    themeToggleButton.addEventListener('click', () => {
        body.classList.toggle('dark-mode');
        localStorage.setItem('theme', body.classList.contains('dark-mode') ? 'dark' : 'light');
    });

    const toggleTOC = () => {
        body.classList.toggle('toc-is-open');
        tocSidebar.classList.toggle('open');
        tocOverlay.classList.toggle('open');
    };
    tocToggleButton.addEventListener('click', toggleTOC);
    tocOverlay.addEventListener('click', toggleTOC);
    tocHeader.addEventListener('click', toggleTOC);
    tocSidebar.querySelectorAll('a').forEach(link => {
        link.addEventListener('click', (e) => {
            setTimeout(toggleTOC, 100);
        });
    });
    
    tocSidebar.querySelectorAll('.toc-volume-header, .toc-chapter-header').forEach(header => {
        header.addEventListener('click', () => {
            const isOpen = header.classList.toggle('open');
            header.setAttribute('aria-expanded', String(isOpen));
            const nestedList = header.nextElementSibling;
            if (nestedList && nestedList.matches('.toc-volume-chapters, .toc-chapter-translations')) {
                nestedList.classList.toggle('open', isOpen);
            }
        });
    });

    if (isTouch) {
        const mainContent = document.querySelector('main');
        if (mainContent) {
            mainContent.addEventListener('click', () => {
                controls.classList.toggle('visible');
            });
        }
        window.addEventListener('scroll', () => {
            if (controls.classList.contains('visible')) {
                controls.classList.remove('visible');
            }
        }, { passive: true });
    } else {
        let scrollTimeout;
        window.addEventListener('scroll', () => {
            body.classList.add('is-scrolling');
            clearTimeout(scrollTimeout);
            scrollTimeout = setTimeout(() => {
                body.classList.remove('is-scrolling');
            }, 150);
        }, { passive: true });
    }
});
"""
        js_body = js_body.replace("__IMAGE_TOKEN__", json.dumps(image_token))
        digest = hashlib.sha256(js_body.encode("utf-8")).digest()
        script_hash = base64.b64encode(digest).decode("ascii")
        return js_body, script_hash

    def _embed_image_src(self, src: str, image_folder: str) -> str:
        """Возвращает data URI для пути к изображению."""
        if not src or src.startswith("data:"):
            return src

        filename = extract_local_image_filename(src, prefix="images/") or extract_local_image_filename(src, prefix="")
        if not filename:
            self.event_sink.emit(
                ImageWarningEvent(
                    operation_id=self.operation_id,
                    reason=f"Недопустимый путь к изображению для встраивания: {src}",
                    filename=str(src),
                )
            )
            return src

        safe_path = resolve_safe_image_path(image_folder, filename, must_exist=True)
        if safe_path is None:
            self.event_sink.emit(
                ImageWarningEvent(
                    operation_id=self.operation_id,
                    reason=f"Изображение не найдено для встраивания: {src}",
                    filename=filename,
                )
            )
            return src

        try:
            mime_type = mimetypes.guess_type(str(safe_path))[0] or "image/jpeg"
            with open(safe_path, "rb") as f_img:
                encoded_string = base64.b64encode(f_img.read()).decode("utf-8")
            return f"data:{mime_type};base64,{encoded_string}"
        except OSError as e:
            self.event_sink.emit(
                ImageWarningEvent(
                    operation_id=self.operation_id,
                    reason=f"Не удалось прочитать изображение {safe_path}: {e}",
                    filename=filename,
                )
            )
            return src

    def _embed_images_in_html(
        self, html_content: str, image_folder: str, embedded_images: Dict[str, str], image_token: str
    ) -> str:
        """Замена локальных src ссылками на общий реестр изображений книги."""
        if not html_content or "<img" not in html_content.lower():
            return html_content

        soup = BeautifulSoup(html_content, "lxml")
        encoded: Dict[str, str] = {}

        for img in soup.find_all("img"):
            if not isinstance(img, Tag) or not img.has_attr("src"):
                continue

            src_attr = img["src"]
            src = str(src_attr[0] if isinstance(src_attr, list) else src_attr)
            filename = extract_local_image_filename(src, prefix="images/") or extract_local_image_filename(src, prefix="")
            if filename:
                embedded_images.setdefault(filename, src)
                img["data-embedded-image"] = filename
                img["data-embedded-token"] = image_token
                del img["src"]
            else:
                if src not in encoded:
                    encoded[src] = self._embed_image_src(src, image_folder)
                img["src"] = encoded[src]

        container = soup.body if soup.body else soup
        return "".join(str(c) for c in container.contents)
