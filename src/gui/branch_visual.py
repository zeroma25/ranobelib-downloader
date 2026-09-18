"""
Визуальная модель веток, маркерных фигур и кэш-бейджей.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF

from .theme import get_current_tokens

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
