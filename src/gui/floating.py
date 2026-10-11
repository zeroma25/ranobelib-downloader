"""
Общие компоненты и хелперы отрисовки для всплывающих окон и меню.
"""

from typing import Optional, Union

from PyQt6.QtCore import QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen

from .theme import ThemeTokens, get_current_tokens

FLOATING_SHADOW_PADDING: int = 6

FLOATING_RADIUS: float = 5.0

__all__ = [
    "FLOATING_SHADOW_PADDING",
    "FLOATING_RADIUS",
    "paint_floating_card",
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
