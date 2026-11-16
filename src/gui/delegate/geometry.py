"""
Геометрическая раскладка строк дерева глав и компактных рядов маркеров.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics
from PyQt6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from ..branch_visual import (
    BADGE_PAD_H,
    BADGE_SHAPE_PREFIX,
    BADGE_SHAPE_SIZE,
    BADGE_SLACK,
    LANE_WIDTH,
    OVERFLOW_WIDTH,
    BranchVisualSpec,
    MarkerDescriptor,
    get_team_badge_font,
)
from ..scrollbar import CustomScrollBar

CHAPTER_KEY_ROLE = Qt.ItemDataRole.UserRole + 10
TRANSLATION_KEY_ROLE = Qt.ItemDataRole.UserRole + 11
MARKER_DESCRIPTORS_ROLE = Qt.ItemDataRole.UserRole + 12
MARKER_STATES_ROLE = Qt.ItemDataRole.UserRole + 13
BRANCH_ID_ROLE = Qt.ItemDataRole.UserRole + 15
BRANCH_SHAPE_ROLE = Qt.ItemDataRole.UserRole + 16
TEAM_COLOR_ROLE = Qt.ItemDataRole.UserRole + 17

SCROLLBAR_RESERVE_WIDTH: float = float(CustomScrollBar.TRACK_SIZE + 2)


class TeamFontCache:
    """Кэш шрифта и метрик команды для исключения избыточных вычислений в цикле отрисовки."""

    def __init__(self):
        self._cached_base_font: Optional[QFont] = None
        self._team_font: Optional[QFont] = None
        self._team_fm: Optional[QFontMetrics] = None

    def get_font_and_metrics(self, base_font: QFont) -> Tuple[QFont, QFontMetrics]:
        """Возвращает кэшированные шрифт и метрики для микро-бейджа команды."""
        if (
            self._team_font is not None
            and self._team_fm is not None
            and self._cached_base_font is not None
            and self._cached_base_font.pointSizeF() == base_font.pointSizeF()
            and self._cached_base_font.family() == base_font.family()
            and self._cached_base_font.pixelSize() == base_font.pixelSize()
            and self._cached_base_font.weight() == base_font.weight()
        ):
            return self._team_font, self._team_fm

        self._cached_base_font = QFont(base_font)
        self._team_font = get_team_badge_font(base_font)
        self._team_fm = QFontMetrics(self._team_font)
        return self._team_font, self._team_fm


@dataclass
class RowGeometry:
    """Геометрическая раскладка строки дерева."""

    is_compact_row: bool
    is_child_leaf: bool
    text_rect: QRectF
    title_rect: QRectF
    team_rect: Optional[QRectF]
    lane_rects: Dict[int, QRectF]
    overflow_rect: Optional[QRectF]
    hidden_count: int
    title_text: str
    team_text: str
    team_color: Optional[QColor]
    is_title_elided: bool


def calculate_row_geometry(
    option: QStyleOptionViewItem,
    index,
    widget: Optional[QWidget] = None,
    branch_specs: Optional[Sequence[BranchVisualSpec]] = None,
    visible_lane_count: int = 0,
    team_font_cache: Optional[TeamFontCache] = None,
    delegate: Optional[QStyledItemDelegate] = None,
) -> RowGeometry:
    """Чистый расчет раскладки элементов строки дерева (маркеры, заголовок, бейдж, overflow)."""
    options = QStyleOptionViewItem(option)
    if delegate is not None:
        delegate.initStyleOption(options, index)

    style = widget.style() if widget else QApplication.style()
    text_rect_raw = (
        style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, options, widget)
        if style
        else options.rect
    )
    text_rect = QRectF(text_rect_raw)

    descriptors: Optional[List[MarkerDescriptor]] = index.data(MARKER_DESCRIPTORS_ROLE)
    trans_key = index.data(TRANSLATION_KEY_ROLE)
    branch_id = index.data(BRANCH_ID_ROLE)

    is_compact_row = descriptors is not None
    is_child_leaf = not is_compact_row and (trans_key is not None and branch_id is not None)

    if not is_compact_row:
        team_rect = None
        team_text = ""
        team_color = None
        if is_child_leaf:
            if team_font_cache is not None:
                _, fm_team = team_font_cache.get_font_and_metrics(options.font)
            else:
                fm_team = QFontMetrics(get_team_badge_font(options.font))
            shape_prefix = BADGE_SHAPE_PREFIX if index.data(BRANCH_SHAPE_ROLE) else 0.0
            avail_w = max(0.0, text_rect.width())
            inner_w = max(0.0, avail_w - 2 * BADGE_PAD_H - shape_prefix)
            elide_mode = (
                options.textElideMode
                if options.textElideMode != Qt.TextElideMode.ElideNone
                else Qt.TextElideMode.ElideRight
            )
            team_text = fm_team.elidedText(options.text, elide_mode, int(inner_w))
            badge_w = min(
                avail_w,
                fm_team.horizontalAdvance(team_text) + 2 * BADGE_PAD_H + BADGE_SLACK + shape_prefix,
            )
            if team_text and badge_w > 0:
                team_rect = QRectF(text_rect.left(), text_rect.top(), badge_w, text_rect.height())
                color_hex = index.data(TEAM_COLOR_ROLE) or getattr(delegate, "team_colors", {}).get(
                    options.text, "#e0e0e0"
                )
                team_color = QColor(color_hex)
        return RowGeometry(
            is_compact_row=False,
            is_child_leaf=is_child_leaf,
            text_rect=text_rect,
            title_rect=text_rect,
            team_rect=team_rect,
            lane_rects={},
            overflow_rect=None,
            hidden_count=0,
            title_text=options.text,
            team_text=team_text,
            team_color=team_color,
            is_title_elided=False,
        )

    scrollbar_reserve = 0.0
    if widget is not None and hasattr(widget, "verticalScrollBar"):
        vsb = widget.verticalScrollBar()
        if vsb is not None and vsb.maximum() > vsb.minimum():
            scrollbar_reserve = SCROLLBAR_RESERVE_WIDTH

    right_edge = text_rect.right() - 2.0 - scrollbar_reserve
    is_expanded = bool(options.state & QStyle.StateFlag.State_Open)
    if widget is not None and hasattr(widget, "isExpanded"):
        is_expanded = widget.isExpanded(index)
    show_markers = index.model().hasChildren(index) and not is_expanded
    if not show_markers:
        overflow_rect = None
        lanes_left = right_edge
        lane_rects: Dict[int, QRectF] = {}
        hidden_count = 0
    else:
        priorities = {spec.branch_id: i for i, spec in enumerate(branch_specs or ())}
        ordered_descriptors = sorted(
            descriptors or (),
            key=lambda desc: priorities.get(desc.branch_id, desc.lane_index),
        )
        total_markers = len(ordered_descriptors)
        capacity_without_overflow = max(
            0, int((right_edge - text_rect.left()) // LANE_WIDTH)
        )
        has_tree_overflow = total_markers > min(
            visible_lane_count,
            capacity_without_overflow,
        )

        if has_tree_overflow:
            overflow_width = min(float(OVERFLOW_WIDTH), max(0.0, text_rect.width()))
            overflow_rect = QRectF(
                right_edge - overflow_width,
                text_rect.top(),
                overflow_width,
                text_rect.height(),
            )
            lanes_right = overflow_rect.left()
        else:
            overflow_rect = None
            lanes_right = right_edge

        max_possible_lanes = max(0, int((lanes_right - text_rect.left()) // LANE_WIDTH))
        effective_lanes = min(total_markers, visible_lane_count, max_possible_lanes)
        lanes_w = effective_lanes * LANE_WIDTH
        lanes_left = max(text_rect.left(), lanes_right - lanes_w)

        lane_rects: Dict[int, QRectF] = {}
        for i, desc in enumerate(ordered_descriptors[:effective_lanes]):
            lx = lanes_left + i * LANE_WIDTH
            side = min(BADGE_SHAPE_SIZE, max(0.0, text_rect.height()))
            lane_rects[desc.lane_index] = QRectF(
                lx + (LANE_WIDTH - side) / 2.0,
                text_rect.center().y() - side / 2.0,
                side,
                side,
            )

        hidden_count = total_markers - effective_lanes

    title_text = options.text
    fm = widget.fontMetrics() if widget else QFontMetrics(options.font)

    is_single_translation = len(descriptors or []) == 1
    team_rect: Optional[QRectF] = None
    team_text = ""
    team_color: Optional[QColor] = None
    is_title_elided = False

    if is_single_translation and descriptors:
        desc = descriptors[0]
        anchor_right = right_edge

        avail_text_w = max(0.0, anchor_right - text_rect.left() - 4.0)
        team_display = desc.team_display_name
        team_color = QColor(desc.color_key)

        if team_display and avail_text_w > 0:
            if team_font_cache is not None:
                _, fm_team = team_font_cache.get_font_and_metrics(options.font)
            else:
                team_font = get_team_badge_font(options.font)
                fm_team = QFontMetrics(team_font)

            has_shape = bool(desc.shape)
            shape_prefix = float(BADGE_SHAPE_PREFIX) if has_shape else 0.0

            badge_pad_total = 2.0 * BADGE_PAD_H
            raw_team_w = fm_team.horizontalAdvance(team_display)
            team_full_w = raw_team_w + badge_pad_total + BADGE_SLACK + shape_prefix
            title_full_w = fm.horizontalAdvance(options.text)
            gap = 6.0

            if title_full_w + team_full_w + gap <= avail_text_w:
                team_text = team_display
                actual_team_w = team_full_w
                rem_title_w = max(0.0, avail_text_w - actual_team_w - gap)
                title_text = options.text
                is_title_elided = False
            else:
                min_title_ratio = 0.6
                min_title_w = avail_text_w * min_title_ratio
                max_team_space = max(0.0, avail_text_w - min_title_w - gap)
                available_team_space = max(avail_text_w - title_full_w - gap, max_team_space)

                min_team_w = min(
                    team_full_w,
                    badge_pad_total + BADGE_SLACK + shape_prefix
                    + max(fm_team.horizontalAdvance("..."), fm_team.horizontalAdvance("\u2026")),
                )
                if avail_text_w >= min_team_w + gap:
                    alloc_team_w = min(team_full_w, max(min_team_w, available_team_space))
                    inner_alloc_w = max(0.0, alloc_team_w - badge_pad_total - shape_prefix)
                    team_text = fm_team.elidedText(
                        team_display, Qt.TextElideMode.ElideRight, int(inner_alloc_w)
                    )
                    actual_team_w = min(
                        alloc_team_w,
                        fm_team.horizontalAdvance(team_text) + badge_pad_total + BADGE_SLACK + shape_prefix,
                    )

                    rem_title_w = max(0.0, avail_text_w - actual_team_w - gap)
                    title_text = fm.elidedText(
                        options.text, Qt.TextElideMode.ElideRight, int(rem_title_w)
                    )
                    is_title_elided = title_text != options.text
                else:
                    team_text = ""
                    actual_team_w = 0.0
                    title_text = fm.elidedText(
                        options.text, Qt.TextElideMode.ElideRight, int(avail_text_w)
                    )
                    is_title_elided = title_text != options.text

            if actual_team_w > 0:
                team_rect = QRectF(
                    anchor_right - actual_team_w - 4.0,
                    text_rect.top(),
                    actual_team_w,
                    text_rect.height(),
                )
        else:
            title_text = fm.elidedText(
                options.text, Qt.TextElideMode.ElideRight, int(avail_text_w)
            )
            is_title_elided = title_text != options.text

        title_boundary = (team_rect.left() - 4.0) if team_rect else (anchor_right - 2.0)
    else:
        avail_text_w = max(0.0, lanes_left - text_rect.left() - 4.0)
        title_text = fm.elidedText(
            options.text, Qt.TextElideMode.ElideRight, int(avail_text_w)
        )
        is_title_elided = title_text != options.text
        title_boundary = lanes_left

    title_w = max(0.0, title_boundary - text_rect.left() - 2.0)
    title_rect = QRectF(text_rect.left(), text_rect.top(), title_w, text_rect.height())

    return RowGeometry(
        is_compact_row=True,
        is_child_leaf=False,
        text_rect=text_rect,
        title_rect=title_rect,
        team_rect=team_rect,
        lane_rects=lane_rects,
        overflow_rect=overflow_rect,
        hidden_count=hidden_count,
        title_text=title_text,
        team_text=team_text,
        team_color=team_color,
        is_title_elided=is_title_elided,
    )
