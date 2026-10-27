"""
Диалог для предпросмотра содержимого главы
"""

import html as html_lib
import os
import re
import threading
from copy import copy
from typing import Any, Callable, Dict, Optional, TYPE_CHECKING
from urllib.parse import unquote, urljoin, urlsplit
import uuid

from PyQt6.QtCore import Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QTextCursor
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QLabel,
    QPushButton,
    QTextBrowser,
    QToolBar,
    QVBoxLayout,
)

from ..api import OperationCancelledError, RanobeLibAPI
from ..branches import find_branch, format_team_names
from ..cache import ChapterCache
from ..img import ImageHandler
from ..parser import RanobeLibParser
from ..settings import settings
from .scrollbar import apply_custom_scrollbars_floating
from .theme import DARK_TOKENS, get_current_tokens, get_theme_manager
from .thread_state import is_thread_started

if TYPE_CHECKING:
    from ..processing import ContentProcessor


_DEFAULT_SITE_BASE = "https://ranobelib.me/"
_IMAGE_PLACEHOLDER_HTML = (
    '<div class="image-container"><div class="image-placeholder">[Изображение не загружено]</div></div>'
)


def _decode_repeatedly(value: str, max_rounds: int = 3) -> str:
    """Возвращает полностью раскодированное представление строки для классификации."""
    decoded = value
    for _ in range(max_rounds):
        candidate = unquote(decoded)
        if candidate == decoded:
            break
        decoded = candidate
    return decoded


def _allowed_http_url(raw: Any, base_url: str = _DEFAULT_SITE_BASE) -> Optional[str]:
    """Приводит ссылку к абсолютному HTTP(S)-адресу; прочие схемы и файловые пути отклоняются."""
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value:
        return None
    base = base_url.strip() if isinstance(base_url, str) and base_url.strip() else _DEFAULT_SITE_BASE
    if not base.lower().startswith(("http://", "https://")):
        base = _DEFAULT_SITE_BASE
    if not base.endswith("/"):
        base += "/"

    decoded = _decode_repeatedly(value)
    if "\\" in decoded or any(ord(ch) < 32 for ch in decoded):
        return None

    try:
        parsed = urlsplit(value)
    except ValueError:
        return None

    if parsed.scheme:
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return None
        return value

    if " " in value:
        return None

    try:
        absolute = urljoin(base, value)
        resolved = urlsplit(absolute)
    except ValueError:
        return None
    if resolved.scheme.lower() not in ("http", "https") or not resolved.netloc:
        return None
    return absolute


class _PreviewAPI:
    """Приватный адаптер API: изолирует отмену предпросмотра от общего флага Download."""

    def __init__(self, api: RanobeLibAPI, stop_event: threading.Event):
        self._api = api
        self._stop = stop_event

    def __getattr__(self, name: str) -> Any:
        try:
            api = object.__getattribute__(self, "_api")
        except AttributeError:
            raise AttributeError(name) from None
        return getattr(api, name)

    @property
    def cancellation_event(self) -> threading.Event:
        """Локальное событие предпросмотра вместо общего события API."""
        return self._stop

    def make_request(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        """Обычные запросы выполняются с локальным событием отмены."""
        if kwargs.get("cancel_event") is None:
            kwargs["cancel_event"] = self._stop
        return self._api.make_request(*args, **kwargs)

    def _retry_request(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Повторы (включая загрузку изображений) прерываются локальной отменой."""
        if kwargs.get("cancel_event") is None:
            kwargs["cancel_event"] = self._stop
        return self._api._retry_request(func, *args, **kwargs)

    def get_chapter_content(
        self,
        slug: str,
        volume: str,
        number: str,
        branch_id: Optional[str] = None,
        event_sink: Optional[Any] = None,
        operation_id: Optional[str] = None,
        raise_on_error: bool = True,
    ) -> Dict[str, Any]:
        """Явный вызов базовой реализации вместо делегирования через __getattr__."""
        return RanobeLibAPI.get_chapter_content(
            self,
            slug,
            volume,
            number,
            branch_id,
            event_sink=event_sink,
            operation_id=operation_id,
            raise_on_error=raise_on_error,
        )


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
        cache: ChapterCache,
        *,
        processor_factory: Optional[Callable[..., "ContentProcessor"]] = None,
    ):
        super().__init__()
        self.cache = cache
        self.api = api
        self.parser = parser
        self.novel_info = novel_info
        self.chapter_info = chapter_info
        self.branch_id = branch_id
        self.image_handler = image_handler
        self.processor_factory = processor_factory
        self._stop = threading.Event()
        self._temp_files_to_delete = []
        self._result_emitted = False

    def request_stop(self):
        self._stop.set()

    def run(self):
        """Загружает содержимое главы"""
        try:
            if self._stop.is_set():
                raise OperationCancelledError("Операция отменена")
            from ..processing import ContentProcessor, _is_meaningful_html, without_images

            novel_id = str(self.novel_info.get("id"))
            options = settings.snapshot()

            image_folder = None
            if options.cache_chapters:
                image_folder = self.cache.get_image_dir(novel_id, is_cached=True)
                os.makedirs(image_folder, exist_ok=True)

            scoped_api = _PreviewAPI(self.api, self._stop)
            scoped_images = copy(self.image_handler)
            scoped_images.api = scoped_api
            scoped_images.options = options

            factory = self.processor_factory if self.processor_factory is not None else ContentProcessor.build
            processor = factory(
                api=scoped_api,
                parser=self.parser,
                image_handler=scoped_images,
                options=options,
                cache=self.cache,
            )

            branch_id_str = self.branch_id if self.branch_id and self.branch_id != "0" else "0"
            volume = str(self.chapter_info.get("volume", "1"))
            number = str(self.chapter_info.get("number", "1"))

            branch_info = find_branch(self.chapter_info, branch_id_str)
            if branch_info is None and branch_id_str != "0":
                branch_info = {"branch_id": branch_id_str}

            ch_data = {
                "chapter": self.chapter_info,
                "branch": branch_info,
            }

            processed_chapter = processor.prepare_single_chapter(ch_data, self.novel_info, image_folder)
            if self._stop.is_set():
                raise OperationCancelledError("Операция отменена")
            html_content = processed_chapter.get("html", "")

            fetched_name = processed_chapter.get("name")
            if fetched_name:
                self.title_loaded.emit(fetched_name)

            if html_content:
                body_match = re.search(r'<body[^>]*>(.*?)</body>', html_content, re.IGNORECASE | re.DOTALL)
                if body_match:
                    html_content = body_match.group(1).strip()

            if not html_content:
                raise ValueError("Содержимое главы пустое")

            if options.download_images:
                html_content = self._process_images_in_content(html_content)
            else:
                html_content = without_images(html_content)

            if not _is_meaningful_html(html_content):
                raise ValueError("Содержимое главы пустое")

            if options.cache_chapters and not processed_chapter.get("is_cached", False):
                self.chapter_cached.emit(novel_id, branch_id_str, volume, number)

            if self._stop.is_set():
                raise OperationCancelledError("Операция отменена")
            self._result_emitted = True
            self.content_loaded.emit(html_content, list(self._temp_files_to_delete))

        except OperationCancelledError:
            self.error_occurred.emit("Загрузка предпросмотра отменена")
        except Exception as e:
            self.error_occurred.emit(str(e))
        finally:
            if not getattr(self, '_result_emitted', False):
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
        def replace_image(match):
            if self._stop.is_set():
                raise OperationCancelledError("Операция отменена")

            raw_url = match.group(1)
            img_url = html_lib.unescape(raw_url).strip()
            try:
                if img_url.startswith('data:'):
                    return (
                        f'<div class="image-container"><img src="{raw_url.strip()}" '
                        f'alt="Изображение"></div>'
                    )

                novel_id = str(self.novel_info.get("id"))

                if img_url.startswith("images/"):
                    local_path = self.cache.resolve_cached_image_path(novel_id, img_url)
                    if not local_path:
                        return _IMAGE_PLACEHOLDER_HTML
                    res_url = QUrl.fromLocalFile(os.path.abspath(local_path)).toString()
                    return f'<div class="image-container"><img src="{res_url}" alt="Изображение"></div>'

                remote_url = _allowed_http_url(
                    img_url, getattr(self.api, "site_url", None) or _DEFAULT_SITE_BASE
                )
                if remote_url is None:
                    return _IMAGE_PLACEHOLDER_HTML

                if self._stop.is_set():
                    raise OperationCancelledError("Операция отменена")
                response = self.api.session.get(remote_url, timeout=10)
                if self._stop.is_set():
                    raise OperationCancelledError("Операция отменена")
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
                    lower_url = remote_url.lower()
                    if lower_url.endswith(".png") or ".png?" in lower_url:
                        ext = ".png"
                    elif lower_url.endswith(".gif") or ".gif?" in lower_url:
                        ext = ".gif"
                    elif lower_url.endswith(".webp") or ".webp?" in lower_url:
                        ext = ".webp"

                temp_filename = f"img_{uuid.uuid4().hex}{ext}"
                temp_dir = os.path.join(self.cache.cache_dir, f"preview_images_{novel_id}")
                os.makedirs(temp_dir, exist_ok=True)

                temp_path = os.path.join(temp_dir, temp_filename)
                with open(temp_path, "wb") as f:
                    f.write(response.content)

                if hasattr(self, '_temp_files_to_delete'):
                    self._temp_files_to_delete.append(temp_path)

                res_url = QUrl.fromLocalFile(os.path.abspath(temp_path)).toString()
                return f'<div class="image-container"><img src="{res_url}" alt="Изображение"></div>'

            except OperationCancelledError:
                raise
            except Exception as e:
                print(f"Ошибка загрузки изображения {img_url}: {e}")
                return _IMAGE_PLACEHOLDER_HTML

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
        cache: ChapterCache,
        parent=None,
    ):
        super().__init__(parent)
        self.cache = cache
        self.novel_info = novel_info
        self.chapter_info = chapter_info
        self.branch_id = branch_id
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.content_loader = None
        self.original_content = ""
        self._temp_files_to_delete = []
        self._is_closing = False
        self._shutting_down = False
        self._pending_result: int = QDialog.DialogCode.Rejected.value

        self.font_size = 12
        self.min_font_size = 8
        self.max_font_size = 24
        self.current_zoom_factor = 1.0

        self._preview_state: str = "loading"  # 'loading', 'content', 'error'
        self._last_error_message: Optional[str] = None
        self._chapter_name: Optional[str] = self.chapter_info.get("name")

        self._setup_ui()
        try:
            tm = get_theme_manager()
            tm.theme_changed.connect(self._on_theme_changed)

            def _safe_disconnect(*_args: Any) -> None:
                try:
                    tm.theme_changed.disconnect(self._on_theme_changed)
                except (RuntimeError, TypeError):
                    pass

            self.destroyed.connect(_safe_disconnect)
        except Exception:
            pass
        self._load_content()

    def _on_theme_changed(self, user_mode: str, effective_theme: str, tokens: Any) -> None:
        """Реакция на смену темы оформления."""
        if self._shutting_down or self._is_closing:
            return
        if self._preview_state == "loading":
            self._render_loading_display()
        elif self._preview_state == "error" and self._last_error_message:
            self._render_error_display(self._last_error_message)
        elif self._preview_state == "content" and self.original_content:
            self._update_content_display(reset_scroll=False)

    def _setup_ui(self):
        """Настройка интерфейса диалога"""
        self.setModal(False)
        self.setWindowFlags(Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("previewDialog")

        self.resize(800, 600)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        toolbar = QToolBar()
        toolbar.setObjectName("previewToolBar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)

        self._toolbar_shadow = QGraphicsDropShadowEffect(toolbar)
        self._toolbar_shadow.setBlurRadius(8)
        self._toolbar_shadow.setOffset(0, 2)
        self._toolbar_shadow.setColor(QColor(0, 0, 0, 40))
        toolbar.setGraphicsEffect(self._toolbar_shadow)

        decrease_font_btn = QPushButton("А⁻")
        decrease_font_btn.setToolTip("Уменьшить шрифт")
        decrease_font_btn.clicked.connect(self._decrease_font)
        toolbar.addWidget(decrease_font_btn)

        self.font_size_label = QLabel(f"{self.font_size}px")
        self.font_size_label.setObjectName("previewFontSizeLabel")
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
        self.content_area.setOpenLinks(False)
        self.content_area.anchorClicked.connect(self._on_anchor_clicked)
        self.content_area.document().setDocumentMargin(15)
        self.content_area.setFrameShape(QFrame.Shape.NoFrame)
        self.content_area.setObjectName("previewContentArea")
        apply_custom_scrollbars_floating(self.content_area)
        main_layout.addWidget(self.content_area)

        toolbar.raise_()

        self._update_window_title(self.chapter_info.get("name"))
        self._apply_font_size()

    def _on_anchor_clicked(self, url: QUrl) -> None:
        """Открывает во внешнем браузере только разрешённые HTTP(S)-ссылки."""
        try:
            raw = url.toString()
        except Exception:
            return
        if not raw:
            return
        if raw.startswith("#"):
            self.content_area.scrollToAnchor(raw[1:])
            return

        target = _allowed_http_url(raw, getattr(self.api, "site_url", None) or _DEFAULT_SITE_BASE)
        if target is None:
            return
        QDesktopServices.openUrl(QUrl(target))

    def _setup_content_styles(self):
        """Настройка стилей для содержимого"""
        try:
            tokens = get_current_tokens()
        except Exception:
            tokens = DARK_TOKENS

        text_color = tokens.text_primary
        accent_color = tokens.accent
        border_color = tokens.border_control
        muted_color = tokens.text_muted

        styles = f"""
        <style>
        body {{
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            font-size: {self.font_size}px;
            line-height: 1.3;
            color: {text_color};
            background-color: transparent;
        }}

        .chapter-heading {{
            text-align: center;
            font-weight: bold;
            margin: 0.5em 0 1.5em 0;
            text-indent: 0;
            color: {text_color};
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

        .image-placeholder {{
            color: {muted_color};
            text-align: center;
            padding: 20px;
            border: 1px dashed {border_color};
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
            border-left: 3px solid {accent_color};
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
            border-top: 1px solid {border_color};
            margin: 2em 0;
        }}
        </style>
        """
        return styles

    def _render_loading_display(self) -> None:
        """Отображает экран загрузки с актуальными цветами темы."""
        try:
            tokens = get_current_tokens()
        except Exception:
            tokens = DARK_TOKENS
        muted_color = tokens.text_muted

        self.content_area.setHtml(
            f"""
            <div style="text-align: center; color: {muted_color}; padding: 50px;">
                <p>Загрузка содержимого главы...</p>
            </div>
            """
        )

    def _render_error_display(self, error_message: str) -> None:
        """Отображает экран ошибки с актуальными цветами темы."""
        try:
            tokens = get_current_tokens()
        except Exception:
            tokens = DARK_TOKENS
        err_color = tokens.error

        self.content_area.setHtml(
            f"""
            <div style="text-align: center; color: {err_color}; padding: 50px;">
                <h3>Ошибка загрузки</h3>
                <p>{error_message}</p>
            </div>
            """
        )

    def _load_content(self):
        """Загружает содержимое главы в отдельном потоке"""
        if self._shutting_down:
            return
        if self.content_loader is not None and self.content_loader.isRunning():
            return

        self._preview_state = "loading"
        self._last_error_message = None
        self._render_loading_display()

        self.content_loader = ContentLoader(
            self.api, self.parser, self.novel_info, self.chapter_info, self.branch_id, self.image_handler, self.cache
        )
        self.content_loader.content_loaded.connect(self._on_content_loaded)
        self.content_loader.error_occurred.connect(self._on_content_error)
        self.content_loader.chapter_cached.connect(self._on_chapter_cached)
        self.content_loader.title_loaded.connect(self._on_title_loaded)
        self.content_loader.finished.connect(self._on_loader_finished)
        self.content_loader.start()

    def request_shutdown(self) -> None:
        """Прекращает загрузку содержимого без ожидания потока."""
        self._shutting_down = True
        loader = getattr(self, "content_loader", None)
        if loader is not None:
            try:
                loader.request_stop()
            except RuntimeError:
                pass
        try:
            self.hide()
        except RuntimeError:
            pass

    def finish_shutdown(self) -> None:
        """Завершает диалог при закрытии приложения с результатом Rejected."""
        self.done(QDialog.DialogCode.Rejected.value)

    def pending_loader(self):
        """Начатый загрузчик, ожидающий GUI-cleanup, либо None."""
        loader = getattr(self, "content_loader", None)
        return loader if is_thread_started(loader) else None

    def _loader_pending(self) -> bool:
        """Занят ли ещё загрузчик, включая ожидание GUI-cleanup."""
        return is_thread_started(getattr(self, "content_loader", None))

    def _on_loader_finished(self) -> None:
        """GUI-cleanup загрузчика: освобождение ссылки и временных файлов."""
        loader = self.sender()
        if loader is None or loader is not getattr(self, "content_loader", None):
            return
        self.content_loader = None
        if self._shutting_down or self._is_closing:
            self.done(self._pending_result)

    def _on_chapter_cached(self, novel_id: str, branch_id: str, volume: str, number: str) -> None:
        """Пересылка сигнала кэширования с защитой от позднего вызова."""
        if self._shutting_down or self._is_closing:
            return
        self.chapter_cached.emit(novel_id, branch_id, volume, number)

    def _on_content_loaded(self, content: str, temp_files: list):
        """Обработка успешной загрузки содержимого"""
        if self._shutting_down or self._is_closing:
            if temp_files:
                self._temp_files_to_delete.extend(temp_files)
            self._cleanup_temp_files()
            return
        try:
            self._preview_state = "content"
            self.original_content = content
            if hasattr(self, '_temp_files_to_delete'):
                self._temp_files_to_delete.extend(temp_files)
            self._update_content_display(reset_scroll=True)

        except Exception as e:
            self._on_content_error(f"Ошибка обработки содержимого: {e}")

    def _on_title_loaded(self, chapter_name: str) -> None:
        """Обработка получения названия главы из загрузчика."""
        if self._shutting_down or self._is_closing:
            return
        self._chapter_name = chapter_name
        self.chapter_info["name"] = chapter_name
        self._update_window_title(chapter_name)
        if self._preview_state == "content" and self.original_content:
            self._update_content_display(reset_scroll=False)

    def _format_chapter_title(self) -> str:
        """Форматирует заголовок главы в соответствии с настройками книги (group_by_volumes)."""
        volume = str(self.chapter_info.get("volume", "1"))
        number = str(self.chapter_info.get("number", "1"))
        name = getattr(self, "_chapter_name", None) or self.chapter_info.get("name")

        group_by_volumes = bool(settings.get("group_by_volumes", True))

        if not group_by_volumes and volume not in ("0", ""):
            title = f"Том {volume} Глава {number}"
        else:
            title = f"Глава {number}"

        if name:
            title += f" - {name}"

        return title

    def _update_window_title(self, chapter_name: str = None):
        """Обновляет заголовок окна индивидуальным названием главы"""
        if chapter_name:
            self._chapter_name = chapter_name
            self.chapter_info["name"] = chapter_name

        chapter_title = f"Глава {self.chapter_info.get('number', '?')}"
        name = getattr(self, "_chapter_name", None) or self.chapter_info.get("name")
        if name:
            chapter_title += f" - {name}"

        branch_info = find_branch(self.chapter_info, self.branch_id)
        team_name = format_team_names(branch_info)

        window_title = f"{chapter_title} [{team_name}]"
        self.setWindowTitle(window_title)

    def _update_content_display(self, reset_scroll: bool = False):
        """Обновляет отображение содержимого с текущими стилями"""
        if not self.original_content:
            return

        scroll_bar = self.content_area.verticalScrollBar()
        prev_scroll = 0 if reset_scroll else scroll_bar.value()

        prev_cursor = self.content_area.textCursor()
        anchor = prev_cursor.anchor()
        position = prev_cursor.position()

        chapter_title = self._format_chapter_title()
        title_html = (
            f'<h3 align="center" class="chapter-heading">'
            f'{html_lib.escape(chapter_title)}'
            f'</h3>\n'
        )
        styled_content = self._setup_content_styles() + title_html + self.original_content
        self.content_area.setHtml(styled_content)

        if not reset_scroll:
            try:
                new_cursor = self.content_area.textCursor()
                doc = self.content_area.document()
                char_count = doc.characterCount() if doc else 0
                max_pos = max(0, char_count - 1)

                clamped_anchor = min(max(0, anchor), max_pos)
                clamped_pos = min(max(0, position), max_pos)

                new_cursor.setPosition(clamped_anchor, QTextCursor.MoveMode.MoveAnchor)
                new_cursor.setPosition(clamped_pos, QTextCursor.MoveMode.KeepAnchor)
                self.content_area.setTextCursor(new_cursor)
            except Exception:
                pass
            scroll_bar.setValue(prev_scroll)
        else:
            scroll_bar.setValue(0)

        self.content_area.update()

    def _on_content_error(self, error_message: str):
        """Обработка ошибки загрузки"""
        if self._shutting_down or self._is_closing:
            return
        self._preview_state = "error"
        self._last_error_message = error_message
        self._render_error_display(error_message)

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

    def done(self, result: int) -> None:
        """Единый протокол завершения: close, reject (Esc) и accept."""
        if self._loader_pending():
            self._begin_loader_close(result)
            return
        self._cleanup_temp_files()
        super().done(result)

    def _begin_loader_close(self, result: int = QDialog.DialogCode.Rejected.value) -> None:
        """Запоминает результат, скрывает диалог и просит загрузчик остановиться."""
        self._pending_result = int(result)
        self._is_closing = True
        loader = getattr(self, "content_loader", None)
        if loader is not None:
            try:
                loader.request_stop()
            except RuntimeError:
                pass
        self.hide()

    def closeEvent(self, event):
        """Обработка закрытия диалога"""
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except Exception:
            pass

        if self._loader_pending():
            self._begin_loader_close(QDialog.DialogCode.Rejected.value)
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
            temp_dir = os.path.join(self.cache.cache_dir, f"preview_images_{novel_id}")
            try:
                if os.path.exists(temp_dir) and not os.listdir(temp_dir):
                    os.rmdir(temp_dir)
            except Exception:
                pass 