"""
Контроллер изменения порядка чипов и контейнер с поддержкой Drag-and-Drop.
"""

from typing import Any, List, Optional, Sequence, Tuple

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from .chip import BranchChipWidget
from .models import MIME_BRANCH_CHIP, get_focus_outline_color


class ChipReorderController:
    """Контроллер логики переупорядочивания чипов и вычисления drop-target."""

    @staticmethod
    def calc_drop_target(chips: Sequence[Any], cursor_x: int) -> Tuple[int, int]:
        """Рассчитывает целевой индекс вставки и горизонтальную координату индикатора."""
        if not chips:
            return 0, 0

        for idx, chip in enumerate(chips):
            geom = chip.geometry()
            mid_x = geom.x() + geom.width() // 2
            if cursor_x < mid_x:
                if idx == 0:
                    indicator_x = max(3, geom.x() // 2)
                else:
                    prev_geom = chips[idx - 1].geometry()
                    prev_end = prev_geom.x() + prev_geom.width()
                    indicator_x = (prev_end + geom.x()) // 2
                return idx, indicator_x

        last_geom = chips[-1].geometry()
        indicator_x = last_geom.x() + last_geom.width() + 3
        return len(chips), indicator_x

    @staticmethod
    def move_chip_relative(filter_widget: Any, branch_id: str, delta: int) -> bool:
        """Смещает чип с branch_id на delta позиций."""
        chips = filter_widget.get_chips()
        order = [c.branch_id for c in chips]
        if branch_id not in order:
            return False
        curr_idx = order.index(branch_id)
        new_idx = max(0, min(len(order) - 1, curr_idx + delta))
        if new_idx == curr_idx:
            return False
        order.pop(curr_idx)
        order.insert(new_idx, branch_id)
        filter_widget.reorder_branches(order)
        item = filter_widget._branch_items.get(branch_id)
        if item and item.chip_widget:
            filter_widget.filter_scroll.ensureWidgetVisible(item.chip_widget, 20, 0)
        return True

    @staticmethod
    def handle_chip_drop(filter_widget: Any, branch_id: str, target_index: int) -> None:
        """Обрабатывает завершение перетаскивания чипа на позицию target_index."""
        chips = filter_widget.get_chips()
        order = [c.branch_id for c in chips]
        if branch_id not in order:
            return
        old_idx = order.index(branch_id)
        if target_index > old_idx:
            target_index -= 1
        target_index = max(0, min(len(order) - 1, target_index))
        if target_index == old_idx:
            return
        order.pop(old_idx)
        order.insert(target_index, branch_id)
        filter_widget.reorder_branches(order)

    @staticmethod
    def reset_branch_order(filter_widget: Any) -> None:
        """Сбрасывает порядок чипов к исходному по умолчанию."""
        if (
            filter_widget._default_branch_order
            and filter_widget._current_branch_order != filter_widget._default_branch_order
        ):
            filter_widget.reorder_branches(list(filter_widget._default_branch_order))

    @staticmethod
    def reorder_branches(filter_widget: Any, new_order: List[str]) -> None:
        """Переставляет чипы в layout фильтра в соответствии с новым порядком new_order."""
        if new_order == filter_widget._current_branch_order:
            return

        filter_widget._current_branch_order = list(new_order)
        filter_widget.chips_container.setUpdatesEnabled(False)
        try:
            for idx, bid in enumerate(new_order):
                item = filter_widget._branch_items.get(bid)
                if item and item.chip_widget:
                    filter_widget.chips_layout.removeWidget(item.chip_widget)
                    filter_widget.chips_layout.insertWidget(
                        idx, item.chip_widget, alignment=Qt.AlignmentFlag.AlignVCenter
                    )
        finally:
            filter_widget.chips_container.setUpdatesEnabled(True)

        filter_widget._current_branch_order = [c.branch_id for c in filter_widget.get_chips()]
        filter_widget._update_tab_stops()
        filter_widget._update_reset_button_state()
        filter_widget._update_nav_buttons()
        filter_widget.branch_order_changed.emit(list(filter_widget._current_branch_order))


class ChipsContainerWidget(QWidget):
    """Контейнер для чипов веток с поддержкой Drag-and-Drop перетаскивания и индикатора вставки."""

    def __init__(self, filter_widget: Any, parent=None):
        super().__init__(parent)
        self.filter_widget = filter_widget
        self.setAcceptDrops(True)
        self._drop_indicator_x: Optional[int] = None
        self._drag_global_pos: Optional[QPoint] = None
        self._autoscroll_timer = QTimer(self)
        self._autoscroll_timer.setInterval(25)
        self._autoscroll_timer.timeout.connect(self._on_autoscroll_timeout)
        self._autoscroll_delta: int = 0

    def _get_drag_source(self, event) -> Optional[BranchChipWidget]:
        """Проверяет источник перетаскивания и корректность MIME-типа."""
        source = event.source()
        if (
            isinstance(source, BranchChipWidget)
            and source.parentWidget() is self
            and event.mimeData().hasFormat(MIME_BRANCH_CHIP)
        ):
            return source
        return None

    def _stop_autoscroll(self):
        self._autoscroll_timer.stop()
        self._autoscroll_delta = 0

    def reset_drag_state(self):
        """Сбрасывает состояние перетаскивания и останавливает автоскролл."""
        self._stop_autoscroll()
        self._drag_global_pos = None
        self._drop_indicator_x = None
        self.update()

    def _calc_drop_target(self, cursor_x: int) -> Tuple[int, int]:
        return ChipReorderController.calc_drop_target(self.filter_widget.get_chips(), cursor_x)

    def dragEnterEvent(self, event):
        if self._get_drag_source(event) is not None:
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        source = self._get_drag_source(event)
        if source is not None:
            local_pos = event.position().toPoint()
            self._drag_global_pos = self.mapToGlobal(local_pos)
            _, self._drop_indicator_x = self._calc_drop_target(local_pos.x())

            scroll_area = self.filter_widget.filter_scroll
            h_bar = scroll_area.horizontalScrollBar()
            if h_bar and h_bar.maximum() > 0:
                vp = scroll_area.viewport()
                pos_in_vp = vp.mapFromGlobal(self._drag_global_pos)
                vp_width = vp.width()
                margin = 30
                if pos_in_vp.x() < margin:
                    depth = max(1, margin - pos_in_vp.x())
                    self._autoscroll_delta = -int(depth * 0.4) - 2
                    if not self._autoscroll_timer.isActive():
                        self._autoscroll_timer.start()
                elif pos_in_vp.x() > vp_width - margin:
                    depth = max(1, pos_in_vp.x() - (vp_width - margin))
                    self._autoscroll_delta = int(depth * 0.4) + 2
                    if not self._autoscroll_timer.isActive():
                        self._autoscroll_timer.start()
                else:
                    self._stop_autoscroll()

            self.update()
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def _on_autoscroll_timeout(self):
        scroll_area = self.filter_widget.filter_scroll
        h_bar = scroll_area.horizontalScrollBar()
        if not h_bar or self._autoscroll_delta == 0:
            self._stop_autoscroll()
            return
        old_val = h_bar.value()
        new_val = max(0, min(h_bar.maximum(), old_val + self._autoscroll_delta))
        if new_val == old_val:
            self._stop_autoscroll()
            return
        h_bar.setValue(new_val)

        if self._drag_global_pos is not None:
            cursor_x = self.mapFromGlobal(self._drag_global_pos).x()
            _, self._drop_indicator_x = self._calc_drop_target(cursor_x)
            self.update()

    def dragLeaveEvent(self, event):
        self.reset_drag_state()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._stop_autoscroll()
        source = self._get_drag_source(event)
        if source is None:
            self.reset_drag_state()
            event.ignore()
            return

        try:
            branch_id = bytes(event.mimeData().data(MIME_BRANCH_CHIP)).decode("utf-8")
        except UnicodeDecodeError:
            self.reset_drag_state()
            event.ignore()
            return

        if branch_id != source.branch_id:
            self.reset_drag_state()
            event.ignore()
            return

        target_index, _ = self._calc_drop_target(int(event.position().x()))
        self.reset_drag_state()
        self.filter_widget.handle_chip_drop(branch_id, target_index)
        event.acceptProposedAction()

    def handle_external_drag_enter(self, event):
        if self._get_drag_source(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def handle_external_drag_move(self, global_pos: QPoint, event):
        source = self._get_drag_source(event)
        if source is not None:
            local_pos = self.mapFromGlobal(global_pos)
            self._drag_global_pos = global_pos
            _, self._drop_indicator_x = self._calc_drop_target(local_pos.x())

            scroll_area = self.filter_widget.filter_scroll
            h_bar = scroll_area.horizontalScrollBar()
            if h_bar and h_bar.maximum() > 0:
                vp = scroll_area.viewport()
                pos_in_vp = vp.mapFromGlobal(self._drag_global_pos)
                vp_width = vp.width()
                margin = 30
                if pos_in_vp.x() < margin:
                    depth = max(1, margin - pos_in_vp.x())
                    self._autoscroll_delta = -int(depth * 0.4) - 2
                    if not self._autoscroll_timer.isActive():
                        self._autoscroll_timer.start()
                elif pos_in_vp.x() > vp_width - margin:
                    depth = max(1, pos_in_vp.x() - (vp_width - margin))
                    self._autoscroll_delta = int(depth * 0.4) + 2
                    if not self._autoscroll_timer.isActive():
                        self._autoscroll_timer.start()
                else:
                    self._stop_autoscroll()

            self.update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def handle_external_drop(self, global_pos: QPoint, event):
        self._stop_autoscroll()
        source = self._get_drag_source(event)
        if source is None:
            self.reset_drag_state()
            event.ignore()
            return

        try:
            branch_id = bytes(event.mimeData().data(MIME_BRANCH_CHIP)).decode("utf-8")
        except UnicodeDecodeError:
            self.reset_drag_state()
            event.ignore()
            return

        if branch_id != source.branch_id:
            self.reset_drag_state()
            event.ignore()
            return

        local_pos = self.mapFromGlobal(global_pos)
        target_index, _ = self._calc_drop_target(local_pos.x())
        self.reset_drag_state()
        self.filter_widget.handle_chip_drop(branch_id, target_index)
        event.acceptProposedAction()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_indicator_x is not None:
            painter = QPainter(self)
            if not painter.isActive():
                return
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor(get_focus_outline_color()), 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            x = self._drop_indicator_x
            painter.drawLine(x, 2, x, self.height() - 2)
            painter.end()
