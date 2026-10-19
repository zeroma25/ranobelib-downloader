"""
Пакет делегата дерева глав: геометрия, отрисовка и взаимодействие.
"""

from .geometry import (
    BRANCH_ID_ROLE,
    BRANCH_SHAPE_ROLE,
    CHAPTER_KEY_ROLE,
    MARKER_DESCRIPTORS_ROLE,
    MARKER_STATES_ROLE,
    SCROLLBAR_RESERVE_WIDTH,
    TEAM_COLOR_ROLE,
    TEAM_NAME_ROLE,
    TRANSLATION_KEY_ROLE,
    RowGeometry,
    TeamFontCache,
    _get_team_font,
    calculate_row_geometry,
)
from .item_delegate import ChapterItemDelegate
from .painter import (
    draw_indicator_glyph,
    paint_delegate_row,
)

__all__ = [
    "BRANCH_ID_ROLE",
    "BRANCH_SHAPE_ROLE",
    "CHAPTER_KEY_ROLE",
    "MARKER_DESCRIPTORS_ROLE",
    "MARKER_STATES_ROLE",
    "SCROLLBAR_RESERVE_WIDTH",
    "TEAM_COLOR_ROLE",
    "TEAM_NAME_ROLE",
    "TRANSLATION_KEY_ROLE",
    "RowGeometry",
    "TeamFontCache",
    "calculate_row_geometry",
    "_get_team_font",
    "draw_indicator_glyph",
    "paint_delegate_row",
    "ChapterItemDelegate",
]
