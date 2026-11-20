"""
Учёт событий GUI до доставки в Qt, без зависимости логики от виджетов.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Callable, Mapping, Optional, Sequence

from ...events import (
    ChapterProgressEvent, ChapterSkippedEvent, EventLevel, FormatFailedEvent,
    ImageWarningEvent, MessageEvent, NetworkRetryEvent, PipelineEvent, StageEvent, StatusEvent,
)

if TYPE_CHECKING:
    from ...download_service import DownloadResult

logger = logging.getLogger(__name__)


def _local_now() -> datetime:
    return datetime.now().astimezone()


@dataclass(frozen=True)
class LogRecord:
    timestamp: datetime
    event: PipelineEvent
    size_bytes: Optional[int] = None
    elapsed: Optional[float] = None
    warnings: int = 0


@dataclass(frozen=True)
class DownloadLogSummary:
    completed_at: datetime
    elapsed: float
    outcome: str
    chapters_total: int = 0
    chapters_cached: int = 0
    chapters_network: int = 0
    chapter_errors: int = 0
    formats: tuple[str, ...] = ()
    completed_formats: tuple[str, ...] = ()
    format_errors: Mapping[str, str] = field(default_factory=dict)
    created_files: tuple[str, ...] = ()
    warnings: int = 0
    retries: int = 0
    fatal_error: str = ""
    stages: tuple[StageEvent, ...] = ()
    file_sizes: Mapping[str, Optional[int]] = field(default_factory=dict, kw_only=True)
    image_optimization: Optional[LogRecord] = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "format_errors", MappingProxyType(dict(self.format_errors)))
        object.__setattr__(self, "file_sizes", MappingProxyType(dict(self.file_sizes)))
        for name in ("formats", "completed_formats", "created_files", "stages"):
            object.__setattr__(self, name, tuple(getattr(self, name)))

    @property
    def chapters_succeeded(self) -> int:
        return self.chapters_cached + self.chapters_network

    @property
    def chapters_remaining(self) -> int:
        return max(0, self.chapters_total - self.chapters_succeeded - self.chapter_errors)

    @property
    def formats_remaining(self) -> int:
        return max(0, len(self.formats) - len(self.completed_formats) - len(self.format_errors))


class DownloadLogSink:
    """Коллектор видит события даже при отбрасывании отменённых GUI-сигналов."""

    def __init__(
        self, on_record: Callable[[LogRecord], None], *, total: int = 0,
        formats: Sequence[str] = (), clock: Callable[[], datetime] = _local_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._on_record = on_record
        self._clock = clock
        self._monotonic = monotonic
        self._started_at = monotonic()
        self._lock = threading.RLock()
        self.total = total
        self.formats = tuple(dict.fromkeys(formats))
        self.cached = 0
        self.network = 0
        self.chapter_errors = 0
        self.warnings = 0
        self.retries = 0
        self._has_error_messages = False
        self._chapter_positions: set[tuple[str, object]] = set()
        self._files: dict[str, None] = {}
        self._file_sizes: dict[str, Optional[int]] = {}
        self._completed_formats: set[str] = set()
        self._format_errors: dict[str, str] = {}
        self._stages: dict[str, StageEvent] = {}
        self._stage_warning_start: dict[str, int] = {}
        self._image_optimization: Optional[LogRecord] = None
        self.summary: Optional[DownloadLogSummary] = None

    def configure(self, total: int, formats: Sequence[str]) -> None:
        with self._lock:
            self.total = total
            self.formats = tuple(dict.fromkeys(formats))

    def emit(self, event: PipelineEvent) -> None:
        with self._lock:
            if self.summary is not None:
                return
            timestamp = self._clock()
            size_bytes = None
            elapsed = None
            stage_warnings = 0
            if isinstance(event, StageEvent):
                self._stages[event.stage_key] = event
                if event.state == "started":
                    self._stage_warning_start[event.stage_key] = self.warnings
                else:
                    stage_warnings = self.warnings - self._stage_warning_start.get(event.stage_key, self.warnings)
                if event.stage_key == "chapters":
                    self.total = int(event.context.get("total", self.total))
                    if event.state != "started":
                        self.cached = int(event.context.get("cached", self.cached))
                        self.network = int(event.context.get("network", self.network))
                        self.chapter_errors = int(event.context.get("errors", self.chapter_errors))
                elif event.stage_key.startswith("format:"):
                    fmt = event.stage_key.removeprefix("format:")
                    if event.state == "completed":
                        self._completed_formats.add(fmt)
                    elif event.state == "failed":
                        self._format_errors[fmt] = str(event.context.get("error", ""))
                    for path in event.context.get("paths", ()):
                        self._files[str(path)] = None

            elif isinstance(event, ChapterProgressEvent):
                self.total = event.total
                position = (event.operation_id, event.current)
                if not event.succeeded or event.current == 0 or position in self._chapter_positions:
                    return
                self._chapter_positions.add(position)
                if event.is_cached:
                    self.cached += 1
                else:
                    self.network += 1

            elif isinstance(event, ChapterSkippedEvent):
                position = (
                    event.operation_id,
                    event.context.get("current") or (event.volume, event.number, event.context.get("branch_id")),
                )
                if position in self._chapter_positions:
                    return
                self._chapter_positions.add(position)
                self.chapter_errors += 1
                self.total = int(event.context.get("total", self.total))

            elif isinstance(event, NetworkRetryEvent):
                self.retries += 1

            elif isinstance(event, ImageWarningEvent):
                self.warnings += 1

            elif isinstance(event, MessageEvent):
                if event.code == "chapters.failed_summary":
                    return
                if event.code == "images.optimization_summary" and self._image_optimization is not None:
                    return
                if event.level == EventLevel.WARNING:
                    self.warnings += 1
                elif event.level == EventLevel.ERROR:
                    self._has_error_messages = True

            elif isinstance(event, FormatFailedEvent):
                fmt = str(event.context.get("format_id", event.format_name))
                self._format_errors[fmt] = event.error
                self._completed_formats.discard(fmt)
                stage = self._stages.get(f"format:{fmt}")
                elapsed = stage.elapsed if stage and stage.state != "started" else None
                for path in event.context.get("paths", ()):
                    self._files[str(path)] = None

            elif isinstance(event, StatusEvent):
                if event.code == "file.created":
                    path = str(event.context.get("filename", ""))
                    if not path or path in self._files:
                        return
                    self._files[path] = None
                    try:
                        size_bytes = os.path.getsize(path)
                    except OSError:
                        pass
                    self._file_sizes[path] = size_bytes
                elif event.code == "format.created":
                    fmt = str(event.context.get("format_id", event.context.get("format", "")))
                    self._completed_formats.add(fmt)
                    for path in event.context.get("paths", ()):
                        self._files[str(path)] = None
                    return
                elif event.code != "download.started" and event.code != "cache.completed":
                    return
            else:
                return

            record = LogRecord(timestamp, event, size_bytes, elapsed, stage_warnings)
            if isinstance(event, MessageEvent) and event.code == "images.optimization_summary":
                self._image_optimization = record
            try:
                self._on_record(record)
            except Exception:
                logger.exception("Не удалось передать запись журнала GUI")

    def finish(
        self, *, result: Optional[DownloadResult] = None, cancelled: bool = False, fatal_error: str = "",
    ) -> DownloadLogSummary:
        with self._lock:
            if self.summary is not None:
                return self.summary
            if result is not None:
                cancelled = result.cancelled
                self._files = dict.fromkeys(result.created_files)
                self._format_errors = dict(result.format_errors)
                self._completed_formats = set(result.completed_formats).difference(self._format_errors)
            if cancelled:
                outcome = "cancelled"
            elif fatal_error or self.chapter_errors or self._format_errors or self._has_error_messages:
                outcome = "failed"
            elif self.warnings:
                outcome = "warnings"
            else:
                outcome = "success"
            self.summary = DownloadLogSummary(
                completed_at=self._clock(), elapsed=max(0.0, self._monotonic() - self._started_at),
                outcome=outcome, chapters_total=self.total, chapters_cached=self.cached,
                chapters_network=self.network, chapter_errors=self.chapter_errors,
                formats=self.formats,
                completed_formats=tuple(fmt for fmt in self.formats if fmt in self._completed_formats),
                format_errors=self._format_errors, created_files=tuple(self._files),
                warnings=self.warnings, retries=self.retries, fatal_error=fatal_error,
                stages=tuple(self._stages.values()),
                file_sizes={path: self._file_sizes.get(path) for path in self._files},
                image_optimization=self._image_optimization,
            )
            return self.summary
