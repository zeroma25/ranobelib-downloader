"""
Обратно-совместимый модуль главного окна приложения RanobeLIB.

Реэкспортирует компоненты из пакета src.gui.main для сохранения стабильности внешнего API
и тестовой совместимости.
"""

from PyQt6.QtWidgets import QFileDialog

from .download_dialog import DownloadDialog
from .main import (
    MainWindow,
    NovelInfoWorker,
    NovelLoaderController,
    SettingsPersistence,
    ThemeController,
)
from .theme import set_theme_mode
from .utils import show_error_message, show_warning_message
from .widgets import ElidedLabel, UrlLineEdit

__all__ = [
    "MainWindow",
    "NovelInfoWorker",
    "NovelLoaderController",
    "SettingsPersistence",
    "ThemeController",
    "DownloadDialog",
    "QFileDialog",
    "UrlLineEdit",
    "ElidedLabel",
    "set_theme_mode",
    "show_warning_message",
    "show_error_message",
]