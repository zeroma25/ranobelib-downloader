"""
CLI EventSink для вывода событий pipeline в консоль и управления tqdm.
"""

import math
import threading
import time
from typing import Mapping, Optional

from tqdm import tqdm

from ..events import (
    ChapterProgressEvent,
    ChapterSkippedEvent,
    FormatFailedEvent,
    ImageProgressEvent,
    ImageWarningEvent,
    MessageEvent,
    NetworkRetryEvent,
    NetworkWaitEvent,
    PipelineEvent,
    StageEvent,
    StatusEvent,
)


class CLIEventSink:
    """Адаптер EventSink для интерфейса командной строки (CLI)."""

    def __init__(self) -> None:
        self._chapter_pbar: Optional[tqdm] = None
        self._image_pbar: Optional[tqdm] = None
        self._lock = threading.RLock()
        self._network_waits: dict[tuple[str, str], NetworkWaitEvent] = {}

    def emit(self, event: PipelineEvent) -> None:
        """Обработка события pipeline."""
        with self._lock:
            if isinstance(event, StageEvent):
                return
            if isinstance(event, ChapterProgressEvent):
                self._handle_chapter_progress(event)
            elif isinstance(event, ImageProgressEvent):
                self._handle_image_progress(event)
            elif isinstance(event, ChapterSkippedEvent):
                self._write_line(f"⚠️ Глава {event.number} не обработана: {event.reason}")
            elif isinstance(event, ImageWarningEvent):
                self._write_line(f"⚠️ {event.reason}")
            elif isinstance(event, StatusEvent):
                if event.message:
                    self._write_line(event.message)
            elif isinstance(event, FormatFailedEvent):
                paths = (
                    event.context.get("paths")
                    if isinstance(event.context, (dict, Mapping))
                    else None
                )
                if paths and len(paths) > 0:
                    self._write_line(f"❌ {event.format_name} не завершен: {event.error} (создано файлов: {len(paths)})")
                else:
                    self._write_line(f"❌ {event.format_name} не создан")
            elif isinstance(event, NetworkRetryEvent):
                error_type = f"Ошибка HTTP {event.status_code}" if event.status_code else "Ошибка соединения"
                delay_str = f" через {event.delay:.1f} сек..." if event.delay > 0 else "..."
                self._write_line(
                    f"⚠️ {error_type}: {event.error}. Попытка {event.attempt}/{event.max_attempts}{delay_str}"
                )
            elif isinstance(event, NetworkWaitEvent):
                self._handle_network_wait(event)
            elif isinstance(event, MessageEvent):
                if event.code != "chapters.failed_summary":
                    self._write_line(event.message)

    def _handle_network_wait(self, event: NetworkWaitEvent) -> None:
        key = (event.operation_id, event.wait_id)
        if event.state == "waiting":
            already_waiting = any(
                previous.reason == event.reason and previous.budget == event.budget
                for previous in self._network_waits.values()
            )
            self._network_waits[key] = event
            if not already_waiting:
                label = {
                    "budget": "Лимит изображений" if event.budget == "images" else "Лимит API",
                    "cooldown": "Пауза бюджета API",
                    "backpressure": "Пауза сервера",
                    "retry": "Повтор запроса",
                }[event.reason]
                seconds = math.ceil(max(0.0, event.resume_at - time.monotonic()))
                self._write_line(f"{label}: ожидание около {seconds} с. Продолжение автоматическое.")
        else:
            previous = self._network_waits.pop(key, None)
            if previous is not None and not self._network_waits and event.state == "resumed":
                self._write_line("Ожидание завершено. Запросы продолжаются.")

    def _handle_chapter_progress(self, event: ChapterProgressEvent) -> None:
        if self._chapter_pbar is None:
            self._chapter_pbar = tqdm(
                total=event.total,
                desc="⏱️ Загрузка глав",
                unit="ch",
                miniters=1,
                smoothing=0.1,
            )
        
        self._chapter_pbar.n = event.current
        self._chapter_pbar.refresh()

        if event.current >= event.total:
            self._close_chapter_pbar()

    def _handle_image_progress(self, event: ImageProgressEvent) -> None:
        if self._image_pbar is None and event.total > 0:
            self._image_pbar = tqdm(
                total=event.total,
                desc="⏱️ Оптимизация изображений",
                unit="img",
                miniters=1,
                smoothing=0.1,
            )

        if self._image_pbar is not None:
            self._image_pbar.n = event.current
            self._image_pbar.refresh()

            if event.total > 0 and event.current >= event.total:
                self._close_image_pbar()

    def _write_line(self, message: str) -> None:
        if self._chapter_pbar is not None or self._image_pbar is not None:
            tqdm.write(message)
        else:
            print(message)

    def _close_chapter_pbar(self) -> None:
        if self._chapter_pbar is not None:
            self._chapter_pbar.close()
            self._chapter_pbar = None

    def _close_image_pbar(self) -> None:
        if self._image_pbar is not None:
            self._image_pbar.close()
            self._image_pbar = None

    def close(self) -> None:
        """Очистка и закрытие всех активных ресурсов (tqdm)."""
        with self._lock:
            self._close_chapter_pbar()
            self._close_image_pbar()
            self._network_waits.clear()

    def __enter__(self) -> "CLIEventSink":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
