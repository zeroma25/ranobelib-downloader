"""
Вспомогательные функции для GUI
"""

import os
from functools import lru_cache
from typing import Any, Optional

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


def show_warning_message(parent: Optional[QWidget], title: str, message: str) -> None:
    """Показывает диалоговое окно с предупреждением."""
    QMessageBox.warning(parent, title, message)


def show_info_message(parent: Optional[QWidget], title: str, message: str) -> None:
    """Показывает информационное диалоговое окно."""
    QMessageBox.information(parent, title, message)


def ask_confirmation(
    parent: Optional[QWidget],
    title: str,
    message: str,
    default_no: bool = True,
) -> bool:
    """Показывает диалоговое окно с вопросом (Да/Нет). Возвращает True при ответе Да."""
    default_button = (
        QMessageBox.StandardButton.No
        if default_no
        else QMessageBox.StandardButton.Yes
    )
    reply = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        default_button,
    )
    return reply == QMessageBox.StandardButton.Yes


def repolish(widget: Optional[QWidget]) -> None:
    """Безопасный пересчёт и повторное применение стилей к виджету."""
    if widget is not None:
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()


def set_widget_property(widget: QWidget, prop_name: str, value: Any) -> None:
    """Устанавливает динамическое свойство виджета и выполняет безопасный пересчет стилей."""
    prop_val = "true" if value is True else ("false" if value is False else str(value))
    if widget.property(prop_name) != prop_val:
        widget.setProperty(prop_name, prop_val)
        repolish(widget)

 