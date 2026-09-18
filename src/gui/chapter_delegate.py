"""
Делегат для компактной отрисовки элементов глав с колонками маркеров и цветным текстом команд.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFontMetrics, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
)

from .branch_visual import (
    LANE_WIDTH,
    OVERFLOW_WIDTH,
    BranchVisualSpec,
    MarkerDescriptor,
    draw_cache_badge,
    draw_shape,
)
from .theme import get_current_tokens

CHAPTER_KEY_ROLE = Qt.ItemDataRole.UserRole + 10
TRANSLATION_KEY_ROLE = Qt.ItemDataRole.UserRole + 11
MARKER_DESCRIPTORS_ROLE = Qt.ItemDataRole.UserRole + 12
MARKER_STATES_ROLE = Qt.ItemDataRole.UserRole + 13
BRANCH_ID_ROLE = Qt.ItemDataRole.UserRole + 15
BRANCH_SHAPE_ROLE = Qt.ItemDataRole.UserRole + 16
TEAM_COLOR_ROLE = Qt.ItemDataRole.UserRole + 17
TEAM_NAME_ROLE = Qt.ItemDataRole.UserRole + 2


def _get_elide_mode(options: QStyleOptionViewItem) -> Qt.TextElideMode:
    """Возвращает режим сокращения текста с подстановкой ElideRight вместо ElideNone."""
    return (
        options.textElideMode
        if options.textElideMode != Qt.TextElideMode.ElideNone
        else Qt.TextElideMode.ElideRight
    )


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
    is_team_elided: bool


class ChapterItemDelegate(QStyledItemDelegate):
    """Делегат для компактного отображения строк глав и подробных переводов."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.team_colors: Dict[str, str] = {}
        self.branch_specs: List[BranchVisualSpec] = []
        self.visible_lane_count: int = 0

    def set_team_colors(self, colors: Dict[str, str]):
        """Установка словаря цветов для команд."""
        self.team_colors = colors

    def set_branch_specs(self, specs: List[BranchVisualSpec]):
        """Установка упорядоченных спецификаций активных колонок веток."""
        self.branch_specs = list(specs)

    def set_visible_lane_count(self, count: int):
        """Установка рассчитанного виджетом ChapterTree числа видимых колонок."""
        self.visible_lane_count = max(0, count)

    def _calculate_geometry(
        self,
        option: QStyleOptionViewItem,
        index,
        widget,
    ) -> RowGeometry:
        """Рассчитывает раскладку элементов в строке (маркеры, заголовок, команда, overflow)."""
        options = QStyleOptionViewItem(option)
        self.initStyleOption(options, index)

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
            return RowGeometry(
                is_compact_row=False,
                is_child_leaf=is_child_leaf,
                text_rect=text_rect,
                title_rect=text_rect,
                team_rect=None,
                lane_rects={},
                overflow_rect=None,
                hidden_count=0,
                title_text=options.text,
                team_text="",
                team_color=None,
                is_title_elided=False,
                is_team_elided=False,
            )

        right_edge = text_rect.right() - 2.0
        total_specs = len(self.branch_specs)
        capacity_without_overflow = max(
            0, int((right_edge - text_rect.left()) // LANE_WIDTH)
        )

        has_tree_overflow = total_specs > 0 and total_specs > min(
            self.visible_lane_count,
            capacity_without_overflow,
        )

        if has_tree_overflow:
            overflow_width = min(float(OVERFLOW_WIDTH), max(0.0, text_rect.width()))
            overflow_rect = QRectF(
                text_rect.right() - overflow_width,
                text_rect.top(),
                overflow_width,
                text_rect.height(),
            )
            lanes_right = overflow_rect.left()
        else:
            overflow_width = 0.0
            overflow_rect = None
            lanes_right = right_edge

        visible_lanes = self.visible_lane_count
        max_possible_lanes = max(0, int((lanes_right - text_rect.left()) // LANE_WIDTH))
        effective_lanes = min(visible_lanes, max_possible_lanes)
        lanes_w = effective_lanes * LANE_WIDTH
        lanes_left = max(text_rect.left(), lanes_right - lanes_w)

        lane_rects: Dict[int, QRectF] = {}
        for i in range(effective_lanes):
            lx = lanes_left + i * LANE_WIDTH
            lane_rects[i] = QRectF(lx, text_rect.top(), LANE_WIDTH, text_rect.height())

        hidden_count = sum(1 for d in (descriptors or []) if d.lane_index >= effective_lanes)

        title_text = options.text
        fm = widget.fontMetrics() if widget else QFontMetrics(options.font)

        is_single_translation = len(descriptors or []) == 1
        team_rect: Optional[QRectF] = None
        team_text = ""
        team_color: Optional[QColor] = None
        is_title_elided = False
        is_team_elided = False

        if is_single_translation and descriptors:
            desc = descriptors[0]
            if desc.lane_index in lane_rects:
                anchor_right = lane_rects[desc.lane_index].left()
            elif overflow_rect is not None:
                anchor_right = overflow_rect.left()
            else:
                anchor_right = lanes_right

            avail_text_w = max(0.0, anchor_right - text_rect.left() - 4.0)
            team_display = desc.team_display_name
            team_color = QColor(desc.color_key)

            if team_display and avail_text_w > 0:
                team_full_w = fm.horizontalAdvance(team_display) + 2.0
                title_full_w = fm.horizontalAdvance(options.text)
                gap = 6.0

                if title_full_w + team_full_w + gap <= avail_text_w:
                    team_text = team_display
                    actual_team_w = team_full_w
                    is_team_elided = False
                    rem_title_w = max(0.0, avail_text_w - actual_team_w - gap)
                    title_text = options.text
                    is_title_elided = False
                else:
                    min_title_ratio = 0.6
                    min_title_w = avail_text_w * min_title_ratio
                    max_team_space = max(0.0, avail_text_w - min_title_w - gap)
                    available_team_space = max(avail_text_w - title_full_w - gap, max_team_space)

                    min_team_w = 40.0
                    if available_team_space >= min_team_w:
                        alloc_team_w = min(team_full_w, available_team_space)
                        team_text = fm.elidedText(team_display, Qt.TextElideMode.ElideRight, int(alloc_team_w))
                        actual_team_w = fm.horizontalAdvance(team_text) + 2.0
                        is_team_elided = team_text != team_display

                        rem_title_w = max(0.0, avail_text_w - actual_team_w - gap)
                        title_text = fm.elidedText(options.text, Qt.TextElideMode.ElideRight, int(rem_title_w))
                        is_title_elided = title_text != options.text
                    else:
                        team_text = ""
                        actual_team_w = 0.0
                        is_team_elided = True
                        title_text = fm.elidedText(options.text, Qt.TextElideMode.ElideRight, int(avail_text_w))
                        is_title_elided = title_text != options.text

                if actual_team_w > 0:
                    team_rect = QRectF(
                        anchor_right - actual_team_w - 4.0,
                        text_rect.top(),
                        actual_team_w,
                        text_rect.height(),
                    )
            else:
                title_text = fm.elidedText(options.text, Qt.TextElideMode.ElideRight, int(avail_text_w))
                is_title_elided = title_text != options.text

            title_boundary = (team_rect.left() - 4.0) if team_rect else (anchor_right - 2.0)
        else:
            avail_text_w = max(0.0, lanes_left - text_rect.left() - 4.0)
            title_text = fm.elidedText(options.text, Qt.TextElideMode.ElideRight, int(avail_text_w))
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
            is_team_elided=is_team_elided,
        )

    def helpEvent(self, event, view, option, index) -> bool:
        """Информативные всплывающие подсказки при наведении на маркеры или ячейку +N."""
        if not event or not view or not index.isValid():
            return False

        if event.type() == QEvent.Type.ToolTip:
            pos = event.pos()
            geom = self._calculate_geometry(option, index, view)

            if geom.is_compact_row:
                if geom.overflow_rect and geom.overflow_rect.contains(QPointF(pos)) and geom.hidden_count > 0:
                    tree = self.parent()
                    item = tree.itemFromIndex(index) if hasattr(tree, "itemFromIndex") else None
                    if item and item.childCount() == 0:
                        action_hint = "Нажмите, чтобы отметить/снять перевод"
                    elif item and item.isExpanded():
                        action_hint = "Нажмите, чтобы свернуть переводы"
                    else:
                        action_hint = "Нажмите, чтобы раскрыть переводы"

                    QToolTip.showText(
                        event.globalPos(),
                        f"Скрытых переводов: {geom.hidden_count}\n{action_hint}",
                        view,
                    )
                    return True

                descriptors = index.data(MARKER_DESCRIPTORS_ROLE) or []
                states = index.data(MARKER_STATES_ROLE) or {}
                for desc in descriptors:
                    if desc.lane_index in geom.lane_rects:
                        lane_r = geom.lane_rects[desc.lane_index]
                        if lane_r.contains(QPointF(pos)):
                            st = states.get(desc.translation_key)
                            is_checked = st.checked if st else True
                            is_cached = st.cached if st else False
                            status_str = "Отмечено" if is_checked else "Не отмечено"
                            cache_str = "Сохранено в кэш" if is_cached else "Не кэшировано"
                            tip = (
                                f"Ветка: {desc.branch_name}\n"
                                f"Переводчики: {desc.team_display_name}\n"
                                f"Статус: {status_str}\n"
                                f"Кэш: {cache_str}"
                            )
                            QToolTip.showText(event.globalPos(), tip, view)
                            return True

                if geom.title_rect and geom.title_rect.contains(QPointF(pos)) and geom.is_title_elided:
                    raw_title = index.data(Qt.ItemDataRole.DisplayRole) or (option.text if hasattr(option, "text") else "")
                    QToolTip.showText(event.globalPos(), raw_title, view)
                    return True

                if geom.team_rect and geom.team_rect.contains(QPointF(pos)) and geom.is_team_elided:
                    descriptors = index.data(MARKER_DESCRIPTORS_ROLE) or []
                    raw_team = descriptors[0].team_display_name if descriptors else geom.team_text
                    QToolTip.showText(event.globalPos(), raw_team, view)
                    return True

            elif geom.is_child_leaf:
                cache_status = index.data(Qt.ItemDataRole.ToolTipRole) or ""
                if cache_status:
                    QToolTip.showText(event.globalPos(), cache_status, view)
                    return True

            QToolTip.hideText()
            event.ignore()
            return False

        return super().helpEvent(event, view, option, index)

    def editorEvent(self, event, model, option, index):
        """Обработка мышиных событий: клики по чекбоксу главы, маркерам и ячейке +N."""
        if not event or not index.isValid():
            return super().editorEvent(event, model, option, index)

        tree = self.parent()

        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease) and event.button() == Qt.MouseButton.LeftButton:
            pos = event.pos()
            widget = option.widget if hasattr(option, "widget") and option.widget else tree
            style = widget.style() if widget else QApplication.style()

            options = QStyleOptionViewItem(option)
            self.initStyleOption(options, index)
            if hasattr(option, "rect") and option.rect.isValid() and not option.rect.isEmpty():
                options.rect = option.rect
            elif tree and hasattr(tree, "visualRect"):
                options.rect = tree.visualRect(index)
            check_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, options, widget)

            if check_rect.contains(pos):
                if event.type() == QEvent.Type.MouseButtonRelease:
                    item = tree.itemFromIndex(index) if hasattr(tree, "itemFromIndex") else None
                    if item and tree:
                        if item.parent() is None:
                            if hasattr(tree, "cycle_volume_checkbox"):
                                tree.cycle_volume_checkbox(item)
                                return True
                        elif item.childCount() > 0:
                            if hasattr(tree, "cycle_chapter_checkbox"):
                                tree.cycle_chapter_checkbox(item)
                                return True
                        else:
                            t_key = item.data(0, TRANSLATION_KEY_ROLE)
                            if t_key and hasattr(tree, "toggle_translation"):
                                tree.toggle_translation(t_key)
                                return True
                return True

            if event.type() == QEvent.Type.MouseButtonRelease:
                geom = self._calculate_geometry(option, index, widget)
                if geom.is_compact_row:
                    if geom.overflow_rect and geom.overflow_rect.contains(QPointF(pos)) and geom.hidden_count > 0:
                        item = tree.itemFromIndex(index) if hasattr(tree, "itemFromIndex") else None
                        if item:
                            if item.childCount() > 0:
                                item.setExpanded(not item.isExpanded())
                                return True
                            elif hasattr(tree, "toggle_translation"):
                                descriptors = index.data(MARKER_DESCRIPTORS_ROLE) or []
                                for desc in descriptors:
                                    if desc.lane_index not in geom.lane_rects:
                                        tree.toggle_translation(desc.translation_key)
                                        return True

                    descriptors = index.data(MARKER_DESCRIPTORS_ROLE) or []
                    for desc in descriptors:
                        if desc.lane_index in geom.lane_rects:
                            lane_r = geom.lane_rects[desc.lane_index]
                            if lane_r.contains(QPointF(pos)):
                                if tree and hasattr(tree, "toggle_translation"):
                                    tree.toggle_translation(desc.translation_key)
                                    return True

        return super().editorEvent(event, model, option, index)

    def paint(self, painter, option, index):
        """Отрисовка компактной строки главы или подробной дочерней строки."""
        geom = self._calculate_geometry(option, index, option.widget)

        if not geom.is_compact_row and not geom.is_child_leaf:
            super().paint(painter, option, index)
            return

        options = QStyleOptionViewItem(option)
        self.initStyleOption(options, index)

        style = options.widget.style() if options.widget else QApplication.style()

        options_no_text = QStyleOptionViewItem(options)
        options_no_text.text = ""
        if style:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, options_no_text, painter)

        if not painter:
            return

        painter.save()
        elide_mode = _get_elide_mode(options)
        draw_alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        if geom.is_compact_row:
            if geom.title_rect and geom.title_rect.width() > 0:
                fm = painter.fontMetrics()
                elided_title = fm.elidedText(geom.title_text, elide_mode, int(geom.title_rect.width()))
                painter.setPen(options.palette.color(QPalette.ColorRole.Text))
                painter.drawText(geom.title_rect, draw_alignment, elided_title)

            if geom.team_rect and geom.team_text and geom.team_color and geom.team_rect.width() > 0:
                if geom.is_team_elided:
                    fm = painter.fontMetrics()
                    elided_team = fm.elidedText(geom.team_text, elide_mode, max(0, int(geom.team_rect.width())))
                else:
                    elided_team = geom.team_text
                painter.setPen(geom.team_color)
                painter.drawText(geom.team_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, elided_team)

            descriptors = index.data(MARKER_DESCRIPTORS_ROLE) or []
            states = index.data(MARKER_STATES_ROLE) or {}
            for desc in descriptors:
                if desc.lane_index in geom.lane_rects:
                    lane_r = geom.lane_rects[desc.lane_index]
                    st = states.get(desc.translation_key)
                    is_checked = st.checked if st else True
                    is_cached = st.cached if st else False
                    color = QColor(desc.color_key)
                    draw_shape(
                        painter,
                        shape=desc.shape,
                        target_rect=lane_r,
                        color=color,
                        is_filled=is_checked,
                        is_muted=False,
                        stroke_width=1.3,
                    )
                    if is_cached:
                        draw_cache_badge(painter, lane_r)

            if geom.overflow_rect and geom.hidden_count > 0:
                f = painter.font()
                f.setBold(True)
                painter.setFont(f)
                overflow_color = options.palette.color(QPalette.ColorRole.Highlight)
                try:
                    overflow_color = QColor(get_current_tokens().accent)
                except Exception:
                    pass
                painter.setPen(overflow_color)
                painter.drawText(geom.overflow_rect, Qt.AlignmentFlag.AlignCenter, f"+{geom.hidden_count}")

        elif geom.is_child_leaf:
            color_hex = index.data(TEAM_COLOR_ROLE) or self.team_colors.get(options.text, "#e0e0e0")
            color = QColor(color_hex)

            team_rect = geom.text_rect
            fm = painter.fontMetrics()
            elided = fm.elidedText(options.text, elide_mode, max(0, int(team_rect.width())))
            painter.setPen(color)
            painter.drawText(team_rect, draw_alignment, elided)

        painter.restore()