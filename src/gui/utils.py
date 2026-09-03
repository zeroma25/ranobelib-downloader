"""
Вспомогательные функции для GUI
"""

import os
from functools import lru_cache
from typing import Optional

from PyQt6.QtWidgets import QMessageBox, QWidget


@lru_cache(maxsize=1)
def load_stylesheet() -> Optional[str]:
    """Загружает CSS стили для приложения (с кэшированием в памяти)."""
    style_path = os.path.join(os.path.dirname(__file__), "styles", "style.css")
    if os.path.exists(style_path):
        with open(style_path, "r", encoding="utf-8") as f:
            return f.read()
    return None


def show_error_message(parent: Optional[QWidget], title: str, message: str) -> None:
    """Показывает диалоговое окно с сообщением об ошибке"""
    QMessageBox.critical(parent, title, message)
 