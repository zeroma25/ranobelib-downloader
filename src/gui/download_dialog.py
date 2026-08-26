"""
Диалог для отображения процесса загрузки глав и создания книг
"""

import html
import os
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QThread, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QMouseEvent
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..api import OperationCancelledError, RanobeLibAPI
from ..branches import normalize_chapter_selections
from ..cache import ChapterCache
from ..creators import CREATORS
from ..download_service import DownloadRequest, DownloadService
from ..img import ImageHandler
from ..parser import RanobeLibParser
from ..settings import settings
from .event_sink import QtEventSink


class DownloadWorker(QThread):
    """Рабочий поток для скачивания глав и создания книг."""

    progress_update = pyqtSignal(str)
    chapter_download = pyqtSignal(int, int)
    time_update = pyqtSignal(float, float)  # elapsed, remaining
    format_progress = pyqtSignal(str, int, int)
    warning_message = pyqtSignal(str)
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
    """Диалог для отображения прогресса загрузки"""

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
        self.cache = cache
        self.novel_info = novel_info
        self.selected_chapters = selected_chapters
        self.selected_formats = selected_formats
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.save_dir = save_dir
        self.options = options
        self.all_chapters = all_chapters

        self.download_worker = None
        self.created_files = []
        self._close_requested = False

        self._setup_ui()
        self._start_download()

    @staticmethod
    def _create_header_label(text: str) -> QLabel:
        label = QLabel(text)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        return label

    def _setup_ui(self):
        """Настройка интерфейса диалога"""
        self.setWindowTitle("Загрузка и создание книг")
        self.setMinimumWidth(600)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        chapters_layout = QVBoxLayout()
        chapters_layout.setSpacing(4)

        chapters_label = self._create_header_label("Прогресс загрузки")
        chapters_layout.addWidget(chapters_label)

        self.chapters_progress = QProgressBar()
        self.chapters_progress.setTextVisible(True)
        self.chapters_progress.setRange(0, 0)
        chapters_layout.addWidget(self.chapters_progress)

        time_layout = QHBoxLayout()
        time_layout.setContentsMargins(2, 0, 2, 0)

        self.elapsed_time_label = QLabel("Прошло: 00:00:00")
        self.elapsed_time_label.setStyleSheet("color: #a0a0a0;")
        time_layout.addWidget(self.elapsed_time_label)

        time_layout.addStretch()

        self.remaining_time_label = QLabel("Осталось: Расчет...")
        self.remaining_time_label.setStyleSheet("color: #a0a0a0;")
        time_layout.addWidget(self.remaining_time_label)

        self.time_label = self.elapsed_time_label

        chapters_layout.addLayout(time_layout)

        layout.addLayout(chapters_layout)

        log_layout = QVBoxLayout()
        log_layout.setSpacing(4)

        log_header_layout = QHBoxLayout()
        log_label = self._create_header_label("Лог операций")
        log_header_layout.addWidget(log_label)
        log_header_layout.addStretch()

        self.status_label = QLabel("Подготовка к загрузке...")
        self.status_label.setStyleSheet("color: #a0a0a0;")
        log_header_layout.addWidget(self.status_label)

        log_layout.addLayout(log_header_layout)

        self.log_text = LogViewer()
        log_layout.addWidget(self.log_text)

        layout.addLayout(log_layout)

        buttons_layout = QHBoxLayout()

        self.open_folder_btn = QPushButton("Открыть папку с файлами")
        self.open_folder_btn.clicked.connect(self._open_downloads_folder)
        self.open_folder_btn.setEnabled(False)
        buttons_layout.addWidget(self.open_folder_btn)

        self.close_btn = QPushButton("Отмена")
        self.close_btn.clicked.connect(self._on_action_button_clicked)
        buttons_layout.addWidget(self.close_btn)

        layout.addLayout(buttons_layout)

    def _on_action_button_clicked(self):
        """Обработка нажатия на объединенную кнопку Отмена / Закрыть"""
        if self.download_worker and self.download_worker.isRunning():
            self._cancel_download()
        else:
            self.close()

    def _start_download(self):
        """Запуск рабочего потока скачивания"""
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

        self.download_worker.progress_update.connect(self._update_progress)
        self.download_worker.chapter_download.connect(self._update_chapters_progress)
        self.download_worker.time_update.connect(self._update_time)
        self.download_worker.format_progress.connect(self._update_format_progress)
        self.download_worker.warning_message.connect(self._on_warning)
        self.download_worker.download_finished.connect(self._on_download_finished)
        self.download_worker.error.connect(self._on_error)

        self.download_worker.start()

    def _on_warning(self, message: str):
        """Обработка нефатального предупреждения / лога"""
        self.log_text.appendPlainText(message)

    def _update_progress(self, message: str):
        """Обновление лога и общего прогресса"""
        if "Сжатие изображений" in message:
            self.status_label.setText("Сжатие изображений...")
        self.log_text.appendPlainText(message)

    def _update_chapters_progress(self, current: int, total: int):
        """Обновление прогресса загрузки глав"""
        if total > 0 and (self.chapters_progress.maximum() != total or self.chapters_progress.minimum() != 0):
            self.chapters_progress.setRange(0, total)
            self.chapters_progress.setFormat("%v/%m глав (%p%)")
        self.chapters_progress.setValue(current)
        if total > 0 and current < total:
            self.status_label.setText("Загрузка глав...")
        elif total > 0 and current >= total:
            self.remaining_time_label.setText("Осталось: --:--:--")
            if self.selected_formats:
                self.status_label.setText("Создание файлов...")
            else:
                self.status_label.setText("Сохранение в кэш...")

    def _update_time(self, elapsed: float, remaining: float):
        """Обновление информации о времени"""

        def format_time(seconds: float) -> str:
            if seconds < 0:
                return "Расчет..."
            hours = int(seconds // 3600)
            minutes = int((seconds % 3600) // 60)
            seconds = int(seconds % 60)
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

        self.elapsed_time_label.setText(f"Прошло: {format_time(elapsed)}")
        if self.chapters_progress.maximum() > 0 and self.chapters_progress.value() >= self.chapters_progress.maximum():
            self.remaining_time_label.setText("Осталось: --:--:--")
        else:
            self.remaining_time_label.setText(f"Осталось: {format_time(remaining)}")

    def _update_format_progress(self, format_name: str, current: int, total: int):
        """Обновление статуса создания форматов"""
        if total > 1:
            self.status_label.setText(f"Создание форматов ({current}/{total}): {format_name}...")
        else:
            self.status_label.setText(f"Создание {format_name}...")

    def _on_download_finished(self, created_files: List[str]):
        """Обработка успешного завершения загрузки"""
        self.created_files = created_files
        self.close_btn.setText("Закрыть")
        self.close_btn.setEnabled(True)
        is_cancelled = self.download_worker.is_cancelled if self.download_worker else False
        format_errors = self.download_worker.format_errors if self.download_worker else {}
        is_cache_only = self.download_worker.is_cache_only if self.download_worker else False

        if self.chapters_progress.maximum() == 0:
            self.chapters_progress.setRange(0, 1)
            self.chapters_progress.setValue(0 if is_cancelled else 1)

        def append_file_link(index: int, file_path: str):
            file_url = QUrl.fromLocalFile(file_path).toString()
            escaped_path = html.escape(file_path)
            self.log_text.appendHtml(
                f'{index}. <a href="{file_url}" style="color: #4da6ff; text-decoration: underline;">{escaped_path}</a>'
            )

        if is_cancelled:
            self.remaining_time_label.setText("Осталось: --:--:--")
            self.status_label.setText("Процесс отменен")
            if created_files:
                self.open_folder_btn.setEnabled(True)
                self.open_folder_btn.setDefault(True)
                self.log_text.appendPlainText("\n⚠️ Процесс отменен. Созданные файлы:")
                for i, file_path in enumerate(created_files, 1):
                    append_file_link(i, file_path)
            else:
                self.log_text.appendPlainText("\n⛔️ Процесс отменен пользователем.")
        elif is_cache_only:
            self.remaining_time_label.setText("Осталось: 00:00:00")
            self.status_label.setText("Готово (сохранено в кэш)")
        else:
            self.remaining_time_label.setText("Осталось: 00:00:00")
            if format_errors:
                self.status_label.setText("Завершено с ошибками")
            else:
                self.status_label.setText("Готово")

            if created_files:
                self.open_folder_btn.setEnabled(True)
                self.open_folder_btn.setDefault(True)
                if format_errors:
                    self.log_text.appendPlainText("\n📁 Успешно созданы файлы:")
                else:
                    self.log_text.appendPlainText("\n📁 Созданы файлы:")
                for i, file_path in enumerate(created_files, 1):
                    append_file_link(i, file_path)

            if format_errors:
                self.log_text.appendPlainText("\n❌ Не удалось создать форматы:")
                for fmt, err in format_errors.items():
                    self.log_text.appendPlainText(f"• {fmt}: {err}")
            elif not created_files:
                self.log_text.appendPlainText("\n❌ Ни одного файла не было создано")

        if self._close_requested:
            self.accept()

    def _on_error(self, error_message: str):
        """Обработка ошибки"""
        if self.chapters_progress.maximum() == 0:
            self.chapters_progress.setRange(0, 1)
            self.chapters_progress.setValue(0)
            self.chapters_progress.setFormat("Ошибка")
        self.remaining_time_label.setText("Осталось: --:--:--")
        self.status_label.setText("Ошибка")
        self.log_text.appendPlainText(f"\n❌ Ошибка: {error_message}")
        self.close_btn.setText("Закрыть")
        self.close_btn.setEnabled(True)

    def _open_downloads_folder(self):
        """Открытие папки с созданными файлами"""
        if os.path.exists(self.save_dir):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.save_dir))

    def _cancel_download(self):
        """Отмена процесса скачивания"""
        if self.download_worker and self.download_worker.isRunning():
            if self.chapters_progress.maximum() == 0:
                self.chapters_progress.setRange(0, 1)
                self.chapters_progress.setValue(0)
                self.chapters_progress.setFormat("Отменено")
            self.remaining_time_label.setText("Осталось: --:--:--")
            self.status_label.setText("Отмена...")
            self.close_btn.setEnabled(False)
            self.download_worker.cancel()

    def closeEvent(self, event):
        """Обработка закрытия диалога."""
        if self.download_worker and self.download_worker.isRunning():
            self.log_text.appendPlainText("\n⏳ Ожидание завершения фоновых задач...")
            self._close_requested = True
            self.close_btn.setEnabled(False)
            self.download_worker.cancel()
            event.ignore()
        else:
            super().closeEvent(event)