"""
Контроллер переключения и отображения темы оформления приложения.
"""

import logging
from typing import Optional

from PyQt6.QtWidgets import QPushButton, QStatusBar, QWidget

from ...settings import settings
from ..resources import (
    SVG_THEME_DARK,
    SVG_THEME_LIGHT,
    SVG_THEME_SYSTEM,
    get_svg_icon,
)
from ..theme import (
    get_theme_manager,
    get_theme_mode,
    set_theme_mode,
)
from ..utils import show_warning_message

logger = logging.getLogger(__name__)


def _get_set_theme_mode_fn():
    """Разрешает set_theme_mode с поддержкой патчей тестов в src.gui.main_window."""
    import sys
    shim = sys.modules.get("src.gui.main_window")
    if shim is not None and hasattr(shim, "set_theme_mode"):
        return shim.set_theme_mode
    return set_theme_mode


def _get_show_warning_message_fn():
    """Разрешает show_warning_message с поддержкой патчей тестов в src.gui.main_window."""
    import sys
    shim = sys.modules.get("src.gui.main_window")
    if shim is not None and hasattr(shim, "show_warning_message"):
        return shim.show_warning_message
    return show_warning_message


class ThemeController:
    """Контроллер управления режимами темы оформления (system, light, dark)."""

    @staticmethod
    def cycle_theme_mode(
        parent_widget: Optional[QWidget] = None,
        theme_button: Optional[QPushButton] = None,
        statusbar: Optional[QStatusBar] = None,
    ) -> None:
        """Циклическое переключение темы оформления: system -> light -> dark -> system."""
        order = ["system", "light", "dark"]
        curr = get_theme_mode()
        next_idx = (order.index(curr) + 1) % len(order) if curr in order else 0
        next_mode = order[next_idx]

        set_mode_fn = _get_set_theme_mode_fn()
        applied = set_mode_fn(next_mode)
        if not applied:
            logger.warning("Не удалось применить тему оформления: %s", next_mode)
            if statusbar:
                statusbar.showMessage("Не удалось применить тему оформления", 4000)
            ThemeController.update_theme_button_state(theme_button)
            return

        save_ok = False
        try:
            save_ok = settings.set("theme_mode", next_mode)
        except Exception as e:
            logger.error("Ошибка при сохранении настройки theme_mode: %s", e)

        if not save_ok:
            logger.warning("Тема '%s' применена, но не сохранена в настройках", next_mode)
            warn_fn = _get_show_warning_message_fn()
            warn_fn(
                parent_widget,
                "Предупреждение",
                "Тема оформления применена, но настройку не удалось сохранить на диск.",
            )

        ThemeController.update_theme_button_state(theme_button)

    @staticmethod
    def update_theme_button_state(
        theme_button: Optional[QPushButton],
        mode: Optional[str] = None,
    ) -> None:
        """Обновляет иконку, подсказку и доступное имя кнопки темы."""
        if not theme_button:
            return
        if mode is None:
            mode = get_theme_mode()

        effective = get_theme_manager().effective_theme

        if mode == "light":
            theme_button.setIcon(get_svg_icon(SVG_THEME_LIGHT))
            theme_button.setToolTip("Тема: Светлая (нажмите для переключения на Тёмную)")
            theme_button.setAccessibleName("Тема оформления: Светлая")
        elif mode == "dark":
            theme_button.setIcon(get_svg_icon(SVG_THEME_DARK))
            theme_button.setToolTip("Тема: Тёмная (нажмите для переключения на Системную)")
            theme_button.setAccessibleName("Тема оформления: Тёмная")
        else:
            theme_button.setIcon(get_svg_icon(SVG_THEME_SYSTEM))
            eff_desc = "тёмная" if effective == "dark" else "светлая"
            theme_button.setToolTip(
                f"Тема: Системная (сейчас {eff_desc}, нажмите для переключения на Светлую)"
            )
            theme_button.setAccessibleName(f"Тема оформления: Системная ({eff_desc})")
