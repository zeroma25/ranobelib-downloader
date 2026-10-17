"""
Визуальная модель веток, маркерных фигур и кэш-бейджей.
"""

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple, Union

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QApplication

from .theme import DARK_TOKENS, LIGHT_TOKENS, get_current_tokens

BRANCH_SHAPES: List[str] = [
    "square",
    "circle",
    "diamond",
    "triangle_up",
    "triangle_down",
    "hexagon",
]

MARKER_SIZE: int = 14
LANE_WIDTH: int = 22
OVERFLOW_WIDTH: int = 28

BADGE_HEIGHT: float = 17.0
BADGE_PAD_H: float = 4.0
BADGE_RADIUS: float = 3.0
BADGE_SLACK: float = 2.0
BADGE_SHAPE_SIZE: float = 8.0
BADGE_SHAPE_GAP: float = 3.0
BADGE_SHAPE_PREFIX: float = BADGE_SHAPE_SIZE + BADGE_SHAPE_GAP


@dataclass(frozen=True)
class BranchVisualSpec:
    """Визуальная спецификация ветки (стабильный ID, форма и имя)."""
    branch_id: str
    shape: str
    branch_name: str = ""


@dataclass(frozen=True)
class MarkerDescriptor:
    """Неизменяемый описатель маркера перевода в строке дерева."""
    translation_key: Tuple[str, str, str]  # (volume, number, branch_id)
    branch_id: str
    branch_name: str = ""
    team_group: Tuple[str, ...] = ()
    color_key: str = "#e0e0e0"
    shape: str = "circle"
    lane_index: int = 0
    team_display_name: str = ""


@dataclass(frozen=True)
class MarkerState:
    """Динамическое состояние выбора и кэширования перевода."""
    checked: bool
    cached: bool


def get_team_group_color(
    team_group: Any,
    team_colors: Dict[str, str],
    default: str = "#e0e0e0",
) -> str:
    """Возвращает цвет для группы переводчиков по имени её первой команды."""
    if not team_group:
        return default
    if isinstance(team_group, str):
        first_team = team_group
    else:
        first_team = team_group[0] if len(team_group) > 0 else ""
    return team_colors.get(first_team, default)



def _get_shape_polygon(shape: str, rect: QRectF) -> Optional[QPolygonF]:
    """Строит полигон для геометрических фигур (ромб, треугольники, шестиугольник)."""
    cx = rect.center().x()
    cy = rect.center().y()
    left = rect.left()
    right = rect.right()
    top = rect.top()
    bottom = rect.bottom()

    if shape == "diamond":
        return QPolygonF([
            QPointF(cx, top),
            QPointF(right, cy),
            QPointF(cx, bottom),
            QPointF(left, cy),
        ])
    elif shape == "triangle_up":
        return QPolygonF([
            QPointF(cx, top),
            QPointF(right, bottom),
            QPointF(left, bottom),
        ])
    elif shape == "triangle_down":
        return QPolygonF([
            QPointF(left, top),
            QPointF(right, top),
            QPointF(cx, bottom),
        ])
    elif shape == "hexagon":
        w = rect.width()
        dx = w * 0.25
        return QPolygonF([
            QPointF(left + dx, top),
            QPointF(right - dx, top),
            QPointF(right, cy),
            QPointF(right - dx, bottom),
            QPointF(left + dx, bottom),
            QPointF(left, cy),
        ])
    return None


def draw_shape(
    painter: QPainter,
    shape: str,
    target_rect: QRectF,
    color: QColor,
    is_filled: bool = True,
    is_muted: bool = False,
    stroke_width: float = 1.3,
) -> None:
    """Отрисовывает фигуру ветки."""
    side = min(target_rect.width(), target_rect.height(), float(MARKER_SIZE))
    cx = target_rect.center().x()
    cy = target_rect.center().y()
    rect = QRectF(cx - side / 2.0, cy - side / 2.0, side, side)

    draw_color = QColor(color)
    if is_muted:
        draw_color.setAlpha(70)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if is_filled:
        painter.setBrush(QBrush(draw_color))
        painter.setPen(QPen(draw_color, 1.0))
    else:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(draw_color, stroke_width))

    if shape == "circle":
        painter.drawEllipse(rect)
    elif shape == "square":
        r = 0.8 if side < 10.0 else 1.5
        painter.drawRoundedRect(rect, r, r)
    else:
        poly = _get_shape_polygon(shape, rect)
        if poly is not None:
            painter.drawPolygon(poly)
        else:
            painter.drawEllipse(rect)

    painter.restore()


def draw_cache_badge(
    painter: QPainter,
    marker_rect: QRectF,
    outer_color: Optional[Any] = None,
    inner_color: Optional[Any] = None,
) -> None:
    """Отрисовывает двухслойный значок кэша в правом верхнем углу bounding rect маркера."""
    if outer_color is None or inner_color is None:
        try:
            tokens = get_current_tokens()
            if outer_color is None:
                outer_color = tokens.badge_outer
            if inner_color is None:
                inner_color = tokens.badge_inner
        except Exception:
            outer_color = outer_color or "#1e1e1e"
            inner_color = inner_color or "#ffffff"

    side = min(marker_rect.width(), marker_rect.height(), float(MARKER_SIZE))
    cx = marker_rect.center().x()
    cy = marker_rect.center().y()
    rect = QRectF(cx - side / 2.0, cy - side / 2.0, side, side)

    badge_cx = rect.right() - 2.0
    badge_cy = rect.top() + 2.0

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)

    painter.setBrush(QBrush(QColor(outer_color)))
    painter.drawEllipse(QPointF(badge_cx, badge_cy), 3.0, 3.0)

    painter.setBrush(QBrush(QColor(inner_color)))
    painter.drawEllipse(QPointF(badge_cx, badge_cy), 1.75, 1.75)

    painter.restore()


def calculate_relative_luminance(color: QColor) -> float:
    """Вычисляет относительную яркость цвета по стандарту WCAG 2.1 (sRGB)."""
    def channel_luminance(val_255: int) -> float:
        c = val_255 / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r = channel_luminance(color.red())
    g = channel_luminance(color.green())
    b = channel_luminance(color.blue())
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def calculate_contrast_ratio(c1: QColor, c2: QColor) -> float:
    """Вычисляет коэффициент контрастности между двумя цветами по стандарту WCAG 2.1."""
    l1 = calculate_relative_luminance(c1)
    l2 = calculate_relative_luminance(c2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


@lru_cache(maxsize=128)
def _get_team_badge_colors_cached(
    color_hex: str,
    is_dark: bool,
) -> Tuple[QColor, QColor, QColor]:
    """Внутренняя кэшированная реализация вычисления триады цветов."""
    c = QColor(color_hex)
    if not c.isValid():
        c = QColor("#e0e0e0")

    tokens = DARK_TOKENS if is_dark else LIGHT_TOKENS
    surface_hex = tokens.surface_content if is_dark else tokens.surface_alt
    selection_hex = tokens.selection

    surface_color = QColor(surface_hex)
    selection_color = QColor(selection_hex)

    if is_dark:
        bg = QColor(c)
        bg.setAlphaF(0.18)
        border = QColor(c)
        border.setAlphaF(0.40)
        text = QColor(c)

        h = max(0.0, text.hslHueF())
        s = text.hslSaturationF()
        l_curr = text.lightnessF()
        if l_curr < 0.70:
            l_curr = 0.70
            text.setHslF(h, s, l_curr, 1.0)

        comp_surface = QColor(
            int(surface_color.red() * (1.0 - 0.18) + c.red() * 0.18),
            int(surface_color.green() * (1.0 - 0.18) + c.green() * 0.18),
            int(surface_color.blue() * (1.0 - 0.18) + c.blue() * 0.18),
        )
        comp_sel = QColor(
            int(selection_color.red() * (1.0 - 0.18) + c.red() * 0.18),
            int(selection_color.green() * (1.0 - 0.18) + c.green() * 0.18),
            int(selection_color.blue() * (1.0 - 0.18) + c.blue() * 0.18),
        )

        while calculate_contrast_ratio(text, comp_surface) < 4.5 and l_curr < 0.98:
            l_curr = min(0.98, l_curr + 0.02)
            text.setHslF(h, s, l_curr, 1.0)

        while calculate_contrast_ratio(text, comp_sel) < 3.5 and l_curr < 0.98:
            l_curr = min(0.98, l_curr + 0.02)
            text.setHslF(h, s, l_curr, 1.0)
    else:
        bg = QColor(c)
        bg.setAlphaF(0.12)
        border = QColor(c)
        border.setAlphaF(0.35)
        text = QColor(c)

        h = max(0.0, text.hslHueF())
        s = min(1.0, max(0.65, text.hslSaturationF() * 1.15)) if text.hslSaturationF() > 0.05 else 0.0
        l_curr = min(text.lightnessF() * 0.50, 0.35)
        text.setHslF(h, s, l_curr, 1.0)

        comp_surface = QColor(
            int(surface_color.red() * (1.0 - 0.12) + c.red() * 0.12),
            int(surface_color.green() * (1.0 - 0.12) + c.green() * 0.12),
            int(surface_color.blue() * (1.0 - 0.12) + c.blue() * 0.12),
        )

        while calculate_contrast_ratio(text, comp_surface) < 4.5 and l_curr > 0.02:
            l_curr = max(0.02, l_curr - 0.02)
            text.setHslF(h, s, l_curr, 1.0)

    return bg, border, text


def get_team_badge_colors(
    base_color: Union[QColor, str],
    is_dark: bool,
) -> Tuple[QColor, QColor, QColor]:
    """Возвращает триаду цветов (bg, border, text) для микро-бейджа команды с гарантией WCAG AA."""
    if isinstance(base_color, QColor):
        color_hex = base_color.name(QColor.NameFormat.HexRgb).lower()
    else:
        color_hex = str(base_color).strip().lower()

    cached_bg, cached_border, cached_text = _get_team_badge_colors_cached(color_hex, is_dark)
    return QColor(cached_bg), QColor(cached_border), QColor(cached_text)


def draw_team_badge(
    painter: QPainter,
    badge_rect: QRectF,
    text: str,
    base_color: Union[QColor, str],
    is_dark: bool,
    font: Optional[QFont] = None,
    alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignCenter,
    marker_shape: Optional[str] = None,
) -> None:
    """Отрисовывает микро-бейдж команды с подложкой, контуром и контрастным текстом."""
    if badge_rect.width() <= 0 or badge_rect.height() <= 0 or not text:
        return

    bg_color, border_color, text_color = get_team_badge_colors(base_color, is_dark)

    h = min(badge_rect.height(), float(BADGE_HEIGHT))
    cy = badge_rect.center().y()
    actual_rect = QRectF(badge_rect.left(), cy - h / 2.0, badge_rect.width(), h)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    painter.setBrush(QBrush(bg_color))
    painter.setPen(QPen(border_color, 1.0))
    painter.drawRoundedRect(actual_rect, float(BADGE_RADIUS), float(BADGE_RADIUS))

    has_shape = bool(marker_shape)
    shape_side = float(BADGE_SHAPE_SIZE)
    effective_has_shape = (
        has_shape and actual_rect.width() >= float(BADGE_PAD_H) * 2.0 + shape_side
    )
    shape_prefix = float(BADGE_SHAPE_PREFIX) if effective_has_shape else 0.0

    if effective_has_shape:
        shape_x = actual_rect.left() + float(BADGE_PAD_H)
        shape_y = cy - shape_side / 2.0
        shape_rect = QRectF(shape_x, shape_y, shape_side, shape_side)
        base_c = QColor(base_color) if not isinstance(base_color, QColor) else base_color
        draw_shape(
            painter=painter,
            shape=marker_shape,
            target_rect=shape_rect,
            color=base_c,
            is_filled=True,
            is_muted=False,
        )
        draw_shape(
            painter=painter,
            shape=marker_shape,
            target_rect=shape_rect,
            color=text_color,
            is_filled=False,
            is_muted=False,
            stroke_width=1.0,
        )

    if font is not None:
        painter.setFont(font)
    painter.setPen(text_color)

    text_rect = actual_rect.adjusted(
        float(BADGE_PAD_H) + shape_prefix,
        0.0,
        -float(BADGE_PAD_H),
        0.0,
    )
    if text_rect.width() > 0:
        painter.drawText(text_rect, int(alignment) | int(Qt.AlignmentFlag.AlignVCenter), text)

    painter.restore()


def get_disabled_popup_text_color() -> str:
    """Возвращает цвет отключенного текста для бейджей."""
    return get_current_tokens().text_disabled


def get_team_badge_stylesheet(
    base_color: Any,
    is_dark: bool,
    font_pt: Optional[float] = None,
) -> str:
    """Генерирует QSS стиль для микро-бейджа команды с адаптивным размером шрифта."""
    bg, border, text = get_team_badge_colors(base_color, is_dark)
    if font_pt is None:
        try:
            base_pt = QApplication.font().pointSizeF()
            font_pt = max(6.0, base_pt - 0.5) if base_pt > 0 else 8.5
        except Exception:
            font_pt = 8.5

    return (
        f"color: {text.name(QColor.NameFormat.HexRgb)}; "
        f"background-color: rgba({bg.red()}, {bg.green()}, {bg.blue()}, {bg.alphaF():.2f}); "
        f"border: 1px solid rgba({border.red()}, {border.green()}, {border.blue()}, {border.alphaF():.2f}); "
        f"border-radius: {int(BADGE_RADIUS)}px; "
        f"padding: 1px {int(BADGE_PAD_H)}px; "
        f"font-weight: 500; "
        f"font-size: {font_pt:.1f}pt;"
    )


def get_disabled_team_badge_stylesheet(font_pt: Optional[float] = None) -> str:
    """Генерирует QSS стиль для отключённого микро-бейджа команды с адаптивным размером шрифта."""
    disabled_color = get_disabled_popup_text_color()
    if font_pt is None:
        try:
            base_pt = QApplication.font().pointSizeF()
            font_pt = max(6.0, base_pt - 0.5) if base_pt > 0 else 8.5
        except Exception:
            font_pt = 8.5

    return (
        f"color: {disabled_color}; "
        f"text-decoration: line-through; "
        f"font-style: normal; "
        f"background-color: transparent; "
        f"border: 1px solid transparent; "
        f"border-radius: {int(BADGE_RADIUS)}px; "
        f"padding: 1px {int(BADGE_PAD_H)}px; "
        f"font-weight: normal; "
        f"font-size: {font_pt:.1f}pt;"
    )

