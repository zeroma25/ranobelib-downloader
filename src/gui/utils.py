"""
Вспомогательные функции для GUI
"""

import logging
import os
import subprocess
import sys
from typing import Any, Optional

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QMessageBox, QWidget

from .theme import DARK_TOKENS, get_current_tokens, get_rendered_stylesheet

logger = logging.getLogger(__name__)


def load_stylesheet() -> Optional[str]:
    """Загружает CSS стили для приложения с учетом активной темы."""
    try:
        return get_rendered_stylesheet(get_current_tokens())
    except Exception as e:
        logger.warning("Ошибка загрузки стилей темы: %s", e)
        try:
            return get_rendered_stylesheet(DARK_TOKENS)
        except Exception:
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


def open_path(path: str) -> bool:
    """Открытие файла или директории дефолтным системным приложением."""
    if not path or not os.path.exists(path):
        return False
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(path))))


def reveal_in_file_manager(file_path: str, fallback_dir: Optional[str] = None) -> bool:
    """Открытие папки с выделением конкретного файла в файловом менеджере."""
    if not file_path:
        return open_path(fallback_dir) if fallback_dir else False

    abs_path = os.path.abspath(file_path)
    if os.path.exists(abs_path):
        if sys.platform == "win32":
            try:
                norm_path = os.path.normpath(abs_path)
                subprocess.Popen(f'explorer /select,"{norm_path}"')
                return True
            except Exception:
                pass
        elif sys.platform == "darwin":
            try:
                subprocess.Popen(["open", "-R", abs_path])
                return True
            except Exception:
                pass
        else:
            try:
                uri = QUrl.fromLocalFile(abs_path).toString()
                res = subprocess.run(
                    [
                        "dbus-send",
                        "--session",
                        "--dest=org.freedesktop.FileManager1",
                        "--type=method_call",
                        "/org/freedesktop/FileManager1",
                        "org.freedesktop.FileManager1.ShowItems",
                        f"array:string:{uri}",
                        'string:""',
                    ],
                    capture_output=True,
                    timeout=1,
                )
                if res.returncode == 0:
                    return True
            except Exception:
                pass

    folder = os.path.dirname(abs_path)
    if open_path(folder):
        return True
    if fallback_dir:
        return open_path(fallback_dir)
    return False
