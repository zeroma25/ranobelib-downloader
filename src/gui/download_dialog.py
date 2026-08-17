"""
Диалог для отображения процесса загрузки глав и создания книг
"""

import os
from typing import Any, Dict, List, Optional, Sequence

from PyQt6.QtCore import QThread, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from ..api import OperationCancelledError, RanobeLibAPI
from ..branches import normalize_chapter_selections
from ..cache import ChapterCache
from ..creators import CREATORS
from ..download_service import DownloadRequest, DownloadService
from ..img import ImageHandler
from ..parser import RanobeLibParser
from ..settings import settings


class DownloadWorker(QThread):
    """Рабочий поток для скачивания глав и создания книг."""

    progress_update = pyqtSignal(str, int)
    chapter_download = pyqtSignal(int, int)
    time_update = pyqtSignal(float, float)  # elapsed, remaining
    format_progress = pyqtSignal(str, int, int)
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

    def cancel(self):
        """Сигнал потоку на остановку."""
        if not self.is_cancelled:
            self.progress_update.emit("Отмена процесса...", 0)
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

            def on_chapter_progress(
                current: int, total: int, prep: Dict[str, Any], elapsed: float, remaining: float
            ) -> None:
                if self.is_cancelled:
                    return
                self.chapter_download.emit(current, total)
                chapter_title = f"Глава {prep.get('number', '?')}"
                if prep.get("name"):
                    chapter_title += f" - {prep.get('name')}"
                pct = int(100 * (current / total)) if total else 0
                self.progress_update.emit(f"Загрузка {chapter_title}...", pct)
                self.time_update.emit(elapsed, remaining)

            def on_format_progress(fmt: str, current: int, total: int) -> None:
                if self.is_cancelled:
                    return
                self.format_progress.emit(fmt, current, total)
                self.progress_update.emit(f"Создан файл {fmt}...", int(100 * (current / total)))

            def on_status(msg: str) -> None:
                if not self.is_cancelled:
                    self.progress_update.emit(msg, 0)

            result = service.execute(
                request,
                on_status=on_status,
                on_chapter_progress=on_chapter_progress,
                on_format_progress=on_format_progress,
            )
            self.created_files = list(result.created_files)
            if result.cancelled:
                self.is_cancelled = True
            elif result.format_errors:
                self.has_errors = True
                for fmt, err in result.format_errors.items():
                    self.error.emit(f"Ошибка при создании {fmt}: {err}")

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

    def _setup_ui(self):
        """Настройка интерфейса диалога"""
        self.setWindowTitle("Загрузка и создание книг")
        self.setMinimumWidth(600)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        layout = QVBoxLayout(self)

        chapters_group = QGroupBox("Прогресс загрузки глав")
        chapters_layout = QVBoxLayout(chapters_group)

        self.chapters_progress = QProgressBar()
        self.chapters_progress.setTextVisible(True)
        self.chapters_progress.setFormat("%v/%m глав (%p%)")
        self.chapters_progress.setMaximum(len(self.selected_chapters))
        self.chapters_progress.setValue(0)
        chapters_layout.addWidget(self.chapters_progress)

        self.time_label = QLabel("Прошло: 00:00:00 | Осталось: Расчет...")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        chapters_layout.addWidget(self.time_label)

        layout.addWidget(chapters_group)

        self.formats_group = QGroupBox("Создание файлов")
        formats_layout = QVBoxLayout(self.formats_group)

        self.formats_progress = QProgressBar()
        self.formats_progress.setTextVisible(True)
        self.formats_progress.setFormat("%v/%m форматов (%p%)")
        self.formats_progress.setMaximum(len(self.selected_formats))
        self.formats_progress.setValue(0)
        formats_layout.addWidget(self.formats_progress)

        if not self.selected_formats:
            self.formats_group.setVisible(False)

        layout.addWidget(self.formats_group)

        log_group = QGroupBox("Лог операций")
        log_layout = QVBoxLayout(log_group)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        log_layout.addWidget(self.log_text)

        layout.addWidget(log_group)

        buttons_layout = QHBoxLayout()

        self.open_folder_btn = QPushButton("Открыть папку с файлами")
        self.open_folder_btn.clicked.connect(self._open_downloads_folder)
        self.open_folder_btn.setEnabled(False)
        buttons_layout.addWidget(self.open_folder_btn)

        self.cancel_btn = QPushButton("Отмена")
        self.cancel_btn.clicked.connect(self._cancel_download)
        buttons_layout.addWidget(self.cancel_btn)

        self.close_btn = QPushButton("Закрыть")
        self.close_btn.clicked.connect(self.close)
        self.close_btn.setEnabled(False)
        buttons_layout.addWidget(self.close_btn)

        layout.addLayout(buttons_layout)

    def _start_download(self):
        """Запуск рабочего потока скачивания"""
        self.image_handler.reset()
        self.api.cancellation_event.clear()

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
        self.download_worker.download_finished.connect(self._on_download_finished)
        self.download_worker.error.connect(self._on_error)

        self.download_worker.start()

    def _update_progress(self, message: str, percentage: int):
        """Обновление лога и общего прогресса"""
        self.log_text.append(message)

    def _update_chapters_progress(self, current: int, total: int):
        """Обновление прогресса загрузки глав"""
        self.chapters_progress.setValue(current)

    def _update_time(self, elapsed: float, remaining: float):
        """Обновление информации о времени"""

        def format_time(seconds: float) -> str:
            if seconds < 0:
                return "Расчет..."
            hours = int(seconds // 3600)
            minutes = int((seconds % 3600) // 60)
            seconds = int(seconds % 60)
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

        self.time_label.setText(
            f"Прошло: {format_time(elapsed)} | Осталось: {format_time(remaining)}"
        )

    def _update_format_progress(self, format_name: str, current: int, total: int):
        """Обновление прогресса создания форматов"""
        self.formats_progress.setValue(current)

    def _on_download_finished(self, created_files: List[str]):
        """Обработка успешного завершения загрузки"""
        self.created_files = created_files
        self.cancel_btn.setEnabled(False)
        self.close_btn.setEnabled(True)
        is_cancelled = self.download_worker.is_cancelled if self.download_worker else False
        has_errors = self.download_worker.has_errors if self.download_worker else False

        if is_cancelled:
            if created_files:
                self.open_folder_btn.setEnabled(True)
                self.log_text.append("\n⚠️ Процесс отменен. Созданные файлы:")
                for file_path in created_files:
                    self.log_text.append(f"📁 {file_path}")
            else:
                self.log_text.append("\n⛔️ Процесс отменен пользователем.")
        elif has_errors:
            if created_files:
                self.open_folder_btn.setEnabled(True)
                self.log_text.append("\n⚠️ Загрузка завершена с ошибками для некоторых форматов:")
                for file_path in created_files:
                    self.log_text.append(f"📁 Создан файл: {file_path}")
            else:
                self.log_text.append("\n❌ Ни одного файла не было создано из-за ошибок.")
        elif self.download_worker and self.download_worker.is_cache_only:
            self.log_text.append("\n✅ Главы успешно сохранены в кэш!")
        else:
            if created_files:
                self.open_folder_btn.setEnabled(True)
                self.log_text.append("\n✅ Все операции успешно завершены!")
                for file_path in created_files:
                    self.log_text.append(f"📁 Создан файл: {file_path}")
            else:
                self.log_text.append("\n❌ Ни одного файла не было создано")

        if self._close_requested:
            self.accept()

    def _on_error(self, error_message: str):
        """Обработка ошибки"""
        self.log_text.append(f"\n❌ Ошибка: {error_message}")
        self.cancel_btn.setEnabled(False)
        self.close_btn.setEnabled(True)

    def _open_downloads_folder(self):
        """Открытие папки с созданными файлами"""
        if os.path.exists(self.save_dir):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.save_dir))

    def _cancel_download(self):
        """Отмена процесса скачивания"""
        if self.download_worker and self.download_worker.isRunning():
            self.cancel_btn.setEnabled(False)
            self.download_worker.cancel()

    def closeEvent(self, event):
        """Обработка закрытия диалога."""
        if self.download_worker and self.download_worker.isRunning():
            self.log_text.append("\n⏳ Ожидание завершения фоновых задач...")
            self._close_requested = True
            self.cancel_btn.setEnabled(False)
            self.download_worker.cancel()
            event.ignore()
        else:
            super().closeEvent(event)