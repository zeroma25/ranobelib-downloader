"""
Делегат для компактного отображения строк глав и подробных переводов в дереве.
"""

from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import QEvent, QPointF, QSize, Qt
from PyQt6.QtGui import QFont, QFontMetrics
from PyQt6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
    QWidget,
)

from ..branch_visual import BranchVisualSpec, MarkerDescriptor, MarkerState
from .geometry import (
    BRANCH_ID_ROLE,
    MARKER_DESCRIPTORS_ROLE,
    MARKER_STATES_ROLE,
    TRANSLATION_KEY_ROLE,
    RowGeometry,
    TeamFontCache,
    calculate_row_geometry,
)
from .painter import paint_delegate_row


class ChapterItemDelegate(QStyledItemDelegate):
    """Делегат для компактного отображения строк глав и подробных переводов."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.team_colors: Dict[str, str] = {}
        self.branch_specs: List[BranchVisualSpec] = []
        self.visible_lane_count: int = 0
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
        """Установка спецификаций активных веток в порядке приоритета."""
        self.branch_specs = list(specs)

    def set_visible_lane_count(self, count: int):
        """Установка рассчитанной виджетом ChapterTree вместимости ряда маркеров."""
        self.visible_lane_count = max(0, count)

    def _view_widget(self, widget=None):
        """Использует дерево как контекст даже для событий, пришедших с viewport."""
        widget = widget if widget is not None else self.parent()
        if widget is not None and not hasattr(widget, "isExpanded") and hasattr(widget, "parentWidget"):
            owner = widget.parentWidget()
            if owner is not None and hasattr(owner, "isExpanded"):
                return owner
        return widget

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
            widget=self._view_widget(widget),
            branch_specs=self.branch_specs,
            visible_lane_count=self.visible_lane_count,
            team_font_cache=self._team_font_cache,
            delegate=self,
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

    def _translation_tooltip(
        self,
        index,
        descriptor: Optional[MarkerDescriptor] = None,
        state: Optional[MarkerState] = None,
    ) -> str:
        """Одинаковая информация о переводе для сводки и бейджа раскрытой главы."""
        branch_id = descriptor.branch_id if descriptor else str(index.data(BRANCH_ID_ROLE) or "")
        branch_name = descriptor.branch_name if descriptor else ""
        if not branch_name:
            spec = next((spec for spec in self.branch_specs if spec.branch_id == branch_id), None)
            branch_name = spec.branch_name if spec and spec.branch_name else f"Ветка {branch_id}"
        team_name = descriptor.team_display_name if descriptor else index.data(Qt.ItemDataRole.DisplayRole) or ""
        raw_state = index.data(Qt.ItemDataRole.CheckStateRole)
        checked = state.checked if state else raw_state in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
        cached = state.cached if state else bool(index.data(Qt.ItemDataRole.ToolTipRole))
        return (
            f"Ветка: {branch_name}\n"
            f"Переводчики: {team_name}\n"
            f"Статус: {'Отмечено' if checked else 'Не отмечено'}\n"
            f"Кэш: {'Сохранено в кэш' if cached else 'Не кэшировано'}"
        )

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
                    QToolTip.showText(
                        event.globalPos(),
                        f"Скрытых переводов: {geom.hidden_count}\nНажмите, чтобы раскрыть переводы",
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
                            tip = self._translation_tooltip(index, desc, states.get(desc.translation_key))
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

            elif geom.is_child_leaf:
                if self._try_show_cache_icon_tooltip(
                    event, view, options, index, target_widget, pos
                ):
                    return True

            if geom.team_rect and geom.team_rect.contains(QPointF(pos)):
                descriptor_index = index if index.data(MARKER_DESCRIPTORS_ROLE) is not None else index.parent()
                descriptors = descriptor_index.data(MARKER_DESCRIPTORS_ROLE) or []
                states = descriptor_index.data(MARKER_STATES_ROLE) or {}
                key = index.data(TRANSLATION_KEY_ROLE)
                descriptor = next((desc for desc in descriptors if desc.translation_key == key), None)
                state = None if geom.is_child_leaf else states.get(key)
                tip = self._translation_tooltip(index, descriptor, state)
                QToolTip.showText(event.globalPos(), tip, target_widget, geom.team_rect.toRect())
                return True

            QToolTip.hideText()
            event.ignore()
            return False

        return super().helpEvent(event, view, option, index)

    def editorEvent(self, event, model, option, index):
        """Обычные чекбоксы управляют выбором, ячейка +N раскрывает переводы."""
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
                        if item and item.childCount() > 0:
                            item.setExpanded(True)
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
