"""
Делегат для компактного отображения строк глав и подробных переводов в дереве.
"""

from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import QEvent, QPointF, QSize, Qt
from PyQt6.QtGui import QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
    QWidget,
)

from ..branch_visual import (
    BADGE_PAD_H,
    BADGE_SHAPE_PREFIX,
    BADGE_SLACK,
    BranchVisualSpec,
)
from .geometry import (
    BRANCH_SHAPE_ROLE,
    MARKER_DESCRIPTORS_ROLE,
    MARKER_STATES_ROLE,
    TRANSLATION_KEY_ROLE,
    RowGeometry,
    TeamFontCache,
    calculate_row_geometry,
)
from .painter import draw_indicator_glyph, paint_delegate_row


class ChapterItemDelegate(QStyledItemDelegate):
    """Делегат для компактного отображения строк глав и подробных переводов."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.team_colors: Dict[str, str] = {}
        self.branch_specs: List[BranchVisualSpec] = []
        self.visible_lane_count: int = 0
        self.branch_checkboxes_visible: bool = True
        self._team_font_cache = TeamFontCache()

    def _get_cached_team_font_and_metrics(
        self, base_font: QFont
    ) -> Tuple[QFont, QFontMetrics]:
        """Возвращает кэшированные шрифт и метрики для микро-бейджа команды."""
        return self._team_font_cache.get_font_and_metrics(base_font)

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
        return calculate_row_geometry(
            option=option,
            index=index,
            widget=widget,
            branch_specs=self.branch_specs,
            visible_lane_count=self.visible_lane_count,
            team_font_cache=self._team_font_cache,
            delegate=self,
            branch_checkboxes_visible=self.branch_checkboxes_visible,
        )

    def _try_show_cache_icon_tooltip(
        self, event, view, options: QStyleOptionViewItem, index, target_widget, pos
    ) -> bool:
        """Показывает подсказку кэша только при точном наведении на иконку-декорацию."""
        cache_status = index.data(Qt.ItemDataRole.ToolTipRole) or ""
        if not cache_status:
            return False

        widget = options.widget or (self.parent() if isinstance(self.parent(), QWidget) else view)
        style = widget.style() if widget else QApplication.style()
        if not style:
            return False

        if not options.decorationSize.isValid() or options.decorationSize.isEmpty():
            if (
                widget
                and hasattr(widget, "iconSize")
                and widget.iconSize().isValid()
                and not widget.iconSize().isEmpty()
            ):
                options.decorationSize = widget.iconSize()
            else:
                pm = style.pixelMetric(QStyle.PixelMetric.PM_SmallIconSize, options, widget)
                options.decorationSize = QSize(pm, pm)

        deco_rect = style.subElementRect(
            QStyle.SubElement.SE_ItemViewItemDecoration, options, widget
        )
        if deco_rect.isValid() and deco_rect.contains(pos):
            QToolTip.showText(event.globalPos(), cache_status, target_widget, deco_rect)
            return True
        return False

    def helpEvent(self, event, view, option, index) -> bool:
        """Информативные всплывающие подсказки при наведении на маркеры или ячейку +N."""
        if not event or not view or not index.isValid():
            return False

        if event.type() == QEvent.Type.ToolTip:
            pos = event.pos()
            geom = self._calculate_geometry(option, index, view)
            target_widget = (
                view.viewport() if hasattr(view, "viewport") and view.viewport() else view
            )

            options = QStyleOptionViewItem(option)
            self.initStyleOption(options, index)

            if geom.is_compact_row:
                if self._try_show_cache_icon_tooltip(
                    event, view, options, index, target_widget, pos
                ):
                    return True

                if (
                    geom.overflow_rect
                    and geom.overflow_rect.contains(QPointF(pos))
                    and geom.hidden_count > 0
                ):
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
                        target_widget,
                        geom.overflow_rect.toRect(),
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
                            QToolTip.showText(event.globalPos(), tip, target_widget, lane_r.toRect())
                            return True

                if (
                    geom.title_rect
                    and geom.title_rect.contains(QPointF(pos))
                    and geom.is_title_elided
                ):
                    raw_title = index.data(Qt.ItemDataRole.DisplayRole) or (
                        options.text if hasattr(options, "text") else ""
                    )
                    QToolTip.showText(
                        event.globalPos(), raw_title, target_widget, geom.title_rect.toRect()
                    )
                    return True

                if (
                    geom.team_rect
                    and geom.team_rect.contains(QPointF(pos))
                    and geom.is_team_elided
                ):
                    descriptors = index.data(MARKER_DESCRIPTORS_ROLE) or []
                    raw_team = (
                        descriptors[0].team_display_name if descriptors else geom.team_text
                    )
                    QToolTip.showText(
                        event.globalPos(), raw_team, target_widget, geom.team_rect.toRect()
                    )
                    return True

            elif geom.is_child_leaf:
                if self._try_show_cache_icon_tooltip(
                    event, view, options, index, target_widget, pos
                ):
                    return True

                if geom.text_rect.contains(QPointF(pos)):
                    full_text = index.data(Qt.ItemDataRole.DisplayRole) or options.text
                    _, fm_team = self._get_cached_team_font_and_metrics(options.font)
                    has_shape = (
                        not self.branch_checkboxes_visible
                        and bool(index.data(BRANCH_SHAPE_ROLE))
                    )
                    shape_prefix = float(BADGE_SHAPE_PREFIX) if has_shape else 0.0
                    inner_w = max(
                        0.0, geom.text_rect.width() - 2.0 * BADGE_PAD_H - BADGE_SLACK - shape_prefix
                    )
                    elided = fm_team.elidedText(
                        full_text, Qt.TextElideMode.ElideRight, int(inner_w)
                    )
                    if elided != full_text:
                        QToolTip.showText(
                            event.globalPos(), full_text, target_widget, geom.text_rect.toRect()
                        )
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

        if (
            event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            pos = event.pos()
            widget = option.widget if hasattr(option, "widget") and option.widget else tree
            style = widget.style() if widget else QApplication.style()

            options = QStyleOptionViewItem(option)
            self.initStyleOption(options, index)
            if hasattr(option, "rect") and option.rect.isValid() and not option.rect.isEmpty():
                options.rect = option.rect
            elif tree and hasattr(tree, "visualRect"):
                options.rect = tree.visualRect(index)
            check_rect = style.subElementRect(
                QStyle.SubElement.SE_ItemViewItemCheckIndicator, options, widget
            )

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
                    if (
                        geom.overflow_rect
                        and geom.overflow_rect.contains(QPointF(pos))
                        and geom.hidden_count > 0
                    ):
                        item = (
                            tree.itemFromIndex(index)
                            if hasattr(tree, "itemFromIndex")
                            else None
                        )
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

    def _is_indicator_hovered(
        self,
        widget: Optional[QWidget],
        opt: QStyleOptionViewItem,
        index,
    ) -> bool:
        """Проверяет, находится ли курсор мыши непосредственно над индикатором чекбокса."""
        hovered = getattr(widget, "_hovered_indicator_index", None)
        return bool(hovered and hovered.isValid() and hovered == index)

    def _draw_indicator_glyph(
        self,
        painter: Optional[QPainter],
        option: QStyleOptionViewItem,
        index,
    ) -> None:
        """Отрисовка SVG-глифа (галочки или полоски) поверх квадрата чекбокса."""
        draw_indicator_glyph(
            painter=painter,
            option=option,
            index=index,
            widget=option.widget,
            delegate=self,
        )

    def paint(self, painter, option, index):
        """Отрисовка компактной строки главы или подробной дочерней строки."""
        geom = self._calculate_geometry(option, index, option.widget)
        paint_delegate_row(
            painter=painter,
            option=option,
            index=index,
            geom=geom,
            delegate=self,
            widget=option.widget,
        )
