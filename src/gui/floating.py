"""
Общие компоненты и хелперы отрисовки для всплывающих окон и меню.
"""

from typing import Any, Optional, Union

from PyQt6.QtCore import QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen
from PyQt6.QtWidgets import QMenu, QWidget

from .theme import ThemeTokens, get_current_tokens

FLOATING_SHADOW_PADDING: int = 6

FLOATING_RADIUS: float = 5.0

__all__ = [
    "FLOATING_SHADOW_PADDING",
    "FLOATING_RADIUS",
    "paint_floating_card",
    "FloatingMenu",
]


def paint_floating_card(
    painter: QPainter,
    rect: Union[QRect, QRectF],
    pad: int = FLOATING_SHADOW_PADDING,
    radius: float = FLOATING_RADIUS,
    tokens: Optional[ThemeTokens] = None,
) -> None:
    """Отрисовка мягкой многослойной тени, скругленного фона и рамки плавающей карточки."""
    if not painter.isActive():
        return

    if tokens is None:
        tokens = get_current_tokens()

    pad_int = int(pad)
    pad_float = float(pad)
    card_rect = QRectF(rect).adjusted(pad_float, pad_float, -pad_float, -pad_float)

    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    is_dark = tokens.is_dark
    shadow_max_alpha = 40 if is_dark else 25

    for i in range(pad_int, 0, -1):
        s_rect = card_rect.adjusted(-i + 0.5, -i + 2.5, i - 0.5, i + 0.5)
        factor = 1.0 - (i / pad_float) ** 0.65
        alpha = int(shadow_max_alpha * factor)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, alpha))
        painter.drawRoundedRect(s_rect, radius + i * 0.5, radius + i * 0.5)

    path = QPainterPath()
    path.addRoundedRect(card_rect, radius, radius)
    painter.setPen(QPen(QColor(tokens.menu_border), 1))
    painter.setBrush(QColor(tokens.surface_float))
    painter.drawPath(path)


class FloatingMenu(QMenu):
    """Плавающее контекстное или выпадающее меню со скруглённой карточкой и мягкой тенью."""

    SHADOW_PADDING: int = FLOATING_SHADOW_PADDING

    def __init__(self, *args, **kwargs) -> None:
        clean_args = []
        for arg in args:
            if arg is not None and not isinstance(arg, (str, QWidget)):
                clean_args.append(None)
            else:
                clean_args.append(arg)
        super().__init__(*clean_args, **kwargs)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setProperty("floating", True)
        pad = self.SHADOW_PADDING
        self.setContentsMargins(pad, pad, pad, pad)

    def addMenu(self, *args, **kwargs) -> Union["FloatingMenu", Any]:
        """Создает вложенное подменю как FloatingMenu для сохранения единого стиля."""
        if len(args) == 1 and isinstance(args[0], str):
            menu = FloatingMenu(args[0], self)
            self.addAction(menu.menuAction())
            return menu
        if len(args) == 2 and isinstance(args[1], str):
            icon, title = args[0], args[1]
            menu = FloatingMenu(title, self)
            menu.setIcon(icon)
            self.addAction(menu.menuAction())
            return menu
        return super().addMenu(*args, **kwargs)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Отрисовка карточки с тенью перед элементами меню."""
        painter = QPainter(self)
        try:
            paint_floating_card(painter, self.rect(), pad=self.SHADOW_PADDING)
        finally:
            painter.end()
        super().paintEvent(event)

