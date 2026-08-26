"""
Qt EventSink адаптер для трансляции событий pipeline в Qt-сигналы DownloadWorker.
"""

from typing import TYPE_CHECKING

from ..events import (
    ChapterProgressEvent,
    ChapterSkippedEvent,
    EventLevel,
    FormatFailedEvent,
    FormatProgressEvent,
    ImageWarningEvent,
    MessageEvent,
    NetworkRetryEvent,
    OverallProgressEvent,
    PipelineEvent,
    StatusEvent,
)

if TYPE_CHECKING:
    from .download_dialog import DownloadWorker


class QtEventSink:
    """Адаптер EventSink для передачи событий в Qt-поток через сигналы."""

    def __init__(self, worker: "DownloadWorker") -> None:
        self.worker = worker

    def emit(self, event: PipelineEvent) -> None:
        """Трансляция события в сигналы worker'а."""
        if getattr(self.worker, "is_cancelled", False):
            return

        if isinstance(event, ChapterProgressEvent):
            self.worker.chapter_download.emit(event.current, event.total)
            chapter_title = f"Глава {event.number}"
            if event.name:
                chapter_title += f" — {event.name}"
            self.worker.progress_update.emit(f"Загрузка: {chapter_title}")
            self.worker.time_update.emit(event.elapsed, event.remaining)

        elif isinstance(event, FormatProgressEvent):
            self.worker.format_progress.emit(event.format_name, event.current, event.total)

        elif isinstance(event, FormatFailedEvent):
            self.worker.has_errors = True
            if hasattr(self.worker, "warning_message"):
                self.worker.warning_message.emit(f"❌ {event.format_name} не создан")
            else:
                self.worker.error.emit(f"Ошибка при создании {event.format_name}: {event.error}")

        elif isinstance(event, ChapterSkippedEvent):
            if hasattr(self.worker, "warning_message"):
                reason = f": {event.reason}" if event.reason else ""
                self.worker.warning_message.emit(f"⚠️ Глава {event.number} пропущена{reason}")
            else:
                self.worker.error.emit(f"⚠️ Глава {event.number} не обработана: {event.reason}")

        elif isinstance(event, ImageWarningEvent):
            if hasattr(self.worker, "warning_message"):
                self.worker.warning_message.emit(f"⚠️ {event.reason}")

        elif isinstance(event, StatusEvent):
            if event.message:
                self.worker.progress_update.emit(event.message)

        elif isinstance(event, OverallProgressEvent):
            pass

        elif isinstance(event, NetworkRetryEvent):
            if hasattr(self.worker, "warning_message"):
                error_type = f"Ошибка HTTP {event.status_code}" if event.status_code else "Ошибка соединения"
                delay_str = f" через {event.delay:.1f} сек..." if event.delay > 0 else "..."
                self.worker.warning_message.emit(
                    f"⚠️ {error_type}: {event.error}. Попытка {event.attempt}/{event.max_attempts}{delay_str}"
                )

        elif isinstance(event, MessageEvent):
            if event.level in (EventLevel.WARNING, EventLevel.ERROR):
                if hasattr(self.worker, "warning_message"):
                    self.worker.warning_message.emit(f"{event.message}")
                else:
                    self.worker.error.emit(event.message)
            else:
                if event.message:
                    self.worker.progress_update.emit(event.message)
