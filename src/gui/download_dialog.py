"""
Диалог для отображения процесса загрузки глав и создания книг в формате Stepper View.
"""

import base64
from dataclasses import dataclass
from enum import Enum
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Mapping, Optional

from PyQt6.QtCore import QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QFont, QFontMetrics, QIcon, QMouseEvent, QPainter, QPixmap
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
from ..novel_service import format_novel_title
from ..parser import RanobeLibParser
from ..settings import settings
from .event_sink import QtEventSink


ICON_STEP_PENDING = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAABw0lEQVR4nN1VS0oDQRAN"
    "im7UpYJXUO+gLgTBdMW2680q64ji/wLZheAx/J7HD/69hLrQjcobe8Yh9vSELC1oCFNV71W/rqrUav/aAIwaIBHVMwPcieob"
    "D38b4JQ+xgwEbpxbE+BZgK/YMapPAti+gdvt9pABDgsgFwLsCDCz1GyO8RjnZgXYNcBlHqfaZW515b/g7w3V9ViSL2aDsRlJ"
    "P7Kk4HVgvtefVdv7veHcQkZST5LVIDgfK9OclYdipISAVlfd9P7HVqs18rd6dovXvEwWiRAAGBbVKx+jIYJz3xXbwSvW4gQp"
    "hupeigGchJz3HmBmYAKXdhcJ7kI3eEkBRCaqCKy1U0G/yIQneBmMQL3GqlchkjhBHxJZa6diJCtJMheT6NQT7NYitgxMFib4"
    "1lo7nd8AOPDfj0rblMlVI28LN2H/520KXJe2abo5fxYXSTZiBBlJMc4AWx78IThoNG7FfA85txAMCuUlyaIBPgT4FEDiward"
    "fB+pbvLqZbH0sXIPzpxOZTXUv0DyRa05oRwiAOM8vlv2C5qz8k5f6zozbkUurqo/HGpeKUuZ8bHYEdwtbEkDvKZH9UZUj+kr"
    "fdB/Y9/chlnIYSd4dgAAAABJRU5ErkJggg=="
)

ICON_STEP_RUNNING_PREPARE = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAAA6ElEQVR4nO2USwrCQAyG"
    "Zy/ozgOICyeL3qN4IHe2mVXBQ1ksLhWXJij1tdQzKFMf2LFFZloQ0R+yGEjyJfxDhPjLRj2kPiAfQPHZJaSivcSlXwrQCa7N"
    "4Q5B2pUCqjaHW3weIBwFvweQik+AfHy8kaavv4YTZ4BungdwUmDqxBlgq+/xQJTVI21AcVrZA2HkS6RQv7sBN3W4r2jIuEGRe"
    "CcHwMAK4mIy2EBszrVUtO1E61ZWhxQakLAYgEvfApI+G5qHUOyNFg1Rt2QGodgLVm2JNAbkYe0QPXnW/LrJrHaAlp4ckOZ6"
    "kwsAbesUTJ+8NAAAAABJRU5ErkJggg=="
)

ICON_STEP_RUNNING_CHAPTERS = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAAAwklEQVR4nO2UXQrCMAyA"
    "ewmHB/Aledg5dqvSDC+24Q/qk3uQZgNhF1FChY3pFNoV/AuEhrZ8H6QlSv1UgLErMFxGFHCJxEU0wecHEm+R7Dqm4CL5F3yR"
    "AIkLJHtIdZMMBbInZ2jsxlsAxDsHtZUDOsENXkktd7wFfVC39msnViGxWPIMDR87uEsgPqE+z4PgYxIv+KsxkOomAcN7yWdt"
    "kYn7cKRP9QVxjBNdAMa2w4f0TWHdm/M6m0ICwsjrLLQT7xNXlCYMxcN9ttEAAAAASUVORK5CYII="
)

ICON_STEP_RUNNING_IMAGES = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAABVklEQVR4nO2UzUrDQBDH"
    "F0+KR6+C3pKZgmdfQOhj+Az14xpnWosg4hsofhzFx/DkwYu2MzkI8eylFeKhUNkNwbSkNTEpXvzDwGZ38/8NsztrTEUBy60N"
    "swg1WABZYiT5xECxVnMkvXLGrGMXdkxyUxsAWC5c9imAJQbSy9kZtcMmsLx9/5AfJiOPe14CkdiOM/ADID2czIgk+skcpwAu"
    "MZbrbGmsMbAOXWQhswzKCqnfQtJBEv1W7QArZNkDkn2TVR4ASLtA+oGsx6aqcgGsw+QK6mAhAJu5g5B2qvjMX8iR331ZQ9b7"
    "rdOn1coAv6Pb2e/1s2gFWR7s3rzGKgXwSXeQZAQkJ24iGC8By91kb8jurwBe0NsE1vd0HkiOkOV8uvHsLQMOG6UAG8HrMrI8"
    "FulsB2F5Ts+jlkOep78DQMHHDouUjCTKf65rgID1aIfNqpX4l6lNXwnNvJ1iy4SyAAAAAElFTkSuQmCC"
)

ICON_STEP_RUNNING_FORMAT = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAAA+0lEQVR4nGNgGHZAq/4K"
    "m1bTzU6txlvPtJpu/ScaN958oN1425GgBZqNNztIMrgJBd8n7ANSXd6EiglbQIHhWpRaoNl0cw0kGG+tpY0FjTecwRY033Sh"
    "vgWNt24w/P/PqFd/RwxEg/hUtUCj8VYBw6r/zJqNtw7b1+9n0Wq6VUg9CxpvftOqvyKk3XQzCGLZzUD9+vsCmk03v1LJBzfn"
    "YFXbeHMuVSzQabluot10U1Or8eY/eJDV39HRbLplOLTygdaoBSBAieGaTbeOMBACiIx125KgYnKAVtOtpyALtJtvW9HEAs2mm"
    "+0UBNMhwj6ov8IGteQpTSwYcgAADhe8pSsCOwQAAAAASUVORK5CYII="
)

ICON_STEP_COMPLETED = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAAAiklEQVR4nGNgGAWjYNCA"
    "jJ0ZYqm7Mo+l7s48SBvDd2ddTtud9T91V9ZJqhqeuC1XNG135iWQ4Wm7M69n7c+SGDWcYXAbnrY763ja7qwzoJSBLoeSWnZn"
    "XcamhiBI3Z15GpsBGdQwHFsQpG1Pk6R6mKO7NpUaLsfvkyzqpxaETzJPgzDVXD4Khh8AADZJo7Wg+qNQAAAAAElFTkSuQmCC"
)

ICON_STEP_FAILED = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAAAvUlEQVR4nO2UwQ7CIAyG"
    "eQmNPlULDQ+sF+OcFz34DO5Ak/oAGhYTL3O0uJgd1gsk/O0H9AfnlphdcMB9Ctg+vF9rc7I2EZyZcFcUJ4KGCZ9McNVAsiZr"
    "c04KcCwCJMYVB7y8IbfO+61We49xUwRoIVJbXAORX4uPQWSq4kNN5H78zC1OM5wEp9l5CdCNuGs+VyQDDbW8E3Nx92XNDNFY"
    "UWohFp9LDSQFPFV/dgRNEcAEh6rvOmCbc7U5S/wvXhM1J1bI77b3AAAAAElFTkSuQmCC"
)

ICON_STEP_CANCELLED = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAABo0lEQVR4nN1VO07DQBCN"
    "gFR8DgLcIQ1BNOzM7sYV1KlQgoE+nbkHhBuRj7gAQiQ7gdCQIkZjr/kksb1xRAEjrWRrZmfe/N6WSv9awnq9TFLUSEGbNPRI"
    "4RspGMff0GYd2xRybjSC0fBAGsOswzZs64661VojDdefThTek4TzoT7eezytbvLhb9LCJ4WdOAhOSUPAd3MDJM6Ngnej8Cz0"
    "vPVUMJ63brRsGAWTGBAEDmXBKTsfKXHgmvVIyioHie5KIRajqdfLSc0ZuavzRIzCZtKThY2PpsXWPKssaRJWKhukoRv5kKI2"
    "Z0Aa7yz6ZqmgkMKLGCTczimNwj4rB57YLRpgKOW+BdlfEJ0XCMMnz9uK/nPmn2YO33kWYttmMJ4PoPGVlWxUNMDg5GjH9vEl"
    "tUS8RL9VonaMRvhFA5CGK5vRTdaYdlYY017qmP5YNC0by6MXfuaizVDFhNff1flI42EuVXwhgcCS3YSXjlPPLovwncnuG10H"
    "MQVj1BPeUJ4Q3hE+0bQouEyoYSm6ToRTdX5w8sri/mTC2D6ZXeablZ7MPyMfl+nKrIOMZW0AAAAASUVORK5CYII="
)

ICON_STEP_SKIPPED = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAABvklEQVR4nN2VTU4CQRCFR"
    "40u/Fli4hHUS7gxYTHd0k492LAmQWLwAsqOGK+heCAlin+HMLhgJeYxPYDSTQ8u6aQT0lVdX/G6qiaKlnoB2FBAWYvcK6Cn"
    "Rb64+VsBHdro86/gKklONfChgeG8rUTeNWByB261WqsKuBkHAB400ChVKvtxHG8eV6tbKkkONdC0thQmcs274cx/B7+Momgl"
    "kExdA4MMkkeWiQQij0WgEErqJEmOMkhcLpecTnysTHNmzuAZxBizG4LEImc2sbdarbY+mz2rxWpOWZj5IhAAa2N/QGYcWIrW"
    "2MjOGHQRiBK5sEneuYwvNLJaps/NAhBbXQT0XBL1R48Ux5t/bUWgMFWSz8aYPRdAa71jAX0vAMC263IxB4R37T/99EqkgQOf"
    "BCYgV0iijgU0fYAQRImc2/PbaF6ZhlreOCC8o4Gut0xHkzMdXITU5wFcEC3SssFfnY3GxalonQZsf6eTD5Lubw3ouZc4sDII"
    "258d6vO1slxNAdqhpNJLE8iQGbJDWSEsw2xc2wftTmXezjWus8WpyMEV+uBQ86AsvsXHYkVwtrC52IyjLfLEUqTN+6BLs34A"
    "oM9yTlegLQwAAAAASUVORK5CYII="
)

ICON_BTN_OPEN_FOLDER = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAAAbElEQVR4nGNgGAWDBvw+"
    "IuH1+7DE4z9HJP9jw78PSzZQZgEew/9QwxJChv8hEoMc+vuwhCfNLPgDsuSIxCOcFpAdBITMGbUABkYtIAhGLSAIcJpDTGH3"
    "h5KiAlRAgSSoYfjvQxIehP06CugFAMmphnr6N0XMAAAAAElFTkSuQmCC"
)

ICON_BTN_OPEN_FILE = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAAAfElEQVR4nO3VwQ2AIAwF"
    "UNbpn4SxBC6uiNxwEIkxnjTSlmiI+hNulBfSQI15XRCSJR9n+Gm5WuTioALIxVw7HC3IXszZgw0ZbwUgRTQAJIgWABdpAVCp"
    "YwNn+TCAymPrH+CmXwB/Dx4HSDBwcPzsMm9kKhBaa0Ky0pv3nwJgFqaZeIZ6wgAAAABJRU5ErkJggg=="
)

_STEP_PIXMAP_CACHE: Dict[str, QPixmap] = {}


def _get_step_pixmap(key: str, b64_data: str, target_size: int = 16) -> QPixmap:
    """Получение кэшированного QPixmap из base64 с поддержкой HiDPI без потери резкости."""
    if key not in _STEP_PIXMAP_CACHE:
        pixmap = QPixmap()
        pixmap.loadFromData(base64.b64decode(b64_data))
        if not pixmap.isNull() and target_size > 0 and pixmap.width() > 0:
            pixmap.setDevicePixelRatio(pixmap.width() / target_size)
        _STEP_PIXMAP_CACHE[key] = pixmap
    return _STEP_PIXMAP_CACHE[key]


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


class ElidedLabel(QLabel):
    """QLabel, сокращающий длинный текст (ElideMiddle или ElideRight)."""

    def __init__(
        self,
        text: str = "",
        parent: Optional[QWidget] = None,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
    ):
        super().__init__(parent)
        self._full_text = text
        self._elide_mode = elide_mode
        if text:
            self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(50)

    def setText(self, text: str):
        self._full_text = text
        self.setToolTip(text)
        self.update()

    def text(self) -> str:
        return self._full_text

    def sizeHint(self) -> QSize:
        metrics = QFontMetrics(self.font())
        return QSize(self.minimumWidth(), metrics.height())

    def minimumSizeHint(self) -> QSize:
        metrics = QFontMetrics(self.font())
        return QSize(self.minimumWidth(), metrics.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        metrics = QFontMetrics(self.font())
        elided = metrics.elidedText(self._full_text, self._elide_mode, self.width())
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)


class StepWidget(QFrame):
    """Виджет отображения отдельного шага пайплайна."""

    details_requested = pyqtSignal()
    open_file_requested = pyqtSignal(str)
    open_folder_requested = pyqtSignal(str)

    def __init__(self, step: PipelineStep, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("downloadStep")
        self.step = step
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._setup_ui()
        self.render(step)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(3)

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

        self.open_file_btn = QPushButton()
        self.open_file_btn.setObjectName("openFileBtn")
        self.open_file_btn.setIcon(QIcon(_get_step_pixmap("btn_open_file", ICON_BTN_OPEN_FILE, target_size=16)))
        self.open_file_btn.setIconSize(QSize(16, 16))
        self.open_file_btn.setFixedSize(16, 16)
        self.open_file_btn.setFlat(True)
        self.open_file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_file_btn.setToolTip("Открыть файл")
        self.open_file_btn.clicked.connect(self._on_open_file_clicked)
        file_layout.addWidget(self.open_file_btn)

        self.open_folder_btn = QPushButton()
        self.open_folder_btn.setObjectName("openFolderBtn")
        self.open_folder_btn.setIcon(QIcon(_get_step_pixmap("btn_open_folder", ICON_BTN_OPEN_FOLDER, target_size=16)))
        self.open_folder_btn.setIconSize(QSize(16, 16))
        self.open_folder_btn.setFixedSize(16, 16)
        self.open_folder_btn.setFlat(True)
        self.open_folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_btn.setToolTip("Показать файл в папке")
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
        self.dynamic_layout.setContentsMargins(28, 2, 0, 2)
        self.dynamic_layout.setSpacing(4)
        layout.addWidget(self.dynamic_container)
        self.dynamic_container.hide()

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("stepProgressBar")
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFixedHeight(18)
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
            w.style().unpolish(w)
            w.style().polish(w)

        if state == StepState.PENDING:
            self.marker_label.setPixmap(_get_step_pixmap("pending", ICON_STEP_PENDING))
            self.title_label.show()
            self.status_label.setText("В очереди")
            self.status_label.show()
            self.file_row_widget.hide()
            self.dynamic_container.hide()
            self.progress_bar.hide()
            self.error_widget.hide()

        elif state == StepState.RUNNING:
            if step.key == "prepare":
                pixmap = _get_step_pixmap("running_prepare", ICON_STEP_RUNNING_PREPARE)
            elif step.key == "chapters":
                pixmap = _get_step_pixmap("running_chapters", ICON_STEP_RUNNING_CHAPTERS)
            elif step.key == "images":
                pixmap = _get_step_pixmap("running_images", ICON_STEP_RUNNING_IMAGES)
            elif step.key.startswith("format:") or step.key == "format":
                pixmap = _get_step_pixmap("running_format", ICON_STEP_RUNNING_FORMAT)
            else:
                pixmap = _get_step_pixmap("running_prepare", ICON_STEP_RUNNING_PREPARE)

            self.marker_label.setPixmap(pixmap)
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
            self.marker_label.setPixmap(_get_step_pixmap("completed", ICON_STEP_COMPLETED))
            self.progress_bar.hide()

            if step.file_result:
                self.title_label.hide()
                self.status_label.hide()
                self.badge_label.setText(step.file_result.format_id)
                self.badge_label.style().unpolish(self.badge_label)
                self.badge_label.style().polish(self.badge_label)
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
            self.marker_label.setPixmap(_get_step_pixmap("failed", ICON_STEP_FAILED))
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
            self.marker_label.setPixmap(_get_step_pixmap("cancelled", ICON_STEP_CANCELLED))
            self.title_label.show()
            self.status_label.setText("Отменено")
            self.status_label.show()
            self.file_row_widget.hide()
            self.progress_bar.hide()
            self.error_widget.hide()
            self.dynamic_container.hide()

        elif state == StepState.SKIPPED:
            self.marker_label.setPixmap(_get_step_pixmap("skipped", ICON_STEP_SKIPPED))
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
    """Виджет для отображения лога с поддержкой кликабельных ссылок на файлы."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.viewport().setMouseTracking(True)
        self.setMinimumHeight(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            anchor = self.anchorAt(event.pos())
            if anchor:
                url = QUrl(anchor)
                if url.isLocalFile():
                    local_path = url.toLocalFile()
                    if os.path.exists(local_path):
                        QDesktopServices.openUrl(url)
                    elif os.path.exists(os.path.dirname(local_path)):
                        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(local_path)))
                else:
                    QDesktopServices.openUrl(url)
                return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        anchor = self.anchorAt(event.pos())
        if anchor:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        super().mouseMoveEvent(event)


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

        self._setup_ui()
        self._update_height_constraint()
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

        title_text = format_novel_title(self.novel_info)
        if not title_text or title_text == "Без названия":
            title_text = f"Новелла {self.novel_info.get('id', '')}"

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

    def _update_height_constraint(self):
        """Управление ограничением высоты окна в зависимости от состояния журнала."""
        if not hasattr(self, "toggle_log_btn") or not hasattr(self, "log_text"):
            return

        if hasattr(self, "steps_container") and self.steps_container.layout():
            self.steps_container.layout().activate()
        if self.layout():
            self.layout().invalidate()
            self.layout().activate()

        if self.toggle_log_btn.isChecked():
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self.adjustSize()
            min_h = self.sizeHint().height()
            self.setMinimumHeight(min_h)
        else:
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self.adjustSize()
            fixed_h = self.sizeHint().height()
            self.setFixedHeight(fixed_h)

    def _on_tick(self):
        """Обновление таймера прошедшего времени."""
        elapsed = time.monotonic() - self._start_time
        self.elapsed_time_label.setText(format_duration(elapsed))

    def _on_log_toggled(self, checked: bool):
        """Сворачивание/разворачивание журнала операций."""
        self.log_text.setVisible(checked)
        self.toggle_log_btn.setText("▾ Скрыть подробности" if checked else "▸ Подробнее")
        self._update_height_constraint()

    def expand_log(self):
        """Принудительное раскрытие журнала."""
        if not self.toggle_log_btn.isChecked():
            self.toggle_log_btn.setChecked(True)

    def _open_file(self, file_path: str):
        """Открытие созданного файла книги."""
        if os.path.exists(file_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(file_path))

    def _open_file_folder(self, file_path: str):
        """Открытие папки с выделением конкретного файла в файловом менеджере."""
        if not file_path:
            self._open_downloads_folder()
            return

        abs_path = os.path.abspath(file_path)
        if os.path.exists(abs_path):
            if sys.platform == "win32":
                try:
                    norm_path = os.path.normpath(abs_path)
                    subprocess.Popen(f'explorer /select,"{norm_path}"')
                    return
                except Exception:
                    pass
            elif sys.platform == "darwin":
                try:
                    subprocess.Popen(["open", "-R", abs_path])
                    return
                except Exception:
                    pass
            else:
                try:
                    uri = QUrl.fromLocalFile(abs_path).toString()
                    res = subprocess.run(
                        [
                            "dbus-send",
                            "--session",
                            "--dest=org.freedesktop.FileManager1",
                            "--type=method_call",
                            "/org/freedesktop/FileManager1",
                            "org.freedesktop.FileManager1.ShowItems",
                            f"array:string:{uri}",
                            'string:""',
                        ],
                        capture_output=True,
                        timeout=1,
                    )
                    if res.returncode == 0:
                        return
                except Exception:
                    pass

        folder = os.path.dirname(abs_path)
        if os.path.exists(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        elif os.path.exists(self.save_dir):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.save_dir))

    def _open_downloads_folder(self):
        """Открытие общей директории сохранения."""
        if os.path.exists(self.save_dir):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.save_dir))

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

        elif code == "format.creating":
            fmt = str(ctx.get("format", ""))
            if "images" in self._steps and self._steps["images"].state == StepState.RUNNING:
                self._finish_step("images", StepState.COMPLETED)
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
            if "images" in self._steps and self._steps["images"].state not in (StepState.COMPLETED, StepState.FAILED):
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