"""
Qt EventSink адаптер для трансляции событий pipeline в Qt-сигналы DownloadWorker.
"""

from typing import TYPE_CHECKING, Mapping

from ..events import (
    ChapterProgressEvent,
    ChapterSkippedEvent,
    EventLevel,
    FormatFailedEvent,
    FormatProgressEvent,
    ImageProgressEvent,
    ImageWarningEvent,
    MessageEvent,
    NetworkRetryEvent,
    NetworkWaitEvent,
    OverallProgressEvent,
    PipelineEvent,
    StatusEvent,
)

if TYPE_CHECKING:
    from .download import DownloadWorker


class QtEventSink:
    """Адаптер EventSink для передачи событий в Qt-поток через сигналы."""

    def __init__(self, worker: "DownloadWorker") -> None:
        self.worker = worker

    def emit(self, event: PipelineEvent) -> None:
        """Трансляция события pipeline в Qt-сигналы worker'а."""
        if getattr(self.worker, "is_cancelled", False):
            return

        if isinstance(event, ChapterProgressEvent):
            self.worker.chapter_download.emit(event.current, event.total)
            chapter_title = f"Глава {event.number}"
            if event.name:
                chapter_title += f" — {event.name}"
            self.worker.progress_update.emit(f"Загрузка: {chapter_title}")
            self.worker.time_update.emit(event.elapsed, event.remaining)

        elif isinstance(event, ImageProgressEvent):
            if hasattr(self.worker, "image_progress"):
                self.worker.image_progress.emit(event.current, event.total)

        elif isinstance(event, FormatProgressEvent):
            self.worker.format_progress.emit(event.format_name, event.current, event.total)

        elif isinstance(event, FormatFailedEvent):
            self.worker.has_errors = True
            self.worker.format_failed.emit(event.format_name, event.error)
            paths = (
                event.context.get("paths")
                if isinstance(event.context, (dict, Mapping))
                else None
            )
            if paths and len(paths) > 0:
                self.worker.warning_event.emit(
                    f"❌ {event.format_name} не завершен: {event.error} (создано файлов: {len(paths)})",
                    True,
                )
            else:
                self.worker.warning_event.emit(
                    f"❌ {event.format_name} не создан: {event.error}", True
                )

        elif isinstance(event, ChapterSkippedEvent):
            reason = f": {event.reason}" if event.reason else ""
            self.worker.warning_event.emit(f"⚠️ Глава {event.number} пропущена{reason}", True)

        elif isinstance(event, ImageWarningEvent):
            self.worker.warning_event.emit(f"⚠️ {event.reason}", False)

        elif isinstance(event, StatusEvent):
            ctx = dict(event.context) if event.context is not None else {}
            self.worker.status_event.emit(event.code, event.message or "", ctx)
            if event.message:
                self.worker.progress_update.emit(event.message)

        elif isinstance(event, OverallProgressEvent):
            pass

        elif isinstance(event, NetworkWaitEvent):
            self.worker.network_wait_event.emit(event)

        elif isinstance(event, NetworkRetryEvent):
            error_type = f"Ошибка HTTP {event.status_code}" if event.status_code else "Ошибка соединения"
            delay_str = f" через {event.delay:.1f} сек..." if event.delay > 0 else "..."
            msg = f"⚠️ {error_type}: {event.error}. Попытка {event.attempt}/{event.max_attempts}{delay_str}"
            self.worker.warning_event.emit(msg, False)

        elif isinstance(event, MessageEvent):
            if event.level in (EventLevel.WARNING, EventLevel.ERROR):
                auto_expand = (event.level == EventLevel.ERROR)
                self.worker.warning_event.emit(event.message, auto_expand)
            elif event.message:
                self.worker.progress_update.emit(event.message)
