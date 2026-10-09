"""
Функции форматирования для процесса загрузки.
"""

import os
from typing import Optional, Sequence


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
