"""
Выбор обложки книги и фоновая загрузка галереи, миниатюр и предпросмотра.
"""

import logging
import os
import threading
from concurrent.futures import as_completed
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import (
    QBuffer, QByteArray, QIODevice, QItemSelectionModel, QObject, QSignalBlocker,
    QSize, QThread, QTimer, Qt, pyqtSignal,
)
from PyQt6.QtGui import QIcon, QImage, QImageReader, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton,
    QRadioButton, QSizePolicy, QStyle, QToolButton, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ...api import OperationCancelledError, ScopedAPI
from ...events import NULL_EVENT_SINK
from ...img import CoverSource, ImageHandler, read_local_image
from ...settings import settings
from ..gui_state import get_gui_state
from ..thread_state import is_thread_started
from ..utils import show_error_message

COVER_NODE_ROLE = Qt.ItemDataRole.UserRole + 30
COVER_KEY_ROLE = Qt.ItemDataRole.UserRole + 31
THUMBNAIL_SIZE = QSize(52, 72)
logger = logging.getLogger(__name__)


def is_cover_item(item: Optional[QTreeWidgetItem]) -> bool:
    """Отделяет раздел обложек от томов, глав и переводов."""
    return item is not None and item.data(0, COVER_NODE_ROLE) in (
        "root", "choice", "local", "retry", "status",
    )


def cover_url(cover: Dict[str, Any], thumbnail: bool = False) -> Optional[str]:
    keys = ("thumbnail", "md", "default", "orig") if thumbnail else ("orig", "default", "md", "thumbnail")
    return next((cover[key] for key in keys if isinstance(cover.get(key), str) and cover[key].strip()), None)


def _cover_key(cover: Dict[str, Any]) -> str:
    return str(cover.get("filename") or cover_url(cover) or "default")


@dataclass(frozen=True)
class CoverChoice:
    key: str
    cover: Dict[str, Any] = field(default_factory=dict)
    number: Optional[int] = None
    is_default: bool = False
    local_path: Optional[str] = None

    @property
    def title(self) -> str:
        if self.local_path:
            return os.path.basename(self.local_path)
        title = f"Обложка №{self.number}" if self.number is not None else "Стандартная обложка"
        return title + (" (по умолчанию)" if self.is_default else "")

    @property
    def summary(self) -> str:
        if self.local_path:
            return os.path.basename(self.local_path)
        title = f"вариант №{self.number}" if self.number is not None else "стандартная"
        return title + (" (по умолчанию)" if self.is_default else "")

    @property
    def source(self) -> Optional[CoverSource]:
        if self.local_path:
            return CoverSource(local_path=self.local_path)
        url = cover_url(self.cover)
        return CoverSource(url=url) if url else None


def make_cover_choices(default_cover: Dict[str, Any], covers: List[Dict[str, Any]]) -> List[CoverChoice]:
    """Нумерует варианты в порядке ответа."""
    result: List[CoverChoice] = []
    seen = set()
    default_filename = default_cover.get("filename")
    for entry in covers:
        cover = entry.get("cover") if isinstance(entry, dict) else None
        if not isinstance(cover, dict) or not cover_url(cover):
            continue
        key = _cover_key(cover)
        if key in seen:
            continue
        seen.add(key)
        is_default = bool(default_filename and cover.get("filename") == default_filename)
        result.append(CoverChoice(
            _cover_key(default_cover) if is_default else key,
            {**default_cover, **cover} if is_default else dict(cover),
            number=len(result) + 1, is_default=is_default,
        ))
    if not any(choice.is_default for choice in result):
        result.append(CoverChoice(_cover_key(default_cover), dict(default_cover), is_default=True))
    return result


def _read_cover_image(source: CoverSource, api, cache, size: QSize) -> QImage:
    if source.local_path:
        content, _ = read_local_image(source.local_path)
    else:
        content, _, _ = ImageHandler(api, cache)._fetch_image(source.url, event_sink=NULL_EVENT_SINK)
    buffer = QBuffer()
    buffer.setData(QByteArray(content))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    original_size = reader.size()
    if original_size.isValid() and (original_size.width() > size.width() or original_size.height() > size.height()):
        reader.setScaledSize(original_size.scaled(size, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError("Не удалось прочитать изображение обложки.")
    return image


class CoverImageWorker(QThread):
    """Загружает изображение без сжатия и без записи в кэш глав."""

    image_ready = pyqtSignal(QImage)
    error = pyqtSignal(str)

    def __init__(self, source: CoverSource, api, cache, generation: int = 0):
        super().__init__(None)
        self.source = source
        self.generation = generation
        self._stop = threading.Event()
        self.api = ScopedAPI(api, self._stop) if api is not None else None
        self.cache = cache

    def cancel(self) -> None:
        self._stop.set()

    def run(self) -> None:
        try:
            if self._stop.is_set():
                return
            image = _read_cover_image(self.source, self.api, self.cache, QSize(1800, 2400))
            if not self._stop.is_set():
                self.image_ready.emit(image)
        except OperationCancelledError:
            pass
        except Exception:
            if not self._stop.is_set():
                self.error.emit("Не удалось прочитать изображение. Проверьте файл или подключение к сети.")
        finally:
            if self.api is not None:
                try:
                    self.api.close_thread_session()
                except Exception:
                    logger.exception("Не удалось закрыть сессию загрузчика обложки")


class CoverGalleryWorker(QThread):
    """Публикует список сразу, затем параллельно загружает небольшие миниатюры."""

    choices_ready = pyqtSignal(object)
    thumbnail_ready = pyqtSignal(str, QImage)
    thumbnail_error = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, api, cache, slug: str, default_cover: Dict[str, Any], generation: int):
        super().__init__(None)
        self.api = ScopedAPI(api)
        self.cache = cache
        self.slug = slug
        self.default_cover = dict(default_cover)
        self.generation = generation

    def cancel(self) -> None:
        self.api.cancel_pending_requests()

    def run(self) -> None:
        try:
            choices = make_cover_choices(self.default_cover, [])
            try:
                covers = self.api.get_novel_covers(
                    self.slug, cancel_event=self.api.cancellation_event, event_sink=NULL_EVENT_SINK,
                )
                choices = make_cover_choices(self.default_cover, covers)
                if not self.api.cancellation_event.is_set():
                    self.choices_ready.emit(choices)
            except OperationCancelledError:
                return
            except Exception:
                self.error.emit("Не удалось загрузить список обложек. Можно повторить запрос или выбрать файл с устройства.")

            with self.api.worker_pool(max_workers=4, thread_name_prefix="cover_thumbnail") as pool:
                futures = {}
                for choice in choices:
                    url = cover_url(choice.cover, thumbnail=True)
                    if url:
                        future = pool.submit(
                            _read_cover_image, CoverSource(url=url), self.api, self.cache,
                            QSize(THUMBNAIL_SIZE.width() * 2, THUMBNAIL_SIZE.height() * 2),
                        )
                        futures[future] = choice.key
                for future in as_completed(futures):
                    if self.api.cancellation_event.is_set():
                        return
                    key = futures[future]
                    try:
                        self.thumbnail_ready.emit(key, future.result())
                    except OperationCancelledError:
                        return
                    except Exception:
                        self.thumbnail_error.emit(key)
        except OperationCancelledError:
            pass
        except Exception:
            if not self.api.cancellation_event.is_set():
                self.error.emit("Не удалось загрузить галерею обложек. Повторите запрос.")
        finally:
            try:
                self.api.close_thread_session()
            except Exception:
                logger.exception("Не удалось закрыть сессию галереи обложек")


class CoverPreviewDialog(QDialog):
    """Немодальный просмотр оригинала с отложенным закрытием работающего потока."""

    def __init__(self, choice: CoverChoice, api, cache, parent=None):
        super().__init__(parent)
        self._gui_state = get_gui_state()
        self._gui_state_restored = False
        self._gui_state_ready = False
        self._gui_state_closed = False
        self._gui_state_timer = QTimer(self)
        self._gui_state_timer.setSingleShot(True)
        self._gui_state_timer.setInterval(500)
        self._gui_state_timer.timeout.connect(self._save_gui_state)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"Просмотр обложки: {choice.title}")
        self._source = choice.source
        self._api = api
        self._cache = cache
        self._loader: Optional[CoverImageWorker] = None
        self._closing = False
        self._pending_result = QDialog.DialogCode.Rejected.value
        self._pixmap = QPixmap()
        layout = QVBoxLayout(self)
        self.image_label = QLabel("Загрузка изображения...", self)
        self.image_label.setTextFormat(Qt.TextFormat.PlainText)
        self.image_label.setWordWrap(True)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumSize(200, 220)
        self.image_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout.addWidget(self.image_label, 1)
        buttons = QHBoxLayout()
        self.retry_button = QPushButton("Повторить загрузку", self)
        self.retry_button.clicked.connect(self._start_load)
        self.retry_button.hide()
        buttons.addWidget(self.retry_button)
        buttons.addStretch()
        close_button = QPushButton("Закрыть", self)
        close_button.clicked.connect(self.close)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)
        available = self.screen().availableGeometry()
        self.resize(min(720, available.width() - 40), min(820, available.height() - 40))
        self._gui_state.restore_geometry(self, "cover_preview")
        self._gui_state_restored = True
        self._start_load()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._gui_state_ready = self._gui_state_restored and not self._gui_state_closed

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._schedule_gui_state_save()

    def _schedule_gui_state_save(self) -> None:
        if self._gui_state_ready and not self._gui_state_closed:
            self._gui_state_timer.start()

    def _save_gui_state(self) -> None:
        if not self._gui_state_ready or self._gui_state_closed:
            return
        self._gui_state.remember_geometry(self, "cover_preview")
        self._gui_state.save()

    def _save_gui_state_on_close(self) -> None:
        if self._gui_state_closed:
            return
        self._gui_state_timer.stop()
        self._save_gui_state()
        self._gui_state_closed = True

    def _start_load(self) -> None:
        if self._closing or self._loader is not None or self._source is None:
            return
        self.image_label.setText("Загрузка изображения...")
        self.retry_button.hide()
        worker = CoverImageWorker(self._source, self._api, self._cache)
        self._loader = worker
        worker.image_ready.connect(self._on_image)
        worker.error.connect(self._on_error)
        worker.finished.connect(self._on_finished)
        worker.start()

    def _on_image(self, image: QImage) -> None:
        if not self._closing and self.sender() is self._loader:
            self._pixmap = QPixmap.fromImage(image)
            self._display_image()

    def _display_image(self) -> None:
        if not self._pixmap.isNull():
            self.image_label.setPixmap(self._pixmap.scaled(
                self.image_label.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._display_image()
        self._schedule_gui_state_save()

    def _on_error(self, message: str) -> None:
        if not self._closing and self.sender() is self._loader:
            self.image_label.setText(message)
            self.retry_button.setEnabled(False)
            self.retry_button.show()

    def _on_finished(self) -> None:
        worker = self.sender()
        if worker is not self._loader:
            return
        self._loader = None
        worker.deleteLater()
        if self._closing:
            self.finish_shutdown()
        else:
            self.retry_button.setEnabled(True)

    def pending_loader(self):
        return self._loader if is_thread_started(self._loader) else None

    def request_shutdown(self) -> None:
        self._save_gui_state_on_close()
        self._closing = True
        self.hide()
        if self._loader is not None:
            self._loader.cancel()

    def finish_shutdown(self) -> None:
        if self.pending_loader() is None:
            super().done(self._pending_result)

    def done(self, result: int) -> None:
        self._pending_result = result
        self.request_shutdown()
        self.finish_shutdown()

    def closeEvent(self, event) -> None:
        self.request_shutdown()
        if self.pending_loader() is not None:
            event.ignore()
        else:
            event.accept()


class _CoverRadioButton(QRadioButton):
    preview_requested = pyqtSignal()

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("coverRadioButton")
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.preview_requested.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class CoverTreeController(QObject):
    """Хранит выбор независимо от фильтров и заменяемых элементов дерева."""

    def __init__(self, tree):
        super().__init__(tree)
        self.tree = tree
        self.root: Optional[QTreeWidgetItem] = None
        self._identity = None
        self._generation = 0
        self._enabled = bool(settings.get("download_cover"))
        self._expanded = False
        self._loaded = False
        self._requested = False
        self._shutdown = False
        self._default_cover: Dict[str, Any] = {}
        self._choices: List[CoverChoice] = []
        self._local_choice: Optional[CoverChoice] = None
        self._selected_key = "default"
        self._thumbnails: Dict[str, QImage] = {}
        self._thumbnail_errors = set()
        self._error = ""
        self._items: Dict[str, QTreeWidgetItem] = {}
        self._buttons: Dict[str, QRadioButton] = {}
        self._button_group = QButtonGroup(self)
        self._workers = set()
        self._gallery_worker: Optional[CoverGalleryWorker] = None
        self._local_worker: Optional[CoverImageWorker] = None

    def set_novel_info(self, info: Optional[Dict[str, Any]]) -> None:
        identity = str(info.get("id") or info.get("slug_url") or info.get("slug") or "") if info else None
        if identity != self._identity:
            self.request_cancel_workers()
            if self.root is not None:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(self.root))
                self.detach_items()
            self._generation += 1
            self._identity = identity
            self._expanded = False
            self._loaded = False
            self._requested = False
            self._gallery_worker = None
            self._local_worker = None
            cover = info.get("cover") if info else None
            self._default_cover = dict(cover) if isinstance(cover, dict) else {}
            self._choices = make_cover_choices(self._default_cover, []) if info else []
            self._local_choice = None
            self._selected_key = _cover_key(self._default_cover)
            self._thumbnails.clear()
            self._thumbnail_errors.clear()
            self._error = ""
        self.attach_items()

    def detach_items(self) -> None:
        if self.root is not None:
            self._expanded = self.root.isExpanded()
        self.root = None
        self._items.clear()
        self._buttons.clear()
        self._button_group.deleteLater()
        self._button_group = QButtonGroup(self)

    def attach_items(self) -> None:
        if self.root is not None or self._identity is None or not self._enabled:
            return
        root = QTreeWidgetItem()
        root.setData(0, COVER_NODE_ROLE, "root")
        root.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        font = root.font(0)
        font.setBold(True)
        root.setFont(0, font)
        self.root = root
        self.tree.insertTopLevelItem(0, root)
        self._render_choices()
        with QSignalBlocker(self.tree):
            root.setExpanded(self._expanded)
        self.set_enabled(self._enabled)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.tree.setUniformRowHeights(not enabled)
        self.tree.setVerticalScrollMode(
            self.tree.ScrollMode.ScrollPerPixel if enabled else self.tree.ScrollMode.ScrollPerItem
        )
        if enabled and self.root is None:
            self.attach_items()
        self.update_visibility()

    def update_visibility(self) -> None:
        if self._shutdown:
            return
        overlay = self.tree.empty_state_overlay
        visible = self._enabled and (overlay is None or overlay.isHidden())
        if self.root is not None:
            self.root.setHidden(not visible)
            if visible and self.root.isExpanded() and not self._requested:
                self.load_gallery()

    def _all_choices(self) -> List[CoverChoice]:
        return self._choices + ([self._local_choice] if self._local_choice is not None else [])

    def _selected_choice(self) -> Optional[CoverChoice]:
        return next((choice for choice in self._all_choices() if choice.key == self._selected_key), None)

    def get_cover_source(self) -> Optional[CoverSource]:
        choice = self._selected_choice()
        if choice is None or (choice.is_default and not self._loaded):
            return None
        return choice.source

    def _update_title(self) -> None:
        if self.root is not None:
            choice = self._selected_choice()
            self.root.setText(0, f"Обложка: {choice.summary}" if choice else "Обложка")
            self.root.setToolTip(0, self.root.text(0))

    def _render_choices(self) -> None:
        if self.root is None:
            return
        with QSignalBlocker(self.tree):
            self._items.clear()
            self._buttons.clear()
            self._button_group.deleteLater()
            self._button_group = QButtonGroup(self)
            self.root.takeChildren()
            self._update_title()
            for choice in self._all_choices():
                item = QTreeWidgetItem(self.root)
                item.setData(0, Qt.ItemDataRole.AccessibleTextRole, choice.title)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                item.setData(0, COVER_NODE_ROLE, "choice")
                item.setData(0, COVER_KEY_ROLE, choice.key)
                item.setSizeHint(0, QSize(0, THUMBNAIL_SIZE.height() + 8))
                button = _CoverRadioButton(choice.title, self.tree)
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                button.setIconSize(THUMBNAIL_SIZE)
                image = self._thumbnails.get(choice.key)
                icon = QIcon(QPixmap.fromImage(image)) if image is not None else self.tree.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
                button.setIcon(icon)
                tooltip = "Миниатюра не загружена. Повторите запрос." if choice.key in self._thumbnail_errors else "Двойной щелчок открывает увеличенное изображение."
                button.setToolTip(choice.local_path or tooltip)
                self._button_group.addButton(button)
                button.setChecked(choice.key == self._selected_key)
                button.toggled.connect(lambda checked, key=choice.key: self.select_choice(key) if checked else None)
                button.preview_requested.connect(lambda key=choice.key: self.open_preview(key))
                self.tree.setItemWidget(item, 0, button)
                self._items[choice.key] = item
                self._buttons[choice.key] = button
            self._add_action("Добавить свою обложку...", "local", self.choose_local_file, self._local_worker is None)
            if self._gallery_worker is not None or self._local_worker is not None:
                text = "Проверка изображения..." if self._local_worker is not None else "Загрузка обложек и миниатюр..."
                self._add_status(text)
            if self._error:
                self._add_status(self._error)
            if self._error or self._thumbnail_errors:
                self._add_action("Повторить загрузку", "retry", self.load_gallery, self._gallery_worker is None)

    def _add_status(self, text: str) -> None:
        item = QTreeWidgetItem(self.root, [text])
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setData(0, COVER_NODE_ROLE, "status")
        item.setToolTip(0, text)

    def _add_action(self, text: str, kind: str, callback, enabled: bool) -> None:
        item = QTreeWidgetItem(self.root)
        item.setData(0, Qt.ItemDataRole.AccessibleTextRole, text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        item.setData(0, COVER_NODE_ROLE, kind)
        if kind == "local":
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            row = QWidget(self.tree)
            row.setCursor(Qt.CursorShape.ArrowCursor)
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            button = QToolButton(row)
            button.setObjectName("coverFileButton")
            button.setText(text)
            button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            layout.addStretch()
        else:
            button = QPushButton(text, self.tree)
            button.setFlat(True)
            button.setStyleSheet("text-align: left; padding: 4px;")
            item.setSizeHint(0, QSize(0, button.sizeHint().height() + 8))
            row = button
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setEnabled(enabled)
        button.clicked.connect(callback)
        self.tree.setItemWidget(item, 0, row)

    def on_expansion_changed(self, item: QTreeWidgetItem) -> None:
        if item is self.root:
            self._expanded = item.isExpanded()
            if self._expanded and not self._requested:
                self.load_gallery()

    def activate_item(self, item: QTreeWidgetItem) -> None:
        kind = item.data(0, COVER_NODE_ROLE)
        if kind == "choice":
            self.select_choice(item.data(0, COVER_KEY_ROLE))
        elif kind == "root":
            item.setExpanded(not item.isExpanded())
        elif kind == "local":
            self.choose_local_file()
        elif kind == "retry":
            self.load_gallery()

    def select_choice(self, key: str) -> None:
        if self._shutdown or key not in self._items:
            return
        self._selected_key = key
        button = self._buttons.get(key)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        with QSignalBlocker(self.tree):
            self._update_title()
        self.tree.setCurrentItem(self._items[key], 0, QItemSelectionModel.SelectionFlag.NoUpdate)

    def load_gallery(self) -> None:
        if (
            self._shutdown or self._gallery_worker is not None or not self._enabled
            or self.root is None or self.root.isHidden() or not self.tree.novel_info
        ):
            return
        self._requested = True
        info = self.tree.novel_info
        slug = info.get("slug_url") or info.get("slug")
        if self.tree.api is None or not slug:
            self._error = "Список обложек сейчас недоступен. Можно выбрать файл с устройства."
            self._render_choices()
            return
        self._error = ""
        self._thumbnail_errors.clear()
        worker = CoverGalleryWorker(self.tree.api, self.tree.cache, slug, self._default_cover, self._generation)
        self._gallery_worker = worker
        self._workers.add(worker)
        worker.choices_ready.connect(self._on_choices)
        worker.thumbnail_ready.connect(self._on_thumbnail)
        worker.thumbnail_error.connect(self._on_thumbnail_error)
        worker.error.connect(self._on_gallery_error)
        worker.finished.connect(self._on_worker_finished)
        self._render_choices()
        worker.start()

    def _is_current(self, worker) -> bool:
        return not self._shutdown and worker is not None and worker.generation == self._generation

    def _on_choices(self, choices: List[CoverChoice]) -> None:
        if not self._is_current(self.sender()) or self.sender() is not self._gallery_worker:
            return
        selected = self._selected_choice()
        if selected is not None and not selected.local_path and all(choice.key != selected.key for choice in choices):
            choices = choices + [selected]
        self._choices = choices
        self._loaded = True
        self._render_choices()

    def _on_thumbnail(self, key: str, image: QImage) -> None:
        if not self._is_current(self.sender()) or self.sender() is not self._gallery_worker:
            return
        self._thumbnails[key] = image
        button = self._buttons.get(key)
        if button is not None:
            button.setIcon(QIcon(QPixmap.fromImage(image)))

    def _on_thumbnail_error(self, key: str) -> None:
        if self._is_current(self.sender()) and self.sender() is self._gallery_worker:
            self._thumbnail_errors.add(key)

    def _on_gallery_error(self, message: str) -> None:
        if self._is_current(self.sender()) and self.sender() is self._gallery_worker:
            self._error = message
            self._render_choices()

    def choose_local_file(self) -> None:
        if self._shutdown or self._local_worker is not None or not self._enabled:
            return
        path, _ = QFileDialog.getOpenFileName(
            self.tree.window(), "Выберите обложку с устройства", "",
            "Изображения (*.jpg *.jpeg *.png *.gif *.webp *.bmp);;Все файлы (*)",
        )
        if path and not self._shutdown:
            self.load_local_file(path)

    def load_local_file(self, path: str) -> None:
        if self._shutdown or self._identity is None:
            return
        if self._local_worker is not None:
            self._local_worker.cancel()
        worker = CoverImageWorker(CoverSource(local_path=os.path.abspath(path)), self.tree.api, self.tree.cache, self._generation)
        self._local_worker = worker
        self._workers.add(worker)
        worker.image_ready.connect(self._on_local_image)
        worker.error.connect(self._on_local_error)
        worker.finished.connect(self._on_worker_finished)
        self._render_choices()
        worker.start()

    def _on_local_image(self, image: QImage) -> None:
        worker = self.sender()
        if not self._is_current(worker) or worker is not self._local_worker:
            return
        self._local_choice = CoverChoice("local", local_path=worker.source.local_path)
        self._selected_key = "local"
        self._thumbnails["local"] = image.scaled(THUMBNAIL_SIZE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._render_choices()
        self.select_choice("local")

    def _on_local_error(self, message: str) -> None:
        if self._is_current(self.sender()) and self.sender() is self._local_worker:
            show_error_message(self.tree.window(), "Не удалось выбрать обложку", message)

    def _on_worker_finished(self) -> None:
        worker = self.sender()
        self._workers.discard(worker)
        if worker is self._gallery_worker:
            self._gallery_worker = None
        if worker is self._local_worker:
            self._local_worker = None
        worker.deleteLater()
        if self._is_current(worker):
            self._render_choices()

    def open_preview(self, key: str) -> None:
        if self._shutdown:
            return
        choice = next((choice for choice in self._all_choices() if choice.key == key), None)
        if choice is not None and choice.source is not None and (choice.local_path or self.tree.api is not None):
            dialog = CoverPreviewDialog(choice, self.tree.api, self.tree.cache, self.tree.window())
            dialog.show()

    def request_cancel_workers(self) -> None:
        for worker in list(self._workers):
            worker.cancel()

    def pending_workers(self):
        return [worker for worker in self._workers if is_thread_started(worker)]

    def request_shutdown(self) -> None:
        self._shutdown = True
        self.request_cancel_workers()
