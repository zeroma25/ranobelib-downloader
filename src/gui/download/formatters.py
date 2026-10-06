"""
Функции форматирования для процесса загрузки.
"""

from typing import Optional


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
