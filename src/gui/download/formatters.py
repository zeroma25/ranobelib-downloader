"""
Функции форматирования для процесса загрузки.
"""

import os
import re
import unicodedata
from datetime import datetime
from typing import Optional, Sequence
from urllib.parse import urlsplit, urlunsplit

from ...events import (
    ChapterProgressEvent, ChapterSkippedEvent, EventLevel, FormatFailedEvent,
    ImageWarningEvent, MessageEvent, NetworkRetryEvent, StageEvent, StatusEvent,
)
from .log_pipeline import DownloadLogSummary, LogRecord


def format_file_size(size_bytes: Optional[int]) -> str:
    """Форматирование размера файла в человекопонятный вид."""
    if size_bytes is None:
        return ""
    if size_bytes < 1024:
        return f"{size_bytes} Б"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} КБ"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} МБ"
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


def format_files_count(count: int) -> str:
    """Форматирование количества файлов с правильным русским склонением."""
    rem100 = count % 100
    if 11 <= rem100 <= 14:
        return f"{count} файлов"
    rem10 = count % 10
    if rem10 == 1:
        return f"{count} файл"
    if 2 <= rem10 <= 4:
        return f"{count} файла"
    return f"{count} файлов"


def format_multi_files_tooltip(paths: Sequence[str], max_files: int = 15) -> str:
    """Форматирование многострочной подсказки со списком созданных файлов и каталогом."""
    if not paths:
        return ""
    first_path = paths[0]
    first_dir = os.path.dirname(os.path.abspath(first_path)) if first_path else ""

    lines = []
    if first_dir:
        lines.append(first_dir)

    for p in paths[:max_files]:
        lines.append(f"• {os.path.basename(p)}")

    if len(paths) > max_files:
        remaining = len(paths) - max_files
        lines.append(f"• ... и ещё {format_files_count(remaining)}")

    return "\n".join(lines)


def _one_line(value: object) -> str:
    text = "" if value is None else str(value)
    bidi_controls = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    return "".join(
        " " if char in "\r\n\t" or unicodedata.category(char) in {"Zl", "Zp"}
        else "" if unicodedata.category(char) == "Cc" or char in bidi_controls
        else char
        for char in text
    ).strip()


def sanitize_log_diagnostic(value: object) -> str:
    """Редактирует только диагностику, не названия глав и реальные пути файлов."""
    text = "" if value is None else str(value)

    def clean_url(match: re.Match) -> str:
        try:
            parts = urlsplit(match.group(0))
            return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))
        except ValueError:
            return "[URL скрыт]"

    text = re.sub(r"https?://[^\s\'\"<>\)\]\}]+", clean_url, text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/-]+=*", lambda match: f"{match.group(1)} [скрыто]",
        text, flags=re.IGNORECASE,
    )
    text = re.sub(r"\b(?:set-cookie|cookie)[\"']?\s*[:=]\s*[^\r\n]+", "Cookie: [скрыто]", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(access[_-]?token|refresh[_-]?token|auth[_-]?token|session[_-]?id|token|authorization|password|passwd|pass|secret|api[_-]?key|client_secret)"
        r"\b[\"']?\s*[:=]\s*(?:(?:Bearer|Basic)\s+[^\s,;]+|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;]+)",
        lambda match: f"{match.group(1)}=[скрыто]", text, flags=re.IGNORECASE,
    )
    return _one_line(text)


def format_log_line(timestamp: datetime, tag: str, message: object) -> str:
    return f"{timestamp:%H:%M:%S} {f'[{tag}]':<8} {_one_line(message)}"


def _chapter_title(volume: object, number: object, name: object = None) -> str:
    volume, number = _one_line(volume), _one_line(number) or "?"
    name = _one_line(name)
    title = f"Том {volume}, глава {number}" if volume and volume != "0" else f"Глава {number}"
    if name:
        title += f" - {name}"
    return title


def _chapter_position(current: int, total: int) -> str:
    width = max(1, len(str(total)))
    return f"{current:0{width}d}/{total:0{width}d}"


def format_log_record(record: LogRecord) -> list[str]:
    """GUI-шаблоны не используют служебные эмодзи legacy-сообщений."""
    event = record.event
    tag, message = "ИНФО", ""
    if isinstance(event, ChapterProgressEvent):
        if not event.succeeded or event.current == 0:
            return []
        tag = "КЭШ" if event.is_cached else "СЕТЬ"
        title = _chapter_title(event.volume, event.number, event.name)
        message = f"{_chapter_position(event.current, event.total)} · {title}"
    elif isinstance(event, ChapterSkippedEvent):
        tag = "ОШИБКА"
        title = _chapter_title(event.volume, event.number, event.name)
        current, total = event.context.get("current"), event.context.get("total")
        if current is not None and total is not None:
            title = f"{_chapter_position(current, total)} · {title}"
        reason = sanitize_log_diagnostic(event.reason) or "Не удалось подготовить главу"
        message = f"{title} · {reason}"
    elif isinstance(event, NetworkRetryEvent):
        tag = "ПОВТОР"
        context = event.context
        kind = context.get("resource_kind")
        if kind == "chapter":
            target = _chapter_title(context.get("volume"), context.get("number"))
        elif kind == "cover_metadata":
            target = "Метаданные обложки"
        elif kind == "cover":
            target = "Обложка"
        elif kind == "image":
            resource = context.get("filename") or context.get("url_sanitized") or ""
            resource = str(resource).removeprefix("://")
            target = f"Изображение: {sanitize_log_diagnostic(resource)}" if resource else "Изображение"
        else:
            target = "Сетевой запрос"
        reason = f"HTTP {event.status_code}" if event.status_code else "Ошибка соединения"
        if not event.status_code and event.error:
            reason += f": {sanitize_log_diagnostic(event.error)}"
        message = f"{target} · {reason} · следующая попытка {event.attempt}/{event.max_attempts}"
        if event.delay > 0:
            delay = f"{event.delay:.1f}".replace(".", ",")
            message += f" через {delay} с"
    elif isinstance(event, ImageWarningEvent):
        tag, message = "ПРЕД", sanitize_log_diagnostic(event.reason)
    elif isinstance(event, MessageEvent):
        if event.code == "chapters.failed_summary":
            return []
        tag = {EventLevel.WARNING: "ПРЕД", EventLevel.ERROR: "ОШИБКА"}.get(event.level, "ИНФО")
        message = sanitize_log_diagnostic({
            "volumes.from_selection": "Количество томов посчитано по выбранным главам",
        }.get(event.code, event.message))
    elif isinstance(event, FormatFailedEvent):
        tag = "ОШИБКА"
        count = len(set(event.context.get("paths", ())))
        state = "не завершён" if count else "не создан"
        message = f"{_one_line(event.format_name)} {state}: {sanitize_log_diagnostic(event.error)}"
        if count:
            message += f" · создано файлов: {count}"
        if record.elapsed is not None:
            message += f" · время: {format_duration(record.elapsed)}"
    elif isinstance(event, StageEvent):
        key, state = event.stage_key, event.state
        fmt = key.removeprefix("format:") if key.startswith("format:") else ""
        if state == "started":
            message = {
                "prepare": "Подготовка к загрузке...", "chapters": "Подготовка глав...",
                "images": "Оптимизация изображений...",
            }.get(key, f"Создание {_one_line(fmt)}..." if fmt else "")
        elif state == "skipped" and key == "images":
            message = "Оптимизация изображений пропущена: нет изображений для обработки"
        elif state == "completed":
            if fmt:
                count = len(set(event.context.get("paths", ())))
                message = f"{_one_line(fmt)} создан · файлов: {count}"
            elif key == "chapters" and event.context.get("reused_prepared"):
                tag = "КЭШ"
                message = f"Повторно использован подготовленный набор · глав: {event.context.get('total', 0)}"
            elif key == "images":
                if record.warnings:
                    tag, message = "ПРЕД", "Оптимизация изображений завершена с предупреждениями"
                else:
                    message = "Оптимизация изображений завершена"
            else:
                message = {"prepare": "Подготовка завершена", "chapters": "Главы подготовлены"}.get(key, "")
            if message:
                message += f" · время: {format_duration(event.elapsed)}"
    elif isinstance(event, StatusEvent):
        if event.code == "file.created":
            tag, message = "ФАЙЛ", _one_line(event.context.get("filename", ""))
            if record.size_bytes is not None:
                message += f" · {format_file_size(record.size_bytes).replace('.', ',')}"
        elif event.code == "cache.completed":
            message = "Главы успешно сохранены в кэш"
        elif event.code == "download.started":
            context = event.context
            title = _one_line(context.get("novel_title"))
            first = f"Новелла: {title}"
            formats = ", ".join(_one_line(fmt) for fmt in context.get("formats", ())) or "только кэш"
            second = f"Выбрано глав: {context.get('total', 0)} · форматы: {formats}"
            return [format_log_line(record.timestamp, tag, first), format_log_line(record.timestamp, tag, second)]
    return [format_log_line(record.timestamp, tag, message)] if message else []


def format_log_summary(summary: DownloadLogSummary) -> list[str]:
    lines = []
    timestamp = summary.completed_at
    if summary.fatal_error:
        prefix = "Ошибка при отмене" if summary.outcome == "cancelled" else "Фатальная ошибка"
        lines.append(format_log_line(timestamp, "ОШИБКА", f"{prefix}: {sanitize_log_diagnostic(summary.fatal_error)}"))
    lines.append(format_log_line(
        timestamp, "ИТОГ",
        f"Главы: {summary.chapters_succeeded}/{summary.chapters_total} успешно"
        f" · кэш: {summary.chapters_cached} · сеть: {summary.chapters_network}"
        f" · ошибок: {summary.chapter_errors} · не обработано: {summary.chapters_remaining}",
    ))
    if summary.formats:
        lines.append(format_log_line(
            timestamp, "ИТОГ",
            f"Форматы: {len(summary.completed_formats)}/{len(summary.formats)} успешно"
            f" · файлов: {len(summary.created_files)} · ошибок: {len(summary.format_errors)}"
            f" · не завершено: {summary.formats_remaining}",
        ))
    lines.append(format_log_line(
        timestamp, "ИТОГ", f"Предупреждений: {summary.warnings} · повторных запросов: {summary.retries}",
    ))
    tag, message = {
        "success": ("ГОТОВО", "Завершено успешно"),
        "warnings": ("ПРЕД", "Завершено с предупреждениями"),
        "failed": ("ОШИБКА", "Прервано из-за ошибки" if summary.fatal_error else "Завершено с ошибками"),
        "cancelled": ("ОТМЕНА", "Отменено пользователем"),
    }[summary.outcome]
    lines.append(format_log_line(timestamp, tag, f"{message} · время: {format_duration(summary.elapsed)}"))
    return lines
