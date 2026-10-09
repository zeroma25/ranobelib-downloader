"""
Модели данных и виджет отображения шагов пайплайна загрузки.
"""

from dataclasses import dataclass
from enum import Enum
import os
from typing import Optional, Tuple

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .formatters import (
    format_duration,
    format_file_size,
    format_files_count,
    format_multi_files_tooltip,
)
from ..resources import (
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
from ..theme import get_theme_manager
from ..utils import repolish
from ..widgets import ElidedLabel, create_icon_button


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
    path: str = ""
    size_bytes: Optional[int] = None
    paths: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        seen = set()
        cleaned_paths = []
        source_paths = list(self.paths) if self.paths else ([self.path] if self.path else [])
        for p in source_paths:
            if p and p not in seen:
                seen.add(p)
                cleaned_paths.append(p)
        paths_tuple = tuple(cleaned_paths)
        first_path = paths_tuple[0] if paths_tuple else ""
        object.__setattr__(self, "paths", paths_tuple)
        object.__setattr__(self, "path", first_path)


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

    def __init__(self, step: PipelineStep, parent: Optional[QWidget] = None) -> None:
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

    def _setup_ui(self) -> None:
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

    def _render_file_row(self, file_res: FileResult) -> None:
        count = len(file_res.paths)
        self.badge_label.setText(file_res.format_id)
        repolish(self.badge_label)

        size_str = format_file_size(file_res.size_bytes)
        self.file_size_label.setText(f"({size_str})" if size_str else "")

        if count <= 1:
            base_name = os.path.basename(file_res.path)
            self.file_name_label.setText(base_name)
            self.file_name_label.setToolTip(file_res.path)

            self.open_file_btn.setIcon(get_svg_icon(SVG_BTN_OPEN_FILE))
            self.open_file_btn.setToolTip("Открыть файл")
            self.open_file_btn.show()

            file_exists = os.path.exists(file_res.path) if file_res.path else False
            self.open_file_btn.setEnabled(file_exists)

            self.open_folder_btn.setIcon(get_svg_icon(SVG_BTN_OPEN_FOLDER))
            self.open_folder_btn.setToolTip("Показать файл в папке")
            dir_path = os.path.dirname(file_res.path) if file_res.path else ""
            self.open_folder_btn.setEnabled(
                file_exists or (bool(dir_path) and os.path.exists(dir_path))
            )
            self.open_folder_btn.show()
        else:
            self.file_name_label.setText(format_files_count(count))
            self.file_name_label.setToolTip(format_multi_files_tooltip(file_res.paths))

            first_path = file_res.paths[0] if file_res.paths else ""
            first_dir = os.path.dirname(os.path.abspath(first_path)) if first_path else ""

            self.open_file_btn.setIcon(get_svg_icon(SVG_BTN_OPEN_FOLDER))
            self.open_file_btn.setToolTip("Открыть папку")
            self.open_file_btn.show()

            dir_exists = bool(first_dir and os.path.isdir(first_dir))
            self.open_file_btn.setEnabled(dir_exists)
            self.open_folder_btn.hide()

    def _on_open_file_clicked(self) -> None:
        if self.step.file_result:
            if len(self.step.file_result.paths) > 1:
                if self.step.file_result.paths:
                    self.open_folder_requested.emit(self.step.file_result.paths[0])
            elif self.step.file_result.path:
                self.open_file_requested.emit(self.step.file_result.path)

    def _on_open_folder_clicked(self) -> None:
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
        if (
            hasattr(self, "step")
            and self.step is not None
            and self.step.file_result is not None
            and len(self.step.file_result.paths) > 1
        ):
            self.open_file_btn.setIcon(get_svg_icon(SVG_BTN_OPEN_FOLDER))
        else:
            self.open_file_btn.setIcon(get_svg_icon(SVG_BTN_OPEN_FILE))
        self.open_folder_btn.setIcon(get_svg_icon(SVG_BTN_OPEN_FOLDER))

    def render(self, step: PipelineStep) -> None:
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

        has_files = bool(step.file_result and (step.file_result.paths or step.file_result.path))

        if has_files and step.file_result:
            self.title_label.hide()
            self._render_file_row(step.file_result)
            self.file_row_widget.show()
        else:
            self.title_label.show()
            self.file_row_widget.hide()

        if state == StepState.PENDING:
            self.status_label.setText("В очереди")
            self.status_label.show()
            self.dynamic_container.hide()
            self.progress_bar.hide()
            self.error_widget.hide()

        elif state == StepState.RUNNING:
            if not has_files and step.key in ("chapters", "images"):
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
            self.error_widget.hide()
            self.dynamic_container.hide()
            if has_files:
                self.status_label.hide()
            else:
                if step.started_at and step.finished_at:
                    dur = step.finished_at - step.started_at
                    self.status_label.setText(format_duration(dur))
                else:
                    self.status_label.setText("Готово")
                self.status_label.show()

        elif state == StepState.FAILED:
            self.status_label.setText("Ошибка")
            self.status_label.show()
            self.progress_bar.hide()

            err_text = step.error or "Произошла ошибка при выполнении шага"
            self.error_label.setText(err_text)
            self.error_label.setToolTip(err_text)
            self.error_widget.show()
            self.dynamic_container.show()

        elif state == StepState.CANCELLED:
            self.status_label.setText("Отменено")
            self.status_label.show()
            self.progress_bar.hide()
            self.error_widget.hide()
            self.dynamic_container.hide()

        elif state == StepState.SKIPPED:
            self.status_label.setText("Пропущено")
            self.status_label.show()
            self.progress_bar.hide()
            self.error_widget.hide()
            self.dynamic_container.hide()

    def set_progress(
        self, current: int, total: int, eta_seconds: Optional[float] = None
    ) -> None:
        """Обновление прогресса и ETA для шага загрузки глав."""
        if self.step.state in (
            StepState.COMPLETED,
            StepState.FAILED,
            StepState.CANCELLED,
            StepState.SKIPPED,
        ):
            return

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

    def update_eta(self, remaining: float) -> None:
        """Обновление только строки оставшегося времени."""
        if self.step.state == StepState.RUNNING and self.progress_bar.maximum() > 0:
            current = self.progress_bar.value()
            total = self.progress_bar.maximum()
            if current < total:
                if remaining >= 0:
                    self.status_label.setText(
                        f"{current}/{total} · осталось {format_duration(remaining)}"
                    )
                else:
                    self.status_label.setText(f"{current}/{total}")
