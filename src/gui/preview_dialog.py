"""
Диалог для предпросмотра содержимого главы
"""

from typing import Any, Dict
import threading

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QDialog, QLabel, QPushButton, QTextBrowser, QToolBar, QVBoxLayout

from ..api import OperationCancelledError, RanobeLibAPI
from ..branches import extract_branch_id
from ..img import ImageHandler
from ..parser import RanobeLibParser


class ContentLoader(QThread):
    """Рабочий поток для загрузки содержимого главы"""

    content_loaded = pyqtSignal(str, list)
    error_occurred = pyqtSignal(str)
    chapter_cached = pyqtSignal(str, str, str, str)
    title_loaded = pyqtSignal(str)

    def __init__(
        self,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        novel_info: Dict[str, Any],
        chapter_info: Dict[str, Any],
        branch_id: str,
        image_handler: ImageHandler,
    ):
        super().__init__()
        self.api = api
        self.parser = parser
        self.novel_info = novel_info
        self.chapter_info = chapter_info
        self.branch_id = branch_id
        self.image_handler = image_handler
        self._stop = threading.Event()
        self._temp_files_to_delete = []
        self._result_emitted = False

    def request_stop(self):
        self._stop.set()

    def run(self):
        """Загружает содержимое главы"""
        try:
            if self._stop.is_set():
                return
            from ..settings import USER_DATA_DIR, settings
            from ..processing import ContentProcessor
            import os

            novel_id = str(self.novel_info.get("id"))
            options = settings.snapshot()

            if options.cache_chapters:
                image_folder = os.path.join(USER_DATA_DIR, "cache", f"cache_images_{novel_id}")
                os.makedirs(image_folder, exist_ok=True)

                processor = ContentProcessor(self.api, self.parser, self.image_handler, options)

                branch_id_str = self.branch_id if self.branch_id and self.branch_id != "0" else "0"
                volume = str(self.chapter_info.get("volume", "1"))
                number = str(self.chapter_info.get("number", "1"))

                branch_info = next(
                    (
                        b
                        for b in self.chapter_info.get("branches", [])
                        if extract_branch_id(b) == str(branch_id_str)
                    ),
                    {"branch_id": branch_id_str} if branch_id_str != "0" else None
                )

                ch_data = {
                    "chapter": self.chapter_info,
                    "branch": branch_info
                }

                from ..cache import ChapterCache
                cache = ChapterCache()
                is_from_cache = False

                cached = cache.get_chapter(novel_id, branch_id_str, volume, number)
                if cached and cached.get("html"):
                    is_from_cache = True

                processed_chapter = processor.chapter_loader._process_single_chapter(ch_data, self.novel_info, image_folder)
                html_content = processed_chapter.get("html", "")

                fetched_name = processed_chapter.get("name")
                if fetched_name:
                    self.title_loaded.emit(fetched_name)

                if html_content:
                    import re
                    body_match = re.search(r'<body[^>]*>(.*?)</body>', html_content, re.IGNORECASE | re.DOTALL)
                    if body_match:
                        html_content = body_match.group(1).strip()

                if not html_content:
                    raise ValueError("Содержимое главы пустое")

                if not is_from_cache:
                    self.chapter_cached.emit(novel_id, branch_id_str, volume, number)

                html_content = self._process_images_in_content(html_content)
                self._result_emitted = True
                self.content_loaded.emit(html_content, list(self._temp_files_to_delete))
            else:
                novel_slug = self.novel_info.get("slug_url") or f"{novel_id}--{self.novel_info.get('slug')}"
                if not novel_slug:
                    raise ValueError("Slug новеллы не найден")

                volume = str(self.chapter_info.get("volume", "1"))
                number = str(self.chapter_info.get("number", "1"))
                branch_id = self.branch_id if self.branch_id and self.branch_id != "0" else None

                chapter_data = self.api.get_chapter_content(novel_slug, volume, number, branch_id)
                if not chapter_data:
                    raise ValueError("Данные главы не получены")

                html_content = ""
                if chapter_data.get("content"):
                    chapter_name = chapter_data.get("name")
                    if chapter_name:
                        self.title_loaded.emit(chapter_name)
                    content = chapter_data["content"]
                    if isinstance(content, dict) and content.get("type") == "doc" and content.get("content"):
                        html_content = self.parser.json_to_html(
                            content["content"], chapter_data.get("attachments", [])
                        )
                    else:
                        html_content = str(content)

                if html_content:
                    from bs4 import BeautifulSoup, Tag
                    from ..processing import HtmlProcessor
                    from ..settings import DownloadOptions

                    html_processor = HtmlProcessor(None, None, DownloadOptions())

                    soup = BeautifulSoup(html_content, "lxml")
                    for img in soup.find_all("img"):
                        if isinstance(img, Tag):
                            img.insert_before(soup.new_tag("br"))
                            img.insert_after(soup.new_tag("br"))

                    html_processor.cleanup_html_text(soup)
                    html_content = html_processor.convert_br_to_paragraphs(soup)

                    soup = BeautifulSoup(html_content, "lxml")
                    html_content = str(soup)

                    import re
                    body_match = re.search(r'<body[^>]*>(.*?)</body>', html_content, re.IGNORECASE | re.DOTALL)
                    if body_match:
                        html_content = body_match.group(1).strip()

                if not html_content:
                    raise ValueError("Содержимое главы пустое")
                html_content = self._process_images_in_content(html_content)
                self._result_emitted = True
                self.content_loaded.emit(html_content, list(self._temp_files_to_delete))

        except OperationCancelledError:
            return
        except Exception as e:
            self.error_occurred.emit(str(e))
        finally:
            if not getattr(self, '_result_emitted', False):
                import os
                for file_path in getattr(self, '_temp_files_to_delete', []):
                    try:
                        if os.path.exists(file_path):
                            os.remove(file_path)
                    except Exception:
                        pass
                if hasattr(self, '_temp_files_to_delete'):
                    self._temp_files_to_delete.clear()

            self.api.close_thread_session()

    def _process_images_in_content(self, content: str) -> str:
        """Обрабатывает изображения в содержимом, сохраняя их во временную папку"""
        import re

        def replace_image(match):
            if self._stop.is_set():
                return f'<div class="image-container"><div style="color: #888; text-align: center; padding: 20px; border: 1px dashed #555; border-radius: 4px;">[Загрузка отменена]</div></div>'

            img_url = match.group(1)
            try:
                import os
                if img_url.startswith('data:'):
                    return f'<div class="image-container"><img src="{img_url}" alt="Изображение"></div>'

                from ..settings import USER_DATA_DIR
                from PyQt6.QtCore import QUrl

                novel_id = str(self.novel_info.get("id"))

                check_paths = [
                    img_url,
                    os.path.join(USER_DATA_DIR, "cache", f"cache_images_{novel_id}", os.path.basename(img_url)) if img_url.startswith("images/") else "",
                    os.path.join(USER_DATA_DIR, "cache", f"temp_images_{novel_id}", os.path.basename(img_url)) if img_url.startswith("images/") else ""
                ]

                local_path = None
                for path in check_paths:
                    if path and os.path.exists(path):
                        local_path = path
                        break

                if local_path:
                    res_url = QUrl.fromLocalFile(os.path.abspath(local_path)).toString()
                    return f'<div class="image-container"><img src="{res_url}" alt="Изображение"></div>'

                if img_url.startswith('/'):
                    img_url = f"https://ranobelib.me{img_url}"
                elif not img_url.startswith(('http://', 'https://')):
                    img_url = f"https://ranobelib.me/{img_url}"

                response = self.api.session.get(img_url, timeout=10)
                if self._stop.is_set():
                    return f'<div class="image-container"><div style="color: #888; text-align: center; padding: 20px; border: 1px dashed #555; border-radius: 4px;">[Загрузка отменена]</div></div>'
                response.raise_for_status()

                content_type = response.headers.get("content-type", "").lower()
                ext = ".jpg"
                if "image/png" in content_type:
                    ext = ".png"
                elif "image/gif" in content_type:
                    ext = ".gif"
                elif "image/webp" in content_type:
                    ext = ".webp"
                elif "image/svg" in content_type:
                    ext = ".svg"
                else:
                    lower_url = img_url.lower()
                    if lower_url.endswith(".png") or ".png?" in lower_url:
                        ext = ".png"
                    elif lower_url.endswith(".gif") or ".gif?" in lower_url:
                        ext = ".gif"
                    elif lower_url.endswith(".webp") or ".webp?" in lower_url:
                        ext = ".webp"

                import uuid
                temp_filename = f"img_{uuid.uuid4().hex}{ext}"
                temp_dir = os.path.join(USER_DATA_DIR, "cache", f"preview_images_{novel_id}")
                os.makedirs(temp_dir, exist_ok=True)

                temp_path = os.path.join(temp_dir, temp_filename)
                with open(temp_path, "wb") as f:
                    f.write(response.content)

                if hasattr(self, '_temp_files_to_delete'):
                    self._temp_files_to_delete.append(temp_path)

                res_url = QUrl.fromLocalFile(os.path.abspath(temp_path)).toString()
                return f'<div class="image-container"><img src="{res_url}" alt="Изображение"></div>'

            except Exception as e:
                print(f"Ошибка загрузки изображения {img_url}: {e}")
                return f'<div class="image-container"><div style="color: #888; text-align: center; padding: 20px; border: 1px dashed #555; border-radius: 4px;">[Изображение не загружено]</div></div>'

        pattern = r'<img[^>]*src=["\']([^"\']+)["\'][^>]*>'
        processed_content = re.sub(pattern, replace_image, content)
        processed_content = re.sub(r'<p[^>]*>\s*(<div class="image-container">.*?</div>)\s*(</p>)?', r'\1', processed_content, flags=re.IGNORECASE | re.DOTALL)
        processed_content = re.sub(r'(<div class="image-container">.*?</div>)\s*</p>', r'\1', processed_content, flags=re.IGNORECASE | re.DOTALL)

        return processed_content


class PreviewDialog(QDialog):
    """Диалог для предпросмотра главы с настройками отображения"""

    chapter_cached = pyqtSignal(str, str, str, str)

    def __init__(
        self,
        novel_info: Dict[str, Any],
        chapter_info: Dict[str, Any],
        branch_id: str,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        parent=None,
    ):
        super().__init__(parent)
        self.novel_info = novel_info
        self.chapter_info = chapter_info
        self.branch_id = branch_id
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.content_loader = None
        self.original_content = ""
        self._temp_files_to_delete = []

        self.font_size = 12
        self.min_font_size = 8
        self.max_font_size = 24
        self.base_zoom_factor = 1.0
        self.current_zoom_factor = 1.0

        self._setup_ui()
        self._load_content()

    def _setup_ui(self):
        """Настройка интерфейса диалога"""
        self.setModal(False)
        self.setWindowFlags(Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("previewDialog")

        self._update_window_title(self.chapter_info.get("name"))
        self.resize(800, 600)

        main_layout = QVBoxLayout(self)

        toolbar = QToolBar()
        toolbar.setMovable(False)

        decrease_font_btn = QPushButton("А⁻")
        decrease_font_btn.setToolTip("Уменьшить шрифт")
        decrease_font_btn.clicked.connect(self._decrease_font)
        toolbar.addWidget(decrease_font_btn)

        self.font_size_label = QLabel(f"{self.font_size}px")
        self.font_size_label.setMinimumWidth(40)
        self.font_size_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        toolbar.addWidget(self.font_size_label)

        increase_font_btn = QPushButton("А⁺")
        increase_font_btn.setToolTip("Увеличить шрифт")
        increase_font_btn.clicked.connect(self._increase_font)
        toolbar.addWidget(increase_font_btn)

        toolbar.addSeparator()

        reset_font_btn = QPushButton("Сброс")
        reset_font_btn.setToolTip("Сбросить размер шрифта")
        reset_font_btn.clicked.connect(self._reset_font)
        toolbar.addWidget(reset_font_btn)

        main_layout.addWidget(toolbar)

        self.content_area = QTextBrowser()
        self.content_area.setReadOnly(True)
        self.content_area.setOpenExternalLinks(False)
        self.content_area.document().setDocumentMargin(15)

        main_layout.addWidget(self.content_area)

        self._apply_font_size()

    def _setup_content_styles(self):
        """Настройка стилей для содержимого"""
        styles = f"""
        <style>
        body {{
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            font-size: {self.font_size}px;
            line-height: 1.3;
            color: #e0e0e0;
            background-color: transparent;
        }}

        p {{
            text-indent: 15px;  /* Красная строка */
            margin: 0.5em 0;
            text-align: justify;
        }}

        h1, h2, h3, h4, h5, h6 {{
            text-indent: 0;
            margin: 1.5em 0 1em 0;
            font-weight: bold;
        }}

        h1 {{ font-size: {self.font_size + 6}px; }}
        h2 {{ font-size: {self.font_size + 4}px; }}
        h3 {{ font-size: {self.font_size + 2}px; }}

        .image-container {{
            display: block;
            margin: 2em 0;
            text-align: center;
            clear: both;
        }}

        .image-container img {{
            max-width: 100%;
            height: auto;
            display: inline-block;
            border-radius: 4px;
        }}

        /* Обеспечиваем отступы от текста */
        p + .image-container {{
            margin-top: 2em;
        }}

        .image-container + p {{
            margin-top: 2em;
        }}

        .image-container + * {{
            margin-top: 1.5em;
        }}

        blockquote {{
            border-left: 3px solid #2a82da;
            padding-left: 1em;
            margin: 1em 0;
            font-style: italic;
        }}

        em, i {{
            font-style: italic;
        }}

        strong, b {{
            font-weight: bold;
        }}

        hr {{
            border: none;
            border-top: 1px solid #555555;
            margin: 2em 0;
        }}
        </style>
        """
        return styles

    def _load_content(self):
        """Загружает содержимое главы в отдельном потоке"""
        if self.content_loader is not None and self.content_loader.isRunning():
            return

        self.content_area.setHtml(
            f"""
            <div style="text-align: center; color: #888888; padding: 50px;">
                <p>Загрузка содержимого главы...</p>
            </div>
            """
        )

        self.content_loader = ContentLoader(
            self.api, self.parser, self.novel_info, self.chapter_info, self.branch_id, self.image_handler
        )
        self.content_loader.content_loaded.connect(self._on_content_loaded)
        self.content_loader.error_occurred.connect(self._on_content_error)
        self.content_loader.chapter_cached.connect(self.chapter_cached.emit)
        self.content_loader.title_loaded.connect(self._update_window_title)
        self.content_loader.start()

    def _on_content_loaded(self, content: str, temp_files: list):
        """Обработка успешной загрузки содержимого"""
        try:
            self.original_content = content
            if hasattr(self, '_temp_files_to_delete'):
                self._temp_files_to_delete.extend(temp_files)
            self._update_content_display()

        except Exception as e:
            self._on_content_error(f"Ошибка обработки содержимого: {e}")

    def _update_window_title(self, chapter_name: str = None):
        """Обновляет заголовок окна индивидуальным названием главы"""
        chapter_title = f"Глава {self.chapter_info.get('number', '?')}"
        if chapter_name:
            chapter_title += f" - {chapter_name}"

        branch_info = None
        for branch in self.chapter_info.get("branches", []):
            if extract_branch_id(branch) == str(self.branch_id):
                branch_info = branch
                break

        team_name = "Неизвестный переводчик"
        if branch_info and isinstance(branch_info, dict):
            teams = branch_info.get("teams", [])
            if teams:
                team_names = [team.get("name", "") for team in teams if team.get("name")]
                if team_names:
                    team_name = ", ".join(team_names)

        window_title = f"{chapter_title} [{team_name}]"
        self.setWindowTitle(window_title)

    def _update_content_display(self):
        """Обновляет отображение содержимого с текущими стилями"""
        if self.original_content:
            styled_content = self._setup_content_styles() + self.original_content
            self.content_area.clear()
            self.content_area.setHtml(styled_content)
            self.content_area.verticalScrollBar().setValue(0)
            self.content_area.update()
            self.content_area.repaint()

    def _on_content_error(self, error_message: str):
        """Обработка ошибки загрузки"""
        self.content_area.setHtml(
            f"""
            <div style="text-align: center; color: #e74c3c; padding: 50px;">
                <h3>Ошибка загрузки</h3>
                <p>{error_message}</p>
            </div>
            """
        )

    def _increase_font(self):
        """Увеличивает размер шрифта"""
        if self.font_size < self.max_font_size:
            self.font_size += 1
            self.content_area.zoomIn(1)
            self.current_zoom_factor *= 1.1
            self.font_size_label.setText(f"{self.font_size}px")

    def _decrease_font(self):
        """Уменьшает размер шрифта"""
        if self.font_size > self.min_font_size:
            self.font_size -= 1
            self.content_area.zoomOut(1)
            self.current_zoom_factor /= 1.1
            self.font_size_label.setText(f"{self.font_size}px")

    def _reset_font(self):
        """Сбрасывает размер шрифта к значению по умолчанию"""
        if self.current_zoom_factor > 1.0:
            while self.current_zoom_factor > 1.05:
                self.content_area.zoomOut(1)
                self.current_zoom_factor /= 1.1
        elif self.current_zoom_factor < 1.0:
            while self.current_zoom_factor < 0.95:
                self.content_area.zoomIn(1)
                self.current_zoom_factor *= 1.1

        self.font_size = 12
        self.current_zoom_factor = 1.0
        self.font_size_label.setText(f"{self.font_size}px")

    def _apply_font_size(self):
        """Применяет новый размер шрифта"""
        self.font_size_label.setText(f"{self.font_size}px")
        self._update_content_display()

    def closeEvent(self, event):
        """Обработка закрытия диалога"""
        if getattr(self, '_is_closing', False):
            self._cleanup_temp_files()
            super().closeEvent(event)
            return

        if self.content_loader and self.content_loader.isRunning():
            self._is_closing = True
            self.content_loader.request_stop()
            self.content_loader.finished.connect(self.close)
            self.hide()
            event.ignore()
            return

        self._cleanup_temp_files()
        super().closeEvent(event)

    def _cleanup_temp_files(self):
        if hasattr(self, '_temp_files_to_delete'):
            import os
            for file_path in self._temp_files_to_delete:
                try:
                    if os.path.exists(file_path):
                        os.remove(file_path)
                except Exception as e:
                    print(f"Ошибка удаления временного файла {file_path}: {e}")
            self._temp_files_to_delete.clear()

            novel_id = str(self.novel_info.get("id"))
            from ..settings import USER_DATA_DIR
            temp_dir = os.path.join(USER_DATA_DIR, "cache", f"preview_images_{novel_id}")
            try:
                if os.path.exists(temp_dir) and not os.listdir(temp_dir):
                    os.rmdir(temp_dir)
            except Exception:
                pass 