"""
Обратно-совместимый модуль делегата отображения элементов глав.

Реэкспортирует классы и роли из пакета src.gui.delegate для сохранения стабильности API.
"""

from .delegate import (
    BRANCH_ID_ROLE,
    BRANCH_SHAPE_ROLE,
    CHAPTER_KEY_ROLE,
    MARKER_DESCRIPTORS_ROLE,
    MARKER_STATES_ROLE,
    TEAM_COLOR_ROLE,
    TEAM_NAME_ROLE,
    TRANSLATION_KEY_ROLE,
    ChapterItemDelegate,
    RowGeometry,
    TeamFontCache,
    _get_elide_mode,
    _get_team_font,
    calculate_row_geometry,
    draw_indicator_glyph,
    paint_delegate_row,
)

__all__ = [
    "BRANCH_ID_ROLE",
    "BRANCH_SHAPE_ROLE",
    "CHAPTER_KEY_ROLE",
    "MARKER_DESCRIPTORS_ROLE",
    "MARKER_STATES_ROLE",
    "TEAM_COLOR_ROLE",
    "TEAM_NAME_ROLE",
    "TRANSLATION_KEY_ROLE",
    "ChapterItemDelegate",
    "RowGeometry",
    "TeamFontCache",
    "_get_elide_mode",
    "_get_team_font",
    "calculate_row_geometry",
    "draw_indicator_glyph",
    "paint_delegate_row",
]