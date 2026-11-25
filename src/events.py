"""
Модуль структурированных событий и приемников событий (EventSink) для pipeline загрузки.
"""

import logging
import math
import re
import threading
import types
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Dict, Mapping, Optional, Protocol, Sequence, Union, runtime_checkable
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)


class OperationCancelledError(Exception):
    """Исключение, выбрасываемое при отмене операции."""


def _deep_freeze(value: Any) -> Any:
    """Рекурсивно преобразует словари в MappingProxyType, а списки/множества в кортежи."""
    if isinstance(value, (dict, Mapping)):
        return types.MappingProxyType({k: _deep_freeze(v) for k, v in value.items()})
    elif isinstance(value, (list, tuple, set)):
        return tuple(_deep_freeze(x) for x in value)
    return value


def _freeze_context(context: Any) -> Mapping[str, Any]:
    """Преобразует context в полностью неизменяемую структуру."""
    if context is None:
        return types.MappingProxyType({})
    if isinstance(context, (dict, Mapping)):
        return _deep_freeze(dict(context))
    return types.MappingProxyType({})


def _sanitize_error_message(error: Union[str, Exception]) -> str:
    """Очищает строку ошибки от чувствительных URL query-параметров и токенов."""
    msg = str(error)

    def clean_url_match(match: re.Match) -> str:
        raw_url = match.group(0)
        try:
            parts = urlsplit(raw_url)
            if parts.query:
                return urlunsplit((parts.scheme, parts.netloc, parts.path, "", parts.fragment))
        except Exception:
            pass
        return raw_url

    sanitized_msg = re.sub(r"https?://[^\s\'\"\)\]\}]+", clean_url_match, msg)
    return sanitized_msg


def ensure_operation_id(operation_id: Optional[str] = None) -> str:
    """Возвращает operation_id, если он задан и не пуст, иначе генерирует уникальный ad-hoc идентификатор."""
    import secrets

    if operation_id and isinstance(operation_id, str) and operation_id.strip():
        return operation_id.strip()
    return f"op_adhoc_{secrets.token_hex(6)}"


class EventLevel(str, Enum):
    """Уровень важности события."""

    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


@dataclass(frozen=True)
class StatusEvent:
    """Информационное сообщение о смене фазы или статуса операции."""

    operation_id: str
    code: str
    message: Optional[str] = None
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class OverallProgressEvent:
    """Общий прогресс операции в процентах (0-100)."""

    operation_id: str
    percentage: int
    code: str = "progress.overall"
    message: Optional[str] = None
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        if not (0 <= self.percentage <= 100):
            raise ValueError(f"percentage ({self.percentage}) должен быть в диапазоне [0, 100]")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class ChapterProgressEvent:
    """Детальный прогресс загрузки/подготовки глав."""

    operation_id: str
    current: int
    total: int
    code: str = "progress.chapter"
    chapter_id: Optional[str] = None
    volume: str = "0"
    number: str = "0"
    name: Optional[str] = None
    elapsed: float = 0.0
    remaining: float = 0.0
    is_cached: bool = False
    context: Mapping[str, Any] = field(default_factory=dict)
    succeeded: bool = field(default=True, kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        if self.total < 0:
            raise ValueError(f"total ({self.total}) не может быть отрицательным")
        if self.current < 0:
            raise ValueError(f"current ({self.current}) не может быть отрицательным")
        if self.current > self.total:
            raise ValueError(f"current ({self.current}) не может превышать total ({self.total})")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class StageEvent:
    """Границы этапа и его результат без изменения legacy-текстового вывода."""

    operation_id: str
    stage_key: str
    state: str
    elapsed: float = 0.0
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not isinstance(self.stage_key, str) or not self.stage_key.strip():
            raise ValueError("stage_key должен быть непустой строкой")
        if self.state not in {"started", "completed", "failed", "cancelled", "skipped"}:
            raise ValueError(f"Недопустимое состояние этапа: {self.state}")
        if not math.isfinite(self.elapsed) or self.elapsed < 0:
            raise ValueError("elapsed должен быть конечным неотрицательным числом")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class FormatProgressEvent:
    """Прогресс создания книги в указанном формате."""

    operation_id: str
    format_name: str
    current: int
    total: int
    code: str = "progress.format"
    message: Optional[str] = None
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        if not self.format_name or not isinstance(self.format_name, str):
            raise ValueError("format_name должен быть непустой строкой")
        if self.total < 0:
            raise ValueError(f"total ({self.total}) не может быть отрицательным")
        if self.current < 0:
            raise ValueError(f"current ({self.current}) не может быть отрицательным")
        if self.current > self.total:
            raise ValueError(f"current ({self.current}) не может превышать total ({self.total})")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class MessageEvent:
    """Текстовое сообщение с уровнем важности и кодом."""

    operation_id: str
    code: str
    message: str
    level: EventLevel = EventLevel.INFO
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class ChapterSkippedEvent:
    """Событие пропуска или ошибки при обработке главы."""

    operation_id: str
    volume: str
    number: str
    code: str = "chapter.skipped"
    name: Optional[str] = None
    reason: str = ""
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class ImageProgressEvent:
    """Прогресс оптимизации изображений."""

    operation_id: str
    current: int
    total: int
    code: str = "progress.image"
    filename: Optional[str] = None
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        if self.total < 0:
            raise ValueError(f"total ({self.total}) не может быть отрицательным")
        if self.current < 0:
            raise ValueError(f"current ({self.current}) не может быть отрицательным")
        if self.current > self.total:
            raise ValueError(f"current ({self.current}) не может превышать total ({self.total})")
        if self.filename is not None and (not isinstance(self.filename, str) or not self.filename.strip()):
            raise ValueError("filename должен быть непустой строкой")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class ImageWarningEvent:
    """Предупреждение при обработке/скачивании/конвертации изображения."""

    operation_id: str
    code: str = "image.warning"
    reason: str = ""
    filename: Optional[str] = None
    url_sanitized: Optional[str] = None
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class FormatFailedEvent:
    """Событие сбоя генерации конкретного формата."""

    operation_id: str
    format_name: str
    error: str
    code: str = "format.failed"
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        if not self.format_name or not isinstance(self.format_name, str):
            raise ValueError("format_name должен быть непустой строкой")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class NetworkWaitEvent:
    """Ожидание одного запроса; времена заданы по time.monotonic()."""

    operation_id: str
    wait_id: str
    state: str
    reason: str
    budget: str
    started_at: float
    resume_at: float
    code: str = "network.wait"
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not isinstance(self.wait_id, str) or not self.wait_id.strip():
            raise ValueError("wait_id должен быть непустой строкой")
        if self.state not in {"waiting", "resumed", "cancelled"}:
            raise ValueError(f"Недопустимое состояние ожидания: {self.state}")
        if self.reason not in {"budget", "cooldown", "backpressure", "retry"}:
            raise ValueError(f"Недопустимая причина ожидания: {self.reason}")
        if not isinstance(self.budget, str):
            raise ValueError("budget должен быть строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        if not all(math.isfinite(value) and value >= 0 for value in (self.started_at, self.resume_at)):
            raise ValueError("Времена ожидания должны быть конечными неотрицательными числами")
        object.__setattr__(self, "context", _freeze_context(self.context))


@dataclass(frozen=True)
class NetworkRetryEvent:
    """Событие повторной попытки сетевого запроса."""

    operation_id: str
    attempt: int
    max_attempts: int
    code: str = "network.retry"
    delay: float = 0.0
    status_code: Optional[int] = None
    error: str = ""
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id.strip():
            raise ValueError("operation_id должен быть непустой строкой")
        if not self.code or not isinstance(self.code, str):
            raise ValueError("code должен быть непустой строкой")
        if self.attempt < 1:
            raise ValueError(f"attempt ({self.attempt}) должен быть >= 1")
        if self.max_attempts < 1:
            raise ValueError(f"max_attempts ({self.max_attempts}) должен быть >= 1")
        if self.delay < 0.0:
            raise ValueError(f"delay ({self.delay}) не может быть отрицательным")
        object.__setattr__(self, "error", _sanitize_error_message(self.error))
        object.__setattr__(self, "context", _freeze_context(self.context))


PipelineEvent = Union[
    StageEvent,
    StatusEvent,
    OverallProgressEvent,
    ChapterProgressEvent,
    FormatProgressEvent,
    ImageProgressEvent,
    MessageEvent,
    ChapterSkippedEvent,
    ImageWarningEvent,
    FormatFailedEvent,
    NetworkWaitEvent,
    NetworkRetryEvent,
]


@runtime_checkable
class EventSink(Protocol):
    """Интерфейс приёмника событий pipeline."""

    def emit(self, event: PipelineEvent) -> None:
        """Принять и обработать событие."""
        ...


class NullEventSink:
    """Заглушка приёмника событий (No-Op)."""

    def emit(self, event: PipelineEvent) -> None:
        pass


NULL_EVENT_SINK = NullEventSink()


class SafeEventSink:
    """Обертка, изолирующая исключения внутри целевого EventSink."""

    def __init__(
        self,
        target: Optional[Union[EventSink, Callable[[PipelineEvent], None]]] = None,
        custom_logger: Optional[logging.Logger] = None,
    ) -> None:
        self._lock = threading.RLock()
        if target is None:
            self._target: EventSink = NULL_EVENT_SINK
        elif isinstance(target, SafeEventSink):
            self._target = target._target
            self._lock = target._lock
        elif hasattr(target, "emit") and callable(target.emit):
            self._target = target
        elif callable(target):
            class _CallableSink:
                def __init__(self, fn: Callable[[PipelineEvent], None]) -> None:
                    self._fn = fn

                def emit(self, ev: PipelineEvent) -> None:
                    self._fn(ev)

            self._target = _CallableSink(target)
        else:
            self._target = NULL_EVENT_SINK

        self._logger: logging.Logger = custom_logger if custom_logger is not None else logger

    def emit(self, event: PipelineEvent) -> None:
        with self._lock:
            try:
                self._target.emit(event)
            except Exception as exc:
                self._logger.exception("Исключение в EventSink (%s): %s", type(self._target).__name__, exc)


class CompositeEventSink:
    """Композитный EventSink, передающий событие списку приемников."""

    def __init__(
        self,
        sinks: Sequence[Union[EventSink, Callable[[PipelineEvent], None]]],
        custom_logger: Optional[logging.Logger] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._sinks = tuple(SafeEventSink(s, custom_logger=custom_logger) for s in sinks)

    def emit(self, event: PipelineEvent) -> None:
        with self._lock:
            for sink in self._sinks:
                sink.emit(event)


class ContextEventSink:
    """Контекст одного вызова, безопасный для параллельных запросов."""

    def __init__(self, target: EventSink, context: Mapping[str, Any]) -> None:
        self._target = SafeEventSink(target)
        self._context = _freeze_context(context)

    def emit(self, event: PipelineEvent) -> None:
        self._target.emit(replace(event, context={**self._context, **event.context}))


class CallbackEventSink:
    """Адаптер для обеспечения обратной совместимости со старыми функциями обратного вызова."""

    def __init__(
        self,
        on_status: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[str, int], None]] = None,
        on_chapter_progress: Optional[Callable[[int, int, Dict[str, Any], float, float], None]] = None,
        on_format_progress: Optional[Callable[[str, int, int], None]] = None,
        on_warning: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        on_image_progress: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        self._on_status = on_status
        self._on_progress = on_progress
        self._on_chapter_progress = on_chapter_progress
        self._on_format_progress = on_format_progress
        self._on_warning = on_warning
        self._on_error = on_error
        self._on_image_progress = on_image_progress

    def emit(self, event: PipelineEvent) -> None:
        try:
            if isinstance(event, StageEvent):
                return

            if isinstance(event, StatusEvent):
                if event.code == "file.created" and not event.message:
                    return
                msg = event.message or event.code
                if self._on_status:
                    self._on_status(msg)

            elif isinstance(event, OverallProgressEvent):
                msg = event.message or f"{event.percentage}%"
                if self._on_progress:
                    self._on_progress(msg, event.percentage)

            elif isinstance(event, ChapterProgressEvent):
                if self._on_chapter_progress:
                    prep = {
                        "id": event.chapter_id,
                        "volume": event.volume,
                        "number": event.number,
                        "name": event.name,
                        "is_cached": event.is_cached,
                    }
                    self._on_chapter_progress(
                        event.current, event.total, prep, event.elapsed, event.remaining
                    )

            elif isinstance(event, FormatProgressEvent):
                if self._on_format_progress:
                    self._on_format_progress(event.format_name, event.current, event.total)

            elif isinstance(event, ImageProgressEvent):
                if self._on_image_progress:
                    self._on_image_progress(event.current, event.total)
                elif self._on_progress:
                    pct = int((event.current / event.total) * 100) if event.total > 0 else 0
                    self._on_progress(f"Оптимизация изображений: {event.current}/{event.total}", pct)

            elif isinstance(event, MessageEvent):
                if event.level == EventLevel.ERROR and self._on_error:
                    self._on_error(event.message)
                elif event.level == EventLevel.WARNING and self._on_warning:
                    self._on_warning(event.message)
                elif self._on_status:
                    self._on_status(event.message)

            elif isinstance(event, ChapterSkippedEvent):
                msg = f"⚠️ Глава {event.number} пропущена: {event.reason}" if event.reason else f"⚠️ Глава {event.number} пропущена"
                if self._on_warning:
                    self._on_warning(msg)
                elif self._on_status:
                    self._on_status(msg)

            elif isinstance(event, ImageWarningEvent):
                msg = f"⚠️ {event.reason}"
                if self._on_warning:
                    self._on_warning(msg)
                elif self._on_status:
                    self._on_status(msg)

            elif isinstance(event, FormatFailedEvent):
                msg = f"❌ Ошибка при создании {event.format_name}: {event.error}"
                if self._on_error:
                    self._on_error(msg)
                elif self._on_status:
                    self._on_status(msg)

            elif isinstance(event, NetworkRetryEvent):
                error_type = f"Ошибка HTTP {event.status_code}" if event.status_code else "Ошибка соединения"
                delay_str = f" через {event.delay:.1f} сек..." if event.delay > 0 else "..."
                msg = f"⚠️ {error_type}: {event.error}. Попытка {event.attempt}/{event.max_attempts}{delay_str}"
                if self._on_warning:
                    self._on_warning(msg)
                elif self._on_status:
                    self._on_status(msg)

        except Exception:
            pass
