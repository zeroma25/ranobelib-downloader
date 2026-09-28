"""
Диалог для отображения процесса загрузки глав и создания книг в формате Stepper View.
"""

from dataclasses import dataclass
from enum import Enum
import os
import time
from typing import Any, Dict, List, Mapping, Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..api import OperationCancelledError, RanobeLibAPI
from ..branches import normalize_chapter_selections
from ..cache import ChapterCache
from ..creators import CREATORS
from ..download_service import DownloadRequest, DownloadService, should_compress_images
from ..img import ImageHandler
from ..novel_service import get_novel_display_name
from ..parser import RanobeLibParser
from ..settings import settings
from .event_sink import QtEventSink
from .resources import (
    SVG_BTN_OPEN_FILE,
    SVG_BTN_OPEN_FOLDER,
    SVG_STEP_CANCELLED,
    SVG_STEP_COMPLETED,
    SVG_STEP_DOWNLOAD,
    SVG_STEP_FAILED,
    SVG_STEP_FORMAT,
    SVG_STEP_IMAGES,
    SVG_STEP_PENDING,
    SVG_STEP_PREPARE,
    SVG_STEP_SKIPPED,
    get_svg_icon,
    get_svg_pixmap,
)
from .theme import get_theme_manager
from .utils import open_path, repolish, reveal_in_file_manager
from .widgets import ElidedLabel, create_icon_button


class StepState(str, Enum):
    """Состояние шага пайплайна."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class FileResult:
    """Результат создания файла книги."""

    format_id: str
    path: str
    size_bytes: Optional[int] = None


@dataclass
class PipelineStep:
    """Модель данных шага пайплайна."""

    key: str
    title: str
    state: StepState = StepState.PENDING
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    file_result: Optional[FileResult] = None


def format_file_size(size_bytes: Optional[int]) -> str:
    """Форматирование размера файла в человекопонятный вид."""
    if size_bytes is None:
        return ""
    if size_bytes < 1024:
        return f"{size_bytes} Б"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} КБ"
    elif size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} МБ"
    else:
        return f"{size_bytes / (1024 * 1024 * 1024):.2f} ГБ"


def format_duration(seconds: float) -> str:
    """Форматирование длительности (MM:SS или HH:MM:SS)."""
    if seconds < 0:
        return "00:00"
    m = int(seconds // 60)
    s = int(seconds % 60)
    if m >= 60:
        h = int(m // 60)
        m = int(m % 60)
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"



class StepWidget(QFrame):
    """Виджет отображения отдельного шага пайплайна."""

    PROGRESS_BAR_HEIGHT = 18
    DYNAMIC_MARGIN_TOP = 2
    DYNAMIC_MARGIN_BOTTOM = 2
    DYNAMIC_VERTICAL_MARGINS = DYNAMIC_MARGIN_TOP + DYNAMIC_MARGIN_BOTTOM
    STEP_CONTENT_SPACING = 3
    PROGRESS_EXPANSION_HEIGHT = (
        PROGRESS_BAR_HEIGHT + DYNAMIC_VERTICAL_MARGINS + STEP_CONTENT_SPACING
    )

    details_requested = pyqtSignal()
    open_file_requested = pyqtSignal(str)
    open_folder_requested = pyqtSignal(str)

    def __init__(self, step: PipelineStep, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("downloadStep")
        self.step = step
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._setup_ui()
        try:
            get_theme_manager().theme_changed.connect(self._on_theme_changed)
        except Exception:
            pass
        self.render(step)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(self.STEP_CONTENT_SPACING)

        self.main_row = QHBoxLayout()
        self.main_row.setContentsMargins(0, 0, 0, 0)
        self.main_row.setSpacing(8)
        self.main_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.marker_label = QLabel()
        self.marker_label.setObjectName("stepMarker")
        self.marker_label.setFixedSize(16, 16)
        self.marker_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.main_row.addWidget(self.marker_label)

        self.title_label = QLabel(self.step.title)
        self.title_label.setObjectName("stepTitle")
        self.title_label.setFixedHeight(18)
        self.main_row.addWidget(self.title_label)

        self.file_row_widget = QWidget()
        self.file_row_widget.setObjectName("fileRowWidget")
        self.file_row_widget.setFixedHeight(18)
        file_layout = QHBoxLayout(self.file_row_widget)
        file_layout.setContentsMargins(0, 0, 0, 0)
        file_layout.setSpacing(6)
        file_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.badge_label = QLabel()
        self.badge_label.setObjectName("formatBadge")
        self.badge_label.setFixedSize(32, 14)
        self.badge_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        file_layout.addWidget(self.badge_label)

        self.file_name_label = ElidedLabel(elide_mode=Qt.TextElideMode.ElideMiddle)
        self.file_name_label.setObjectName("fileNameLabel")
        file_layout.addWidget(self.file_name_label, 1)

        self.file_size_label = QLabel()
        self.file_size_label.setObjectName("fileSizeLabel")
        file_layout.addWidget(self.file_size_label)

        self.open_file_btn = create_icon_button(
            get_svg_icon(SVG_BTN_OPEN_FILE),
            "Открыть файл",
            size=16,
            object_name="openFileBtn",
            flat=True,
            pointing_hand=True,
        )
        self.open_file_btn.clicked.connect(self._on_open_file_clicked)
        file_layout.addWidget(self.open_file_btn)

        self.open_folder_btn = create_icon_button(
            get_svg_icon(SVG_BTN_OPEN_FOLDER),
            "Показать файл в папке",
            size=16,
            object_name="openFolderBtn",
            flat=True,
            pointing_hand=True,
        )
        self.open_folder_btn.clicked.connect(self._on_open_folder_clicked)
        file_layout.addWidget(self.open_folder_btn)

        self.file_row_widget.hide()
        self.main_row.addWidget(self.file_row_widget, 1)

        self.main_row.addStretch()

        self.status_label = QLabel()
        self.status_label.setObjectName("stepStatus")
        self.main_row.addWidget(self.status_label)

        layout.addLayout(self.main_row)

        self.dynamic_container = QWidget()
        self.dynamic_container.setObjectName("dynamicContainer")
        self.dynamic_layout = QVBoxLayout(self.dynamic_container)
        self.dynamic_layout.setContentsMargins(
            28, self.DYNAMIC_MARGIN_TOP, 0, self.DYNAMIC_MARGIN_BOTTOM
        )
        self.dynamic_layout.setSpacing(4)
        layout.addWidget(self.dynamic_container)
        self.dynamic_container.hide()

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("stepProgressBar")
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFixedHeight(self.PROGRESS_BAR_HEIGHT)
        self.progress_bar.hide()
        self.dynamic_layout.addWidget(self.progress_bar)

        self.error_widget = QWidget()
        self.error_widget.setObjectName("errorWidget")
        error_layout = QHBoxLayout(self.error_widget)
        error_layout.setContentsMargins(0, 0, 0, 0)
        error_layout.setSpacing(6)

        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        error_layout.addWidget(self.error_label, 1)

        self.details_btn = QPushButton("Подробнее")
        self.details_btn.setObjectName("errorDetailsBtn")
        self.details_btn.clicked.connect(self.details_requested.emit)
        error_layout.addWidget(self.details_btn)

        self.error_widget.hide()
        self.dynamic_layout.addWidget(self.error_widget)

    def _on_open_file_clicked(self):
        if self.step.file_result and self.step.file_result.path:
            self.open_file_requested.emit(self.step.file_result.path)

    def _on_open_folder_clicked(self):
        if self.step.file_result and self.step.file_result.path:
            self.open_folder_requested.emit(self.step.file_result.path)

    def _update_marker_pixmap(self) -> None:
        """Обновляет иконку-маркер шага в зависимости от состояния и активной темы."""
        if not hasattr(self, "step") or self.step is None:
            return

        state = self.step.state
        if state == StepState.PENDING:
            self.marker_label.setPixmap(get_svg_pixmap(SVG_STEP_PENDING, 16, 16))
        elif state == StepState.RUNNING:
            if self.step.key == "prepare":
                pixmap = get_svg_pixmap(SVG_STEP_PREPARE, 16, 16)
            elif self.step.key == "chapters":
                pixmap = get_svg_pixmap(SVG_STEP_DOWNLOAD, 16, 16)
            elif self.step.key == "images":
                pixmap = get_svg_pixmap(SVG_STEP_IMAGES, 16, 16)
            elif self.step.key.startswith("format:") or self.step.key == "format":
                pixmap = get_svg_pixmap(SVG_STEP_FORMAT, 16, 16)
            else:
                pixmap = get_svg_pixmap(SVG_STEP_PREPARE, 16, 16)
            self.marker_label.setPixmap(pixmap)
        elif state == StepState.COMPLETED:
            self.marker_label.setPixmap(get_svg_pixmap(SVG_STEP_COMPLETED, 16, 16))
        elif state == StepState.FAILED:
            self.marker_label.setPixmap(get_svg_pixmap(SVG_STEP_FAILED, 16, 16))
        elif state == StepState.CANCELLED:
            self.marker_label.setPixmap(get_svg_pixmap(SVG_STEP_CANCELLED, 16, 16))
        elif state == StepState.SKIPPED:
            self.marker_label.setPixmap(get_svg_pixmap(SVG_STEP_SKIPPED, 16, 16))

    def _on_theme_changed(self, *args) -> None:
        """Слушатель смены темы оформления для обновления SVG иконок."""
        self._update_marker_pixmap()
        self.open_file_btn.setIcon(get_svg_icon(SVG_BTN_OPEN_FILE))
        self.open_folder_btn.setIcon(get_svg_icon(SVG_BTN_OPEN_FOLDER))

    def render(self, step: PipelineStep):
        """Отрисовка состояния шага в соответствии с переданной моделью."""
        self.step = step
        self.title_label.setText(step.title)

        state = step.state
        self.setProperty("state", state.value)
        self.marker_label.setProperty("state", state.value)
        self.status_label.setProperty("state", state.value)
        self.title_label.setProperty("state", state.value)

        for w in (self, self.marker_label, self.status_label, self.title_label):
            repolish(w)

        self._update_marker_pixmap()

        if state == StepState.PENDING:
            self.title_label.show()
            self.status_label.setText("В очереди")
            self.status_label.show()
            self.file_row_widget.hide()
            self.dynamic_container.hide()
            self.progress_bar.hide()
            self.error_widget.hide()

        elif state == StepState.RUNNING:
            self.title_label.show()
            self.file_row_widget.hide()
            if step.key in ("chapters", "images"):
                self.status_label.show()
                self.dynamic_container.show()
                self.progress_bar.show()
                self.error_widget.hide()
            else:
                self.status_label.setText("Выполняется...")
                self.status_label.show()
                self.dynamic_container.hide()
                self.progress_bar.hide()
                self.error_widget.hide()

        elif state == StepState.COMPLETED:
            self.progress_bar.hide()

            if step.file_result:
                self.title_label.hide()
                self.status_label.hide()
                self.badge_label.setText(step.file_result.format_id)
                repolish(self.badge_label)
                base_name = os.path.basename(step.file_result.path)
                self.file_name_label.setText(base_name)
                self.file_name_label.setToolTip(step.file_result.path)

                size_str = format_file_size(step.file_result.size_bytes)
                self.file_size_label.setText(f"({size_str})" if size_str else "")

                file_exists = os.path.exists(step.file_result.path)
                self.open_file_btn.setEnabled(file_exists)
                self.open_folder_btn.setEnabled(file_exists or os.path.exists(os.path.dirname(step.file_result.path)))

                self.file_row_widget.show()
                self.dynamic_container.hide()
                self.error_widget.hide()
            else:
                self.title_label.show()
                if step.started_at and step.finished_at:
                    dur = step.finished_at - step.started_at
                    self.status_label.setText(format_duration(dur))
                else:
                    self.status_label.setText("Готово")
                self.status_label.show()
                self.file_row_widget.hide()
                self.error_widget.hide()
                self.dynamic_container.hide()

        elif state == StepState.FAILED:
            self.title_label.show()
            self.status_label.setText("Ошибка")
            self.status_label.show()
            self.file_row_widget.hide()
            self.progress_bar.hide()

            err_text = step.error or "Произошла ошибка при выполнении шага"
            self.error_label.setText(err_text)
            self.error_label.setToolTip(err_text)
            self.error_widget.show()
            self.dynamic_container.show()

        elif state == StepState.CANCELLED:
            self.title_label.show()
            self.status_label.setText("Отменено")
            self.status_label.show()
            self.file_row_widget.hide()
            self.progress_bar.hide()
            self.error_widget.hide()
            self.dynamic_container.hide()

        elif state == StepState.SKIPPED:
            self.title_label.show()
            self.status_label.setText("Пропущено")
            self.status_label.show()
            self.file_row_widget.hide()
            self.progress_bar.hide()
            self.error_widget.hide()
            self.dynamic_container.hide()

    def set_progress(self, current: int, total: int, eta_seconds: Optional[float] = None):
        """Обновление прогресса и ETA для шага загрузки глав."""
        if total > 0:
            if self.progress_bar.maximum() != total or self.progress_bar.minimum() != 0:
                self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(current)
            self.progress_bar.setFormat(f"%v/{total} (%p%)")
            self.dynamic_container.show()
            self.progress_bar.show()

            if eta_seconds is not None and eta_seconds >= 0 and current < total:
                eta_str = format_duration(eta_seconds)
                self.status_label.setText(f"{current}/{total} · осталось {eta_str}")
            elif current >= total:
                self.status_label.setText(f"{total}/{total}")
            else:
                self.status_label.setText(f"{current}/{total}")

    def update_eta(self, remaining: float):
        """Обновление только строки оставшегося времени."""
        if self.step.state == StepState.RUNNING and self.progress_bar.maximum() > 0:
            current = self.progress_bar.value()
            total = self.progress_bar.maximum()
            if current < total:
                if remaining >= 0:
                    self.status_label.setText(f"{current}/{total} · осталось {format_duration(remaining)}")
                else:
                    self.status_label.setText(f"{current}/{total}")


class DownloadWorker(QThread):
    """Рабочий поток для скачивания глав и создания книг."""

    progress_update = pyqtSignal(str)
    chapter_download = pyqtSignal(int, int)
    image_progress = pyqtSignal(int, int)
    time_update = pyqtSignal(float, float)
    format_progress = pyqtSignal(str, int, int)
    warning_event = pyqtSignal(str, bool)
    status_event = pyqtSignal(str, str, object)
    format_failed = pyqtSignal(str, str)
    download_finished = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(
        self,
        novel_info: Dict[str, Any],
        selected_chapters: List[Dict[str, Any]],
        selected_formats: List[str],
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        save_dir: str,
        options: Dict[str, bool],
        cache: ChapterCache,
        all_chapters: Optional[List[Dict[str, Any]]] = None,
    ):
        super().__init__()
        self.cache = cache
        self.novel_info = novel_info
        self.selected_chapters = selected_chapters
        self.selected_formats = selected_formats
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.save_dir = save_dir
        self.overrides = options
        self.all_chapters = all_chapters
        self.is_cancelled = False
        self.has_errors = False
        self.is_cache_only = False
        self.created_files: List[str] = []
        self.format_errors: Dict[str, str] = {}

    def cancel(self):
        """Сигнал потоку на остановку."""
        if not self.is_cancelled:
            self.progress_update.emit("Отмена процесса...")
            self.is_cancelled = True
            self.api.cancel_pending_requests()

    def run(self):
        """Запуск процесса скачивания и создания книг через DownloadService."""
        if self.is_cancelled:
            self.api.close_thread_session()
            self.download_finished.emit(self.created_files)
            return

        should_emit_finish = True
        try:
            chapters_list = normalize_chapter_selections(self.selected_chapters)
            download_options = settings.snapshot(**self.overrides)
            all_chs = (
                self.all_chapters
                if self.all_chapters is not None
                else chapters_list
            )

            if self.selected_formats:
                request = DownloadRequest.for_formats(
                    novel_info=self.novel_info,
                    chapters=chapters_list,
                    format_ids=self.selected_formats,
                    options=download_options,
                    save_dir=self.save_dir,
                    all_chapters=all_chs,
                )
            else:
                request = DownloadRequest.for_cache(
                    novel_info=self.novel_info,
                    chapters=chapters_list,
                    options=download_options,
                    save_dir=self.save_dir,
                    all_chapters=all_chs,
                )

            self.is_cache_only = request.cache_only

            service = DownloadService(
                self.api,
                self.parser,
                self.image_handler,
                self.cache,
                CREATORS,
            )

            sink = QtEventSink(self)
            result = service.execute(
                request,
                event_sink=sink,
            )
            self.created_files = list(result.created_files)
            self.format_errors = dict(result.format_errors)
            if result.cancelled:
                self.is_cancelled = True
            elif result.format_errors:
                self.has_errors = True

        except OperationCancelledError:
            self.is_cancelled = True
        except Exception as e:
            should_emit_finish = False
            self.has_errors = True
            if not self.is_cancelled:
                self.error.emit(str(e))
        finally:
            self.api.close_thread_session()
            if should_emit_finish:
                self.download_finished.emit(self.created_files)


class LogViewer(QPlainTextEdit):
    """Виджет для отображения журнала операций с автоматической прокруткой."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setMinimumHeight(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._auto_scroll = True
        self.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)

    def _on_scroll_changed(self, value: int):
        """Отслеживание ручной прокрутки: если пользователь отмотал вверх, автоскролл приостанавливается."""
        scrollbar = self.verticalScrollBar()
        self._auto_scroll = value >= (scrollbar.maximum() - 4)

    def _scroll_to_bottom(self):
        """Принудительная прокрутка к концу содержимого."""
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def appendPlainText(self, text: str):
        super().appendPlainText(text)
        if self._auto_scroll:
            self._scroll_to_bottom()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_scroll:
            self._scroll_to_bottom()

    def showEvent(self, event):
        super().showEvent(event)
        if self._auto_scroll:
            self._scroll_to_bottom()


class DownloadDialog(QDialog):
    """Диалог для отображения прогресса загрузки в виде Stepper View."""

    def __init__(
        self,
        novel_info: Dict[str, Any],
        selected_chapters: List[Dict[str, Any]],
        selected_formats: List[str],
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        save_dir: str,
        options: Dict[str, bool],
        cache: ChapterCache,
        all_chapters: Optional[List[Dict[str, Any]]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("downloadDialog")
        self.cache = cache
        self.novel_info = novel_info
        self.selected_chapters = selected_chapters
        self.selected_formats = list(selected_formats)
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.save_dir = save_dir
        self.options = options
        self.all_chapters = all_chapters

        self.download_worker: Optional[DownloadWorker] = None
        self.created_files: List[str] = []
        self._close_requested = False
        self._is_terminal = False
        self._start_time = time.monotonic()
        self._last_remaining: Optional[float] = None

        self._steps: Dict[str, PipelineStep] = {}
        self._step_widgets: Dict[str, StepWidget] = {}
        self._base_dialog_height: Optional[int] = None
        self._collapsed_height: Optional[int] = None

        self._setup_ui()
        self._init_geometry()
        self._init_timer()
        self._start_download()

    def _init_timer(self):
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._on_tick)

    def _setup_ui(self):
        """Настройка интерфейса диалога."""
        self.setWindowTitle("Загрузка и создание книг")
        self.setMinimumWidth(600)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        dialog_layout = QVBoxLayout(self)
        dialog_layout.setContentsMargins(16, 12, 16, 12)
        dialog_layout.setSpacing(8)

        header_widget = QWidget()
        header_widget.setObjectName("dialogHeader")
        header_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        header_layout = QHBoxLayout(header_widget)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(2)
        info_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        title_text = get_novel_display_name(self.novel_info)

        self.novel_title_label = ElidedLabel(title_text, elide_mode=Qt.TextElideMode.ElideRight)
        self.novel_title_label.setObjectName("novelTitleLabel")
        font = self.novel_title_label.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        self.novel_title_label.setFont(font)
        info_layout.addWidget(self.novel_title_label)

        norm_chapters = normalize_chapter_selections(self.selected_chapters)
        ch_count = len(norm_chapters)
        fmt_str = ", ".join(self.selected_formats) if self.selected_formats else "Только кэш"
        self.subtitle_label = ElidedLabel(f"{ch_count} глав · {fmt_str}", elide_mode=Qt.TextElideMode.ElideRight)
        self.subtitle_label.setObjectName("dialogSubtitle")
        info_layout.addWidget(self.subtitle_label)

        header_layout.addLayout(info_layout, 1)

        self.elapsed_time_label = QLabel("00:00")
        self.elapsed_time_label.setObjectName("elapsedTimeLabel")
        header_layout.addWidget(self.elapsed_time_label, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)

        dialog_layout.addWidget(header_widget, 0)

        self.steps_container = QWidget()
        self.steps_container.setObjectName("stepsContainer")
        self.steps_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.steps_layout = QVBoxLayout(self.steps_container)
        self.steps_layout.setContentsMargins(0, 0, 0, 0)
        self.steps_layout.setSpacing(6)
        self.steps_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        dialog_layout.addWidget(self.steps_container, 0)

        self._build_initial_steps()

        accordion_layout = QVBoxLayout()
        accordion_layout.setContentsMargins(0, 0, 0, 0)
        accordion_layout.setSpacing(4)

        self.toggle_log_btn = QToolButton()
        self.toggle_log_btn.setObjectName("toggleLogBtn")
        self.toggle_log_btn.setText("▸ Подробнее")
        self.toggle_log_btn.setCheckable(True)
        self.toggle_log_btn.setChecked(False)
        self.toggle_log_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.toggle_log_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle_log_btn.toggled.connect(self._on_log_toggled)
        accordion_layout.addWidget(self.toggle_log_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.log_text = LogViewer()
        self.log_text.setObjectName("dialogLogViewer")
        self.log_text.hide()
        accordion_layout.addWidget(self.log_text, 1)

        dialog_layout.addLayout(accordion_layout, 1)
        dialog_layout.addStretch(0)

        footer_layout = QHBoxLayout()
        footer_layout.setContentsMargins(0, 2, 0, 0)

        footer_layout.addStretch()

        self.close_btn = QPushButton("Отмена")
        self.close_btn.setObjectName("footerActionBtn")
        self.close_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.close_btn.clicked.connect(self._on_action_button_clicked)
        footer_layout.addWidget(self.close_btn)

        dialog_layout.addLayout(footer_layout, 0)

    def _build_initial_steps(self):
        """Создание начального набора шагов."""
        is_cache = not bool(self.selected_formats)

        prep_title = "Подготовка кэша" if is_cache else "Подготовка к загрузке"
        self._add_step("prepare", prep_title)

        ch_title = "Загрузка глав в кэш" if is_cache else "Загрузка глав"
        self._add_step("chapters", ch_title)

        if should_compress_images(
            options=self.options,
            format_ids=self.selected_formats,
            novel_id=self.novel_info.get("id"),
            cache_only=is_cache,
        ):
            self._add_step("images", "Сжатие изображений")

        for fmt in self.selected_formats:
            fmt_key = f"format:{fmt}"
            self._add_step(fmt_key, f"Сборка {fmt}")

    def _add_step(self, key: str, title: str, state: StepState = StepState.PENDING):
        """Добавление шага в модель и UI."""
        if key in self._steps:
            return

        started_at = time.monotonic() if state == StepState.RUNNING else None
        step = PipelineStep(key=key, title=title, state=state, started_at=started_at)
        self._steps[key] = step

        widget = StepWidget(step, self.steps_container)
        widget.details_requested.connect(self.expand_log)
        widget.open_file_requested.connect(self._open_file)
        widget.open_folder_requested.connect(self._open_file_folder)
        self._step_widgets[key] = widget
        self.steps_layout.addWidget(widget)

        self._update_height_constraint()

    def _start_step(self, key: str):
        """Перевод шага в состояние RUNNING."""
        if key not in self._steps:
            return
        step = self._steps[key]
        if step.state in (StepState.COMPLETED, StepState.FAILED, StepState.CANCELLED, StepState.SKIPPED):
            return
        if step.state == StepState.RUNNING:
            return

        step.state = StepState.RUNNING
        step.started_at = time.monotonic()
        if key in self._step_widgets:
            self._step_widgets[key].render(step)
        self._update_height_constraint()

    def _finish_step(
        self,
        key: str,
        state: StepState,
        error: Optional[str] = None,
        file_result: Optional[FileResult] = None,
    ):
        """Перевод шага в терминальное состояние (COMPLETED / FAILED / CANCELLED / SKIPPED)."""
        if key not in self._steps:
            return
        step = self._steps[key]
        if step.state in (StepState.COMPLETED, StepState.FAILED, StepState.CANCELLED, StepState.SKIPPED):
            if file_result is not None:
                step.file_result = file_result
                if key in self._step_widgets:
                    self._step_widgets[key].render(step)
            return

        step.state = state
        step.finished_at = time.monotonic()
        if step.started_at is None:
            step.started_at = step.finished_at
        step.error = error
        step.file_result = file_result

        if key in self._step_widgets:
            self._step_widgets[key].render(step)
        self._update_height_constraint()

    def _get_progress_bar_expansion_height(self) -> int:
        """Вычисление фактической дополнительной высоты для активного шага с прогресс-баром."""
        target_step = self._step_widgets.get("chapters") or self._step_widgets.get("images")
        if target_step is not None:
            h_before = target_step.sizeHint().height()
            target_step.progress_bar.show()
            target_step.dynamic_container.show()
            target_step.layout().activate()
            h_after = target_step.sizeHint().height()
            target_step.progress_bar.hide()
            target_step.dynamic_container.hide()
            target_step.layout().activate()
            self._activate_layouts()
            delta = h_after - h_before
            if delta > 0:
                return delta
        if any(key in self._steps for key in ("chapters", "images")):
            return StepWidget.PROGRESS_EXPANSION_HEIGHT
        return 0

    def _activate_layouts(self):
        """Активация и инвалидация компоновщиков для актуализации sizeHint."""
        if hasattr(self, "steps_container") and self.steps_container.layout():
            self.steps_container.layout().activate()
            self.steps_container.adjustSize()
        if self.layout():
            self.layout().invalidate()
            self.layout().activate()

    def _init_geometry(self):
        """Начальная калибровка геометрии окна с резервом под прогресс-бар."""
        self.ensurePolished()
        self._activate_layouts()
        self.setMaximumHeight(16777215)

        needed_h = self.sizeHint().height()
        expansion = self._get_progress_bar_expansion_height()
        init_h = needed_h + expansion

        self.adjustSize()
        self.resize(max(600, self.width()), init_h)
        self.setMinimumHeight(init_h)
        self._base_dialog_height = init_h
        self._collapsed_height = self.height()

    def _update_height_constraint(self):
        """Синхронизация геометрии окна: мягкое увеличение при нехватке места без обратного схлопывания."""
        if not hasattr(self, "toggle_log_btn") or not hasattr(self, "log_text"):
            return

        self._activate_layouts()
        self.setMaximumHeight(16777215)

        needed_h = self.sizeHint().height()

        if self.toggle_log_btn.isChecked():
            min_h = max(
                self.minimumSizeHint().height(),
                needed_h,
            )
            self.setMinimumHeight(min_h)
            if needed_h > self.height():
                self.resize(self.width(), needed_h)
        else:
            base_min_h = max(self._base_dialog_height or 0, needed_h)
            self.setMinimumHeight(base_min_h)
            if needed_h > self.height():
                self.resize(self.width(), needed_h)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "toggle_log_btn") and not self.toggle_log_btn.isChecked():
            self._collapsed_height = self.height()

    def _on_tick(self):
        """Обновление таймера прошедшего времени."""
        elapsed = time.monotonic() - self._start_time
        self.elapsed_time_label.setText(format_duration(elapsed))

    def _on_log_toggled(self, checked: bool):
        """Сворачивание/разворачивание журнала операций."""
        self.log_text.setVisible(checked)
        self.toggle_log_btn.setText("▾ Скрыть подробности" if checked else "▸ Подробнее")

        self._activate_layouts()
        self.setMaximumHeight(16777215)
        if checked:
            self._collapsed_height = self.height()
            target_h = max(self.height() + 180, self.sizeHint().height())
            min_h = max(self.minimumSizeHint().height(), self.sizeHint().height())
            self.setMinimumHeight(min_h)
            self.resize(self.width(), target_h)
        else:
            target_h = self._collapsed_height or self._base_dialog_height or self.sizeHint().height()
            base_min_h = max(self._base_dialog_height or 0, self.sizeHint().height())
            self.setMinimumHeight(base_min_h)
            self.resize(self.width(), target_h)
            self._collapsed_height = self.height()

    def expand_log(self):
        """Принудительное раскрытие журнала."""
        if not self.toggle_log_btn.isChecked():
            self.toggle_log_btn.setChecked(True)

    def _open_file(self, file_path: str):
        """Открытие созданного файла книги."""
        open_path(file_path)

    def _open_file_folder(self, file_path: str):
        """Открытие папки с выделением конкретного файла в файловом менеджере."""
        reveal_in_file_manager(file_path, fallback_dir=self.save_dir)

    def _open_downloads_folder(self):
        """Открытие общей директории сохранения."""
        open_path(self.save_dir)

    def _on_action_button_clicked(self):
        """Обработка клика по кнопке Отмена / Закрыть."""
        if not self._is_terminal and self.download_worker and self.download_worker.isRunning():
            self._cancel_download()
        else:
            self.close()

    def _start_download(self):
        """Запуск фонового воркера."""
        self.image_handler.reset()
        self.api.reset_cancellation()

        self.download_worker = DownloadWorker(
            self.novel_info,
            self.selected_chapters,
            self.selected_formats,
            self.api,
            self.parser,
            self.image_handler,
            self.save_dir,
            self.options,
            self.cache,
            all_chapters=self.all_chapters,
        )

        self.download_worker.progress_update.connect(self._on_progress_update)
        self.download_worker.chapter_download.connect(self._on_chapter_download)
        self.download_worker.image_progress.connect(self._on_image_progress)
        self.download_worker.time_update.connect(self._on_time_update)
        self.download_worker.format_progress.connect(self._on_format_progress)
        self.download_worker.warning_event.connect(self._on_warning_event)
        self.download_worker.status_event.connect(self._on_status_event)
        self.download_worker.format_failed.connect(self._on_format_failed)
        self.download_worker.download_finished.connect(self._on_download_finished)
        self.download_worker.error.connect(self._on_error)
        self.download_worker.finished.connect(self._on_worker_thread_finished)

        self._start_step("prepare")
        self._start_time = time.monotonic()
        self._timer.start()

        self.download_worker.start()

    def _on_status_event(self, code: str, message: str, context: Any):
        """Обработка структурированного события статуса."""
        ctx = context if isinstance(context, (dict, Mapping)) else {}

        if code in ("chapters.preparing", "cache.preparing"):
            self._finish_step("prepare", StepState.COMPLETED)
            self._start_step("chapters")

        elif code == "images.compressing":
            self._finish_step("chapters", StepState.COMPLETED)
            if "images" in self._steps:
                self._start_step("images")

        elif code == "images.compressed":
            if "images" in self._steps:
                self._finish_step("images", StepState.COMPLETED)

        elif code == "images.skipped":
            if "images" in self._steps:
                self._finish_step("images", StepState.SKIPPED)

        elif code == "format.creating":
            fmt = str(ctx.get("format", ""))
            if "images" in self._steps:
                if self._steps["images"].state == StepState.RUNNING:
                    self._finish_step("images", StepState.COMPLETED)
                elif self._steps["images"].state == StepState.PENDING:
                    self._finish_step("images", StepState.SKIPPED)
            if "chapters" in self._steps and self._steps["chapters"].state == StepState.RUNNING:
                self._finish_step("chapters", StepState.COMPLETED)

            fmt_key = f"format:{fmt}"
            if fmt_key in self._steps:
                self._start_step(fmt_key)

        elif code == "format.created":
            fmt = str(ctx.get("format", ""))
            filename = str(ctx.get("filename", ""))
            fmt_key = f"format:{fmt}"

            size_bytes = None
            if filename and os.path.exists(filename):
                try:
                    size_bytes = os.path.getsize(filename)
                except OSError:
                    size_bytes = None

            file_res = FileResult(format_id=fmt, path=filename, size_bytes=size_bytes)
            if fmt_key in self._steps:
                self._finish_step(fmt_key, StepState.COMPLETED, file_result=file_res)

    def _on_format_failed(self, format_name: str, error: str):
        """Обработка ошибки создания конкретного формата."""
        fmt_key = f"format:{format_name}"
        if fmt_key in self._steps:
            self._finish_step(fmt_key, StepState.FAILED, error=error)

    def _on_chapter_download(self, current: int, total: int):
        """Обновление прогресса скачивания глав."""
        if "prepare" in self._steps and self._steps["prepare"].state in (StepState.PENDING, StepState.RUNNING):
            self._finish_step("prepare", StepState.COMPLETED)

        if "chapters" in self._steps:
            if self._steps["chapters"].state != StepState.RUNNING:
                self._start_step("chapters")
            if "chapters" in self._step_widgets:
                was_hidden = self._step_widgets["chapters"].progress_bar.isHidden()
                self._step_widgets["chapters"].set_progress(current, total, self._last_remaining)
                if was_hidden:
                    self._update_height_constraint()

            if total > 0 and current >= total:
                self._finish_step("chapters", StepState.COMPLETED)

    def _on_image_progress(self, current: int, total: int):
        """Обновление прогресса сжатия изображений."""
        if "prepare" in self._steps and self._steps["prepare"].state in (StepState.PENDING, StepState.RUNNING):
            self._finish_step("prepare", StepState.COMPLETED)
        if "chapters" in self._steps and self._steps["chapters"].state in (StepState.PENDING, StepState.RUNNING):
            self._finish_step("chapters", StepState.COMPLETED)

        if "images" in self._steps:
            if self._steps["images"].state != StepState.RUNNING:
                self._start_step("images")
            if "images" in self._step_widgets:
                was_hidden = self._step_widgets["images"].progress_bar.isHidden()
                self._step_widgets["images"].set_progress(current, total)
                if was_hidden:
                    self._update_height_constraint()

            if total > 0 and current >= total:
                self._finish_step("images", StepState.COMPLETED)

    def _on_time_update(self, elapsed: float, remaining: float):
        """Обновление времени скачивания."""
        self._last_remaining = remaining
        if "chapters" in self._step_widgets:
            self._step_widgets["chapters"].update_eta(remaining)

    def _on_format_progress(self, format_name: str, current: int, total: int):
        """Счётчик прогресса форматов."""
        pass

    def _on_progress_update(self, message: str):
        """Запись обычного сообщения в журнал."""
        self.log_text.appendPlainText(message)

    def _on_warning_event(self, message: str, auto_expand: bool):
        """Запись предупреждения и выборочный автопоказ журнала."""
        self.log_text.appendPlainText(message)
        if auto_expand:
            self.expand_log()

    def _on_download_finished(self, created_files: List[str]):
        """Обработка завершения работы сервиса."""
        self._is_terminal = True
        self.created_files = created_files
        self._timer.stop()

        elapsed = time.monotonic() - self._start_time
        self.elapsed_time_label.setText(format_duration(elapsed))

        is_cancelled = self.download_worker.is_cancelled if self.download_worker else False
        format_errors = self.download_worker.format_errors if self.download_worker else {}

        if is_cancelled:
            for key, step in list(self._steps.items()):
                if step.state == StepState.RUNNING:
                    self._finish_step(key, StepState.CANCELLED)
                elif step.state == StepState.PENDING:
                    self._finish_step(key, StepState.SKIPPED)
        else:
            if "prepare" in self._steps and self._steps["prepare"].state not in (StepState.COMPLETED, StepState.FAILED):
                self._finish_step("prepare", StepState.COMPLETED)
            if "chapters" in self._steps and self._steps["chapters"].state not in (StepState.COMPLETED, StepState.FAILED):
                self._finish_step("chapters", StepState.COMPLETED)
            if "images" in self._steps and self._steps["images"].state not in (StepState.COMPLETED, StepState.FAILED, StepState.SKIPPED):
                self._finish_step("images", StepState.COMPLETED)

            for fmt in self.selected_formats:
                fmt_key = f"format:{fmt}"
                if fmt_key in self._steps:
                    step = self._steps[fmt_key]
                    if fmt in format_errors and step.state != StepState.FAILED:
                        self._finish_step(fmt_key, StepState.FAILED, error=format_errors[fmt])
                    elif step.state != StepState.COMPLETED and step.state != StepState.FAILED:
                        matched_path = None
                        for path in created_files:
                            ext = os.path.splitext(path)[1].lstrip(".").upper()
                            if ext == fmt.upper():
                                matched_path = path
                                break

                        if matched_path:
                            size_bytes = None
                            if os.path.exists(matched_path):
                                try:
                                    size_bytes = os.path.getsize(matched_path)
                                except OSError:
                                    size_bytes = None

                            self._finish_step(
                                fmt_key,
                                StepState.COMPLETED,
                                file_result=FileResult(format_id=fmt, path=matched_path, size_bytes=size_bytes),
                            )
                        else:
                            err_msg = format_errors.get(fmt, "Файл не был создан")
                            self._finish_step(fmt_key, StepState.FAILED, error=err_msg)

        self.close_btn.setText("Закрыть")
        self.close_btn.setEnabled(True)
        self.close_btn.setDefault(True)

        if self._close_requested and (not self.download_worker or not self.download_worker.isRunning()):
            self.accept()

    def _on_error(self, error_message: str):
        """Обработка фатальной ошибки."""
        self._is_terminal = True
        self._timer.stop()
        for key, step in list(self._steps.items()):
            if step.state == StepState.RUNNING:
                self._finish_step(key, StepState.FAILED, error=error_message)
            elif step.state == StepState.PENDING:
                self._finish_step(key, StepState.SKIPPED)

        self.expand_log()
        self.log_text.appendPlainText(f"\n❌ Фатальная ошибка: {error_message}")
        self.close_btn.setText("Закрыть")
        self.close_btn.setEnabled(True)

    def _on_worker_thread_finished(self):
        """Безопасное закрытие окна после фактической остановки QThread."""
        if self._close_requested:
            self.accept()

    def _cancel_download(self):
        """Запрос на отмену загрузки."""
        if self.download_worker and self.download_worker.isRunning():
            self.close_btn.setText("Отмена...")
            self.close_btn.setEnabled(False)
            self.download_worker.cancel()

    def closeEvent(self, event):
        """Безопасная обработка закрытия диалога."""
        if not self._is_terminal and self.download_worker and self.download_worker.isRunning():
            self.log_text.appendPlainText("\n⏳ Ожидание завершения фонового потока...")
            self._close_requested = True
            self.close_btn.setEnabled(False)
            self.close_btn.setText("Отмена...")
            self.download_worker.cancel()
            event.ignore()
        elif self._is_terminal and self.download_worker and self.download_worker.isRunning():
            self._close_requested = True
            event.ignore()
        else:
            super().closeEvent(event)