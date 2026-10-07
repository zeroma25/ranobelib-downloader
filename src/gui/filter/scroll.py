"""
Компоненты области прокрутки и плавающих кнопок навигации для чипов.
"""

from typing import Optional

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QApplication, QScrollArea, QToolButton, QWidget

from ..resources import SVG_CHEVRON_LEFT, SVG_CHEVRON_RIGHT
from ..theme import get_current_tokens
from .models import NAV_BUTTON_ICON_SIZE


class FilterScrollArea(QScrollArea):
    """QScrollArea для горизонтального ряда чипов с поддержкой прокрутки колесом мыши."""

    def wheelEvent(self, event):
        h_bar = self.horizontalScrollBar()
        if not h_bar or h_bar.maximum() <= 0:
            event.ignore()
            return

        delta_y = event.angleDelta().y()
        delta_x = event.angleDelta().x()

        scroll_delta = -delta_y if delta_y != 0 else delta_x
        if scroll_delta != 0:
            lines = QApplication.wheelScrollLines() if QApplication.instance() else 3
            multiplier = max(1, lines) / 3.0
            step = int(scroll_delta * multiplier)
            old_val = h_bar.value()
            new_val = max(0, min(h_bar.maximum(), old_val + step))
            if new_val != old_val:
                h_bar.setValue(new_val)
                event.accept()
                return

        event.ignore()


class ScrollFadeSmokeOverlay(QWidget):
    """Визуальный оверлей полупрозрачного затухания («дымка»)."""

    def __init__(self, direction: str, parent=None):
        super().__init__(parent)
        self.direction = direction
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def paintEvent(self, event):
        painter = QPainter(self)
        if not painter.isActive():
            return

        rect = self.rect()
        w = float(rect.width())
        if w <= 0:
            painter.end()
            return

        tokens = get_current_tokens()
        bg_hex = getattr(tokens, "surface_content", "#1c1c1c")
        bg_color = QColor(bg_hex)
        r, g, b = bg_color.red(), bg_color.green(), bg_color.blue()

        gradient = QLinearGradient(0.0, 0.0, w, 0.0)
        if self.direction == "left":
            gradient.setColorAt(0.0, QColor(r, g, b, 255))
            gradient.setColorAt(0.10, QColor(r, g, b, 255))
            gradient.setColorAt(0.35, QColor(r, g, b, 230))
            gradient.setColorAt(0.70, QColor(r, g, b, 100))
            gradient.setColorAt(1.0, QColor(r, g, b, 0))
        else:
            gradient.setColorAt(0.0, QColor(r, g, b, 0))
            gradient.setColorAt(0.30, QColor(r, g, b, 100))
            gradient.setColorAt(0.65, QColor(r, g, b, 230))
            gradient.setColorAt(0.90, QColor(r, g, b, 255))
            gradient.setColorAt(1.0, QColor(r, g, b, 255))

        painter.fillRect(rect, gradient)
        painter.end()


class ScrollFadeNavButton(QToolButton):
    """Навигационная кнопка со стрелкой прокрутки поверх края панели над ScrollFadeSmokeOverlay."""

    def __init__(self, direction: str, parent=None):
        super().__init__(parent)
        self.direction = direction
        self.setObjectName("filterNavBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAutoRepeat(True)
        self.setAutoRepeatDelay(350)
        self.setAutoRepeatInterval(90)
        self.setToolTip("Прокрутить влево" if direction == "left" else "Прокрутить вправо")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setAcceptDrops(True)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def wheelEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "filter_scroll"):
            parent.filter_scroll.wheelEvent(event)
        else:
            super().wheelEvent(event)

    def dragEnterEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "chips_container"):
            parent.chips_container.handle_external_drag_enter(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "chips_container"):
            global_pos = self.mapToGlobal(event.position().toPoint())
            parent.chips_container.handle_external_drag_move(global_pos, event)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "chips_container"):
            parent.chips_container.reset_drag_state()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "chips_container"):
            global_pos = self.mapToGlobal(event.position().toPoint())
            parent.chips_container.handle_external_drop(global_pos, event)
        else:
            event.ignore()

    def paintEvent(self, event):
        painter = QPainter(self)
        if not painter.isActive():
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = self.rect()
        w = float(rect.width())
        h = float(rect.height())
        if w <= 0 or h <= 0:
            painter.end()
            return

        tokens = get_current_tokens()

        is_hovered = self.underMouse()
        arrow_color = (
            getattr(tokens, "text_primary", "#ffffff")
            if is_hovered
            else getattr(tokens, "text_secondary", "#888888")
        )

        icon_size = NAV_BUTTON_ICON_SIZE
        y = (h - icon_size) / 2.0
        if self.direction == "left":
            x = (w - icon_size) / 2.0 - 1.0
            svg_data = SVG_CHEVRON_LEFT
        else:
            x = (w - icon_size) / 2.0 + 1.0
            svg_data = SVG_CHEVRON_RIGHT

        themed_svg = svg_data.replace('stroke="#888888"', f'stroke="{arrow_color}"')
        renderer = QSvgRenderer(QByteArray(themed_svg.encode("utf-8")))
        renderer.render(painter, QRectF(x, y, icon_size, icon_size))
        painter.end()
