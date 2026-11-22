"""
Контроллер переключения и отображения темы оформления приложения.
"""

import logging
from typing import Optional

from PyQt6.QtWidgets import QStatusBar, QWidget

from ..gui_state import get_gui_state
from ..resources import (
    SVG_THEME_DARK,
    SVG_THEME_LIGHT,
    SVG_THEME_SYSTEM,
)
from ..theme import (
    get_theme_manager,
    get_theme_mode,
    set_theme_mode,
)
from ..utils import show_warning_message

logger = logging.getLogger(__name__)


class ThemeController:
    """Контроллер управления режимами темы оформления (system, light, dark)."""

    @staticmethod
    def cycle_theme_mode(
        parent_widget: Optional[QWidget] = None,
        statusbar: Optional[QStatusBar] = None,
    ) -> None:
        """Циклическое переключение темы оформления: system -> light -> dark -> system."""
        order = ["system", "light", "dark"]
        curr = get_theme_mode()
        next_idx = (order.index(curr) + 1) % len(order) if curr in order else 0
        next_mode = order[next_idx]

        applied = set_theme_mode(next_mode)
        if not applied:
            logger.warning("Не удалось применить тему оформления: %s", next_mode)
            if statusbar:
                statusbar.showMessage("Не удалось применить тему оформления", 4000)
            return

        save_ok = False
        try:
            gui_state = get_gui_state()
            gui_state.update_section("appearance", {"theme_mode": next_mode})
            save_ok = gui_state.save()
        except Exception as e:
            logger.error("Ошибка при сохранении настройки theme_mode: %s", e)

        if not save_ok:
            logger.warning("Тема '%s' применена, но не сохранена в настройках", next_mode)
            show_warning_message(
                parent_widget,
                "Предупреждение",
                "Тема оформления применена, но настройку не удалось сохранить на диск.",
            )

    @staticmethod
    def describe_theme_mode(mode: Optional[str] = None) -> tuple[str, str, str]:
        """Возвращает исходный SVG, краткую подпись режима и подсказку темы."""
        if mode is None:
            mode = get_theme_mode()

        if mode == "light":
            return (
                SVG_THEME_LIGHT,
                "Светлая",
                "Тема: Светлая (нажмите для переключения на Тёмную)",
            )
        if mode == "dark":
            return (
                SVG_THEME_DARK,
                "Тёмная",
                "Тема: Тёмная (нажмите для переключения на Системную)",
            )

        effective = get_theme_manager().effective_theme
        eff_desc = "тёмная" if effective == "dark" else "светлая"
        return (
            SVG_THEME_SYSTEM,
            "Системная",
            f"Тема: Системная (сейчас {eff_desc}, нажмите для переключения на Светлую)",
        )
