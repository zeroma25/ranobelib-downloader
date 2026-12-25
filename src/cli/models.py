"""
Модели данных для CLI.
"""

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, Optional, Tuple


class OutputMode(Enum):
    """Режим сохранения книги в CLI."""

    CACHE_ONLY = auto()
    FORMATS = auto()


@dataclass(frozen=True)
class OutputSelection:
    """Результат выбора форматов сохранения книги в CLI."""

    mode: OutputMode
    creators: Tuple[Any, ...] = ()

    def __post_init__(self) -> None:
        if self.mode == OutputMode.CACHE_ONLY and self.creators:
            raise ValueError("В режиме CACHE_ONLY кортеж создателей должен быть пустым.")
        if self.mode == OutputMode.FORMATS and not self.creators:
            raise ValueError("В режиме FORMATS должен быть выбран хотя бы один формат.")


@dataclass(frozen=True)
class SettingsChanges:
    """Собранные изменения настроек пользователя."""

    bool_settings: Dict[str, bool] = field(default_factory=dict)
    clear_cache: bool = False
    save_directory: Optional[str] = None
    chapter_download_threads: Optional[int] = None
    image_optimization_mode: Optional[str] = None
    image_max_dimension: Optional[int] = None
    image_jpeg_quality: Optional[int] = None
    image_convert_png_to_jpeg: Optional[bool] = None
