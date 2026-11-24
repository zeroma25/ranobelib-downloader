"""
Диалог для отображения процесса загрузки глав и создания книг в формате Stepper View.
"""

import math
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...api import RanobeLibAPI
from ...branches import format_chapter_count, normalize_chapter_selections
from ...cache import ChapterCache
from ...download_service import should_compress_images
from ...events import ChapterSkippedEvent, EventLevel, FormatFailedEvent, MessageEvent, NetworkWaitEvent, StageEvent, StatusEvent
from ...img import CoverSource, ImageHandler
from ...novel_service import get_novel_display_name
from ...parser import RanobeLibParser
from ..thread_state import is_thread_started
from ..utils import open_path, reveal_in_file_manager
from ..widgets import ElidedLabel, HourglassWidget
from .formatters import format_duration, format_log_line, format_log_record, format_log_summary
from .log_pipeline import DownloadLogSummary, LogRecord
from .log_view import LogViewer
from .step_controller import StepController
from .steps import FileResult, PipelineStep, StepState, StepWidget
from .worker import DownloadWorker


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
        options: Dict[str, Any],
        cache: ChapterCache,
        all_chapters: Optional[List[Dict[str, Any]]] = None,
        parent: Optional[QWidget] = None,
        *,
        cover_source: Optional[CoverSource] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("downloadDialog")
        self.finished.connect(self.deleteLater)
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
        self.cover_source = cover_source

        self.download_worker: Optional[DownloadWorker] = None
        self.created_files: List[str] = []
        self._close_requested = False
        self._pending_result = QDialog.DialogCode.Rejected.value
        self._dialog_finished = False
        self._worker_finished = False
        self._cancel_requested = False
        self._is_terminal = False
        self._start_time = time.monotonic()
        self._last_remaining: Optional[float] = None
        self._log_summary: Optional[DownloadLogSummary] = None
        self._logged_files: set[str] = set()
        self._logged_format_errors: set[str] = set()
        self._logged_image_optimization = False
        self._network_waits: Dict[tuple[str, str], NetworkWaitEvent] = {}

        self._steps: Dict[str, PipelineStep] = {}
        self._step_widgets: Dict[str, StepWidget] = {}
        self._base_dialog_height: Optional[int] = None
        self._collapsed_height: Optional[int] = None

        self.step_controller = StepController(
            steps=self._steps,
            selected_formats=self.selected_formats,
            on_step_updated=self._on_step_updated,
        )

        self._setup_ui()
        self._init_geometry()
        self._init_timer()
        self._start_download()

    def _init_timer(self) -> None:
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._on_tick)

    def _setup_ui(self) -> None:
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
        self.subtitle_label = ElidedLabel(
            f"{format_chapter_count(ch_count)} · {fmt_str}", elide_mode=Qt.TextElideMode.ElideRight
        )
        self.subtitle_label.setObjectName("dialogSubtitle")
        info_layout.addWidget(self.subtitle_label)

        header_layout.addLayout(info_layout, 1)

        self.elapsed_time_label = QLabel("00:00")
        self.elapsed_time_label.setObjectName("elapsedTimeLabel")
        header_layout.addWidget(
            self.elapsed_time_label, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight
        )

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

        self.network_wait_widget = QWidget(self)
        self.network_wait_widget.setObjectName("downloadWaitWidget")
        self.network_wait_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        wait_layout = QHBoxLayout(self.network_wait_widget)
        wait_layout.setContentsMargins(0, 0, 0, 0)
        wait_layout.setSpacing(6)
        self.wait_hourglass = HourglassWidget(self.network_wait_widget)
        self.network_wait_label = ElidedLabel(parent=self.network_wait_widget)
        self.network_wait_label.setObjectName("downloadWaitLabel")
        wait_layout.addWidget(self.wait_hourglass)
        wait_layout.addWidget(self.network_wait_label, 1)
        self.network_wait_widget.hide()
        footer_layout.addWidget(self.network_wait_widget, 1)
        footer_layout.addStretch()

        self.close_btn = QPushButton("Отмена")
        self.close_btn.setObjectName("footerActionBtn")
        self.close_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.close_btn.clicked.connect(self._on_action_button_clicked)
        footer_layout.addWidget(self.close_btn)

        dialog_layout.addLayout(footer_layout, 0)
        self._apply_tab_order()

    def _apply_tab_order(self) -> None:
        chain = []
        for step_widget in self._step_widgets.values():
            chain.extend([step_widget.open_file_btn, step_widget.open_folder_btn])
        chain.extend([self.toggle_log_btn, self.log_text, self.close_btn])
        for first, second in zip(chain, chain[1:]):
            QWidget.setTabOrder(first, second)

    def _build_initial_steps(self) -> None:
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
            self._add_step("images", "Оптимизация изображений")

        for fmt in self.selected_formats:
            fmt_key = f"format:{fmt}"
            self._add_step(fmt_key, f"Сборка {fmt}")

    def _add_step(self, key: str, title: str, state: StepState = StepState.PENDING) -> None:
        """Добавление шага в модель и UI."""
        if key in self._steps:
            return

        started_at = time.monotonic() if state == StepState.RUNNING else None
        step = PipelineStep(key=key, title=title, state=state, started_at=started_at)
        self._steps[key] = step

        widget = StepWidget(step, self.steps_container)
        widget.open_file_requested.connect(self._open_file)
        widget.open_folder_requested.connect(self._open_file_folder)
        self._step_widgets[key] = widget
        self.steps_layout.addWidget(widget)

        self._update_height_constraint()
        if hasattr(self, "close_btn"):
            self._apply_tab_order()

    def _on_step_updated(self, key: str, step: PipelineStep) -> None:
        """Слушатель обновлений шагов от контроллера: актуализация виджетов."""
        if key in self._step_widgets:
            self._step_widgets[key].render(step)
        self._update_height_constraint()

    def _start_step(self, key: str) -> None:
        """Перевод шага в состояние RUNNING через контроллер."""
        self.step_controller.start_step(key)

    def _finish_step(
        self,
        key: str,
        state: StepState,
        error: Optional[str] = None,
        file_result: Optional[FileResult] = None,
    ) -> None:
        """Перевод шага в терминальное состояние через контроллер."""
        self.step_controller.finish_step(key, state, error=error, file_result=file_result)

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

    def _activate_layouts(self) -> None:
        """Активация и инвалидация компоновщиков для актуализации sizeHint."""
        if hasattr(self, "steps_container") and self.steps_container.layout():
            self.steps_container.layout().activate()
            self.steps_container.adjustSize()
        if self.layout():
            self.layout().invalidate()
            self.layout().activate()

    def _init_geometry(self) -> None:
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

    def _update_height_constraint(self) -> None:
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

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "toggle_log_btn") and not self.toggle_log_btn.isChecked():
            self._collapsed_height = self.height()

    def _on_tick(self) -> None:
        """Обновление таймера прошедшего времени."""
        elapsed = time.monotonic() - self._start_time
        self.elapsed_time_label.setText(format_duration(elapsed))
        self._refresh_network_wait()

    def _on_network_wait(self, event: NetworkWaitEvent) -> None:
        if self._cancel_requested or self._is_terminal or self._close_requested or self._worker_finished:
            return
        key = (event.operation_id, event.wait_id)
        if event.state == "waiting":
            self._network_waits[key] = event
        else:
            self._network_waits.pop(key, None)
        self._refresh_network_wait()

    def _refresh_network_wait(self) -> None:
        now = time.monotonic()
        waits = list(self._network_waits.values())
        if not waits or not any(now - event.started_at >= 1.0 for event in waits):
            self.wait_hourglass.set_running(False)
            self.network_wait_widget.hide()
            return

        first = min(waits, key=lambda event: event.resume_at)
        remaining = math.ceil(max(0.0, first.resume_at - now))
        label = {
            "budget": "Лимит изображений" if first.budget == "images" else "Лимит API",
            "cooldown": "Пауза бюджета API",
            "backpressure": "Пауза сервера",
            "retry": "Повтор запроса",
        }[first.reason]
        estimate = f"около {format_duration(remaining)}" if remaining else "проверка доступности"
        self.network_wait_label.setText(f"{label}: {estimate}")

        budgets = {
            "api_authenticated": "API",
            "api_anonymous": "API",
            "images": "Изображения",
        }
        reasons = {
            "budget": "Исчерпан бюджет запросов",
            "cooldown": "Сервер временно ограничил бюджет запросов",
            "backpressure": "Сервер запросил общую паузу",
            "retry": "Ожидание перед повторной попыткой",
        }
        lines = [f"Запросов в ожидании: {len(waits)}"]
        lines.extend(sorted({
            f"{budgets.get(event.budget, 'Сеть')}: {reasons[event.reason]}."
            for event in waits
        }))
        lines.append("Продолжение автоматическое.")
        tooltip = "\n".join(lines)
        self.network_wait_widget.setToolTip(tooltip)
        self.network_wait_label.setToolTip(tooltip)
        self.network_wait_label.setAccessibleDescription(tooltip)
        self.wait_hourglass.setToolTip(tooltip)
        self.network_wait_widget.show()
        self.wait_hourglass.set_running(True)

    def _clear_network_waits(self) -> None:
        self._network_waits.clear()
        self.wait_hourglass.set_running(False)
        self.network_wait_widget.hide()
        self.network_wait_label.setText("")
        self.network_wait_widget.setToolTip("")
        self.wait_hourglass.setToolTip("")
        self.network_wait_label.setAccessibleDescription("")

    def _on_log_toggled(self, checked: bool) -> None:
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

    def expand_log(self) -> None:
        """Принудительное раскрытие журнала."""
        if not self.toggle_log_btn.isChecked():
            self.toggle_log_btn.setChecked(True)

    def _open_file(self, file_path: str) -> None:
        """Открытие созданного файла книги."""
        open_path(file_path)

    def _open_file_folder(self, file_path: str) -> None:
        """Открытие папки с выделением конкретного файла в файловом менеджере."""
        reveal_in_file_manager(file_path, fallback_dir=self.save_dir)

    def _open_downloads_folder(self) -> None:
        """Открытие общей директории сохранения."""
        open_path(self.save_dir)

    def _on_action_button_clicked(self) -> None:
        """Обработка клика по кнопке Отмена / Закрыть."""
        if not self._worker_finished and not self._is_terminal and self.download_worker and self.download_worker.isRunning():
            self._cancel_download()
        else:
            self.close()

    def _start_download(self) -> None:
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
            cover_source=self.cover_source,
        )

        self.download_worker.log_record.connect(self._on_log_record)
        self.download_worker.log_summary_ready.connect(self._on_log_summary_ready)
        self.download_worker.chapter_download.connect(self._on_chapter_download)
        self.download_worker.image_progress.connect(self._on_image_progress)
        self.download_worker.time_update.connect(self._on_time_update)
        self.download_worker.format_progress.connect(self._on_format_progress)
        self.download_worker.warning_event.connect(self._on_warning_event)
        self.download_worker.status_event.connect(self._on_status_event)
        self.download_worker.network_wait_event.connect(self._on_network_wait)
        self.download_worker.format_failed.connect(self._on_format_failed)
        self.download_worker.download_finished.connect(self._on_download_finished)
        self.download_worker.error.connect(self._on_error)
        self.download_worker.finished.connect(self._on_worker_thread_finished)

        self._start_step("prepare")
        self._start_time = time.monotonic()
        self._timer.start()

        self.download_worker.start()

    def _on_status_event(self, code: str, message: str, context: Any) -> None:
        """Обработка структурированного события статуса через контроллер шагов."""
        if self._cancel_requested or self._is_terminal:
            return
        self.step_controller.handle_status_event(code, message, context)

    def _on_format_failed(self, format_name: str, error: str) -> None:
        """Обработка ошибки создания конкретного формата."""
        if self._cancel_requested or self._is_terminal:
            return
        self.step_controller.handle_format_failed(format_name, error)

    def _on_chapter_download(self, current: int, total: int) -> None:
        """Обновление прогресса скачивания глав."""
        if self._cancel_requested or self._is_terminal:
            return
        step = self._steps.get("chapters")
        if step and step.state not in (StepState.PENDING, StepState.RUNNING):
            return
        if "chapters" in self._step_widgets:
            was_hidden = self._step_widgets["chapters"].progress_bar.isHidden()
            self._step_widgets["chapters"].set_progress(
                current, total, self._last_remaining
            )
            if was_hidden:
                self._update_height_constraint()

        self.step_controller.handle_chapter_download(current, total)

    def _on_image_progress(self, current: int, total: int) -> None:
        """Обновление прогресса оптимизации изображений."""
        if self._cancel_requested or self._is_terminal:
            return
        step = self._steps.get("images")
        if step and step.state not in (StepState.PENDING, StepState.RUNNING):
            return
        if "images" in self._step_widgets:
            was_hidden = self._step_widgets["images"].progress_bar.isHidden()
            self._step_widgets["images"].set_progress(current, total)
            if was_hidden:
                self._update_height_constraint()

        self.step_controller.handle_image_progress(current, total)

    def _on_time_update(self, elapsed: float, remaining: float) -> None:
        """Обновление времени скачивания."""
        if self._cancel_requested or self._is_terminal:
            return
        step = self._steps.get("chapters")
        if step and step.state not in (StepState.PENDING, StepState.RUNNING):
            return
        self._last_remaining = remaining
        if "chapters" in self._step_widgets:
            self._step_widgets["chapters"].update_eta(remaining)

    def _on_format_progress(self, format_name: str, current: int, total: int) -> None:
        """Счётчик прогресса форматов."""
        pass

    def _on_progress_update(self, message: str) -> None:
        """Legacy-текст не дублирует отдельный канал structured records."""
        pass

    def _on_warning_event(self, message: str, auto_expand: bool) -> None:
        """Выборочный автопоказ; само сообщение приходит через log_record."""
        if self._cancel_requested or self._is_terminal:
            return
        if auto_expand:
            self.expand_log()

    def _on_log_record(self, record: LogRecord) -> None:
        if self._cancel_requested or self._is_terminal:
            return
        is_image_summary = isinstance(record.event, MessageEvent) and record.event.code == "images.optimization_summary"
        if is_image_summary and self._logged_image_optimization:
            return
        if isinstance(record.event, StageEvent):
            self.step_controller.handle_stage_event(record.event)
        lines = format_log_record(record)
        if lines:
            self.log_text.appendPlainText("\n".join(lines))
            if is_image_summary:
                self._logged_image_optimization = True
                if "images" in self._step_widgets:
                    self._step_widgets["images"].setToolTip(record.event.message)
            if isinstance(record.event, StatusEvent) and record.event.code == "file.created":
                self._logged_files.add(str(record.event.context.get("filename", "")))
            elif isinstance(record.event, FormatFailedEvent):
                self._logged_format_errors.add(str(record.event.context.get("format_id", record.event.format_name)))
        if isinstance(record.event, (ChapterSkippedEvent, FormatFailedEvent)) or (
            isinstance(record.event, MessageEvent) and record.event.level == EventLevel.ERROR
        ):
            self.expand_log()

    def _on_log_summary_ready(self, summary: DownloadLogSummary) -> None:
        if self._log_summary is not None:
            return
        self._log_summary = summary
        self._is_terminal = True
        self._cancel_requested = summary.outcome == "cancelled"
        self._clear_network_waits()
        self.created_files = list(summary.created_files)
        self._timer.stop()
        self.elapsed_time_label.setText(format_duration(summary.elapsed))
        self.step_controller.handle_log_summary(summary)
        if summary.image_optimization is not None:
            if not self._logged_image_optimization:
                self.log_text.appendPlainText("\n".join(format_log_record(summary.image_optimization)))
                self._logged_image_optimization = True
            if "images" in self._step_widgets:
                self._step_widgets["images"].setToolTip(summary.image_optimization.event.message)
        for path in summary.created_files:
            if path not in self._logged_files:
                record = LogRecord(
                    summary.completed_at, StatusEvent("gui_summary", "file.created", context={"filename": path}),
                    size_bytes=summary.file_sizes.get(path),
                )
                self.log_text.appendPlainText("\n".join(format_log_record(record)))
                self._logged_files.add(path)
        stages = {event.stage_key: event for event in summary.stages}
        for fmt, error in summary.format_errors.items():
            if fmt not in self._logged_format_errors:
                stage = stages.get(f"format:{fmt}")
                paths = stage.context.get("paths", ()) if stage else ()
                record = LogRecord(
                    summary.completed_at, FormatFailedEvent("gui_summary", fmt, error, context={"paths": paths}),
                    elapsed=stage.elapsed if stage else None,
                )
                self.log_text.appendPlainText("\n".join(format_log_record(record)))
                self._logged_format_errors.add(fmt)
        self.log_text.appendPlainText("\n".join(format_log_summary(summary)))
        if summary.fatal_error or summary.outcome == "failed":
            self.expand_log()
        self.close_btn.setText("Закрыть")
        self.close_btn.setEnabled(True)
        self.close_btn.setDefault(True)

    def _sync_log_summary(self) -> None:
        summary = self.download_worker.log_summary if self.download_worker else None
        if isinstance(summary, DownloadLogSummary):
            self._on_log_summary_ready(summary)

    def _on_download_finished(self, created_files: List[str]) -> None:
        """Обработка завершения работы сервиса."""
        self._sync_log_summary()
        if self._log_summary is not None:
            return
        self._is_terminal = True
        self.created_files = created_files
        self._clear_network_waits()
        self._timer.stop()

        elapsed = time.monotonic() - self._start_time
        self.elapsed_time_label.setText(format_duration(elapsed))

        is_cancelled = self._cancel_requested or (
            self.download_worker.is_cancelled if self.download_worker else False
        )
        format_errors = self.download_worker.format_errors if self.download_worker else {}
        completed_formats = (
            self.download_worker.completed_formats if self.download_worker else ()
        )

        self.step_controller.handle_download_finished(
            created_files=created_files,
            is_cancelled=is_cancelled,
            format_errors=format_errors,
            completed_formats=completed_formats,
        )

        self.close_btn.setText("Закрыть")
        self.close_btn.setEnabled(True)
        self.close_btn.setDefault(True)

    def _on_error(self, error_message: str) -> None:
        """Обработка фатальной ошибки."""
        self._sync_log_summary()
        if self._log_summary is not None:
            return
        self._is_terminal = True
        self._timer.stop()
        self._clear_network_waits()
        self.step_controller.handle_error(error_message)

        self.expand_log()
        self.close_btn.setText("Закрыть")
        self.close_btn.setEnabled(True)

    def _on_worker_thread_finished(self) -> None:
        """Безопасное закрытие окна после фактической остановки QThread."""
        self._sync_log_summary()
        self._worker_finished = True
        self._clear_network_waits()
        if self.download_worker is not None:
            self.download_worker.deleteLater()
        if self._close_requested:
            self.done(self._pending_result)

    def _cancel_download(self) -> None:
        """Запрос на отмену загрузки."""
        if self._worker_finished or self._is_terminal or (self.download_worker and self.download_worker._service_returned is True):
            return
        if not self._cancel_requested and self.download_worker and self.download_worker.isRunning():
            self._cancel_requested = True
            self._clear_network_waits()
            self.close_btn.setText("Отмена...")
            self.close_btn.setEnabled(False)
            self.download_worker.cancel()
            self.log_text.appendPlainText(format_log_line(datetime.now().astimezone(), "ИНФО", "Запрошена отмена..."))

    def closeEvent(self, event) -> None:
        """Крестик использует тот же протокол, что Esc и done()."""
        if self._request_close(QDialog.DialogCode.Rejected.value):
            event.accept()
        else:
            event.ignore()

    def reject(self) -> None:
        self.done(QDialog.DialogCode.Rejected.value)

    def accept(self) -> None:
        self.done(QDialog.DialogCode.Accepted.value)

    def done(self, result: int) -> None:
        self._request_close(result)

    def pending_worker(self):
        """Начатый поток до обработки finished в GUI, включая скрытый диалог."""
        worker = self.download_worker
        return worker if not self._worker_finished and is_thread_started(worker) else None

    def request_shutdown(self) -> None:
        """Запрашивает отмену без ожидания и сохраняет владельца потока."""
        self.reject()
        self.hide()

    def finish_shutdown(self) -> None:
        self.reject()

    def _request_close(self, result: int) -> bool:
        if self._dialog_finished:
            return True
        pending = self.pending_worker() is not None
        if not self._close_requested:
            self._pending_result = int(result)
            if pending:
                self.log_text.appendPlainText(format_log_line(
                    datetime.now().astimezone(), "ИНФО", "Ожидание завершения фонового потока...",
                ))
        self._close_requested = True
        self._clear_network_waits()
        if pending:
            self._cancel_download()
            return False
        self._dialog_finished = True
        self._timer.stop()
        super().done(self._pending_result)
        return True
