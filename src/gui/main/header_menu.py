"""
Меню в шапке приложения.
"""

from typing import Optional

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QAction, QCursor, QHideEvent, QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QPushButton, QWidget

from ..floating import FloatingMenu
from ..resources import get_svg_icon
from ..utils import repolish, set_widget_property
from .theme_controller import ThemeController


class HeaderMenu(FloatingMenu):
    """Переиспользуемое меню темы и информации о приложении."""

    def __init__(self, button: QPushButton, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._button = button
        self._theme_press = Qt.MouseButton.NoButton
        self.setObjectName("headerMenu")
        self.setToolTipsVisible(True)

        self.theme_action = QAction(self)
        self.theme_action.setIconVisibleInMenu(True)
        self.addAction(self.theme_action)
        self.addSeparator()
        self.about_action = QAction("О программе", self)
        self.addAction(self.about_action)
        self.refresh_theme()

    def refresh_theme(self, mode: Optional[str] = None) -> None:
        """Обновляет существующее действие, не меняя активный пункт меню."""
        svg, label, tooltip = ThemeController.describe_theme_mode(mode)
        self.theme_action.setIcon(get_svg_icon(svg))
        self.theme_action.setText(f"Тема: {label}")
        self.theme_action.setToolTip(tooltip)

    def show_menu(self) -> None:
        """Показывает меню под правым краем кнопки без вложенного event loop."""
        if self.isVisible():
            self.close()
            return

        self.refresh_theme()
        self.ensurePolished()
        self.setMinimumWidth(0)
        menu_width = 0
        for mode in ("system", "light", "dark"):
            _, label, _ = ThemeController.describe_theme_mode(mode)
            self.theme_action.setText(f"Тема: {label}")
            menu_width = max(menu_width, self.sizeHint().width())
        self.refresh_theme()
        self.setMinimumWidth(menu_width)

        origin = self._button.mapToGlobal(QPoint(0, 0))
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, False)
        set_widget_property(self._button, "menuOpen", True)
        pad = self.SHADOW_PADDING
        self.popup(QPoint(
            origin.x() + self._button.width() - menu_width + pad,
            origin.y() + self._button.height() + 3 - pad,
        ))
        self.setActiveAction(self.theme_action)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._theme_press = Qt.MouseButton.NoButton
        pos = event.position().toPoint()
        button_pos = self._button.mapFromGlobal(event.globalPosition().toPoint())
        if not self.rect().contains(pos) and self._button.rect().contains(button_pos):
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
            self.close()
            event.accept()
            return

        if self.actionAt(pos) is self.theme_action:
            if self.theme_action.isEnabled():
                self._theme_press = event.button()
                self.setActiveAction(self.theme_action)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pressed = self._theme_press
        self._theme_press = Qt.MouseButton.NoButton
        over_theme = self.actionAt(event.position().toPoint()) is self.theme_action
        if pressed != Qt.MouseButton.NoButton or over_theme:
            if (
                pressed == Qt.MouseButton.LeftButton
                and event.button() == Qt.MouseButton.LeftButton
                and over_theme
                and self.theme_action.isEnabled()
                and self.theme_action.isVisible()
            ):
                self.theme_action.trigger()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (
            self.activeAction() is self.theme_action
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
        ):
            if (
                not event.isAutoRepeat()
                and event.modifiers() in (
                    Qt.KeyboardModifier.NoModifier,
                    Qt.KeyboardModifier.KeypadModifier,
                )
                and self.theme_action.isEnabled()
                and self.theme_action.isVisible()
            ):
                self.theme_action.trigger()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        self._theme_press = Qt.MouseButton.NoButton
        super().hideEvent(event)
        self._reconcile_button_hover()

    def _reconcile_button_hover(self) -> None:
        """Приводит подсветку кнопки в покой после закрытия меню."""
        cursor_over_button = self._button.rect().contains(
            self._button.mapFromGlobal(QCursor.pos())
        )
        if not cursor_over_button:
            self._button.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
        set_widget_property(self._button, "menuOpen", False)
        repolish(self._button)
