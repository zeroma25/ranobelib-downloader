"""
Виджеты чипа ветки перевода, кнопок меню и строк команд.
"""

import time
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import (
    QMimeData,
    QPoint,
    QRectF,
    QSize,
    QSignalBlocker,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QDrag, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from ..resources import SVG_CHEVRON_DOWN, get_svg_icon
from ..theme import get_current_tokens, get_theme_manager
from ..utils import repolish, set_widget_property
from ..widgets import create_horizontal_separator
from .models import (
    CHIP_HEIGHT,
    MIME_BRANCH_CHIP,
    POPUP_DEBOUNCE_DELAY,
    POPUP_MIN_WIDTH,
    TeamWidgetItem,
    get_focus_outline_color,
    get_row_hover_bg_color,
)
from .popup import BranchTeamsPopup, TeamBadgeLabel, TeamGridWidget


class TeamRowWidget(QToolButton):
    """Строка команды переводчиков внутри выпадающего окна, кликабельная целиком."""

    def __init__(self, team_item: TeamWidgetItem, chip: "BranchChipWidget", parent=None):
        super().__init__(parent)
        self.team_item = team_item
        self.chip = chip
        self._hovered = False
        self._kbd_focused = False
        self.setObjectName("teamMenuItem")
        self.setCheckable(True)
        self.setChecked(team_item.is_checked)
        self.toggled.connect(self._on_toggled)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        team_name = ", ".join(team_item.team_group) if team_item.team_group else "Команда"
        self.setAccessibleName(f"Переводчик {team_name}")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 8, 4)
        layout.setSpacing(0)

        if team_item.name_label:
            team_item.name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            layout.addWidget(team_item.name_label)

    def _on_toggled(self, checked: bool):
        self.team_item.is_checked = checked
        self.chip._on_team_checkbox_changed()

    def isChecked(self) -> bool:
        return super().isChecked()

    def setChecked(self, checked: bool):
        super().setChecked(checked)

    def sizeHint(self) -> QSize:
        layout = self.layout()
        if layout:
            return layout.sizeHint()
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        if layout:
            return layout.minimumSize()
        return super().minimumSizeHint()

    def set_hovered(self, hovered: bool):
        if self._hovered != hovered:
            self._hovered = hovered
            self.update()

    def enterEvent(self, event):
        self.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.set_hovered(False)
        super().leaveEvent(event)

    def focusInEvent(self, event):
        self._kbd_focused = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._kbd_focused = False
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        elif event.key() == Qt.Key.Key_Down:
            self.focusNextChild()
            event.accept()
            return
        elif event.key() == Qt.Key.Key_Up:
            self.focusPreviousChild()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        keyboard_focus = self.property("keyboard_focus") == "true"
        if self._hovered or keyboard_focus:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor(get_row_hover_bg_color()))
            painter.setPen(Qt.PenStyle.NoPen)
            hover_rect = QRectF(self.rect()).adjusted(2.5, 1.5, -2.5, -1.5)
            painter.drawRoundedRect(hover_rect, 3, 3)
            if keyboard_focus:
                painter.setPen(QColor(get_focus_outline_color()))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(hover_rect, 3, 3)
            painter.end()
        super().paintEvent(event)


class ChipMenuButton(QToolButton):
    """Кнопка выпадающего меню переводчиков в чипе с надежным отслеживанием ховера."""

    def __init__(self, chip: "BranchChipWidget", parent=None):
        super().__init__(parent)
        self.chip = chip
        self._hovered = False
        self.setObjectName("branchChipMenuBtn")
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_hovered(self, hovered: bool):
        if self._hovered != hovered:
            self._hovered = hovered
            set_widget_property(self, "btn_hovered", hovered)

    def enterEvent(self, event):
        self.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.set_hovered(False)
        super().leaveEvent(event)


class QuickMenuButton(QPushButton):
    """Кнопка быстрых действий в меню переводчиков с надежным отслеживанием ховера."""

    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self._hovered = False
        self.setObjectName("menuQuickBtn")
        self.setFixedHeight(20)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def set_hovered(self, hovered: bool):
        if not self.isEnabled():
            hovered = False
        if self._hovered != hovered:
            self._hovered = hovered
            set_widget_property(self, "btn_hovered", hovered)

    def enterEvent(self, event):
        self.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.set_hovered(False)
        super().leaveEvent(event)

    def focusInEvent(self, event):
        is_kbd = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        set_widget_property(self, "kbd_focus", is_kbd)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        set_widget_property(self, "kbd_focus", False)
        super().focusOutEvent(event)


class BranchChipWidget(QToolButton):
    """Виджет чипа ветки перевода с выпадающим меню переводчиков."""

    filters_changed = pyqtSignal()
    solo_requested = pyqtSignal(str)

    def __init__(
        self,
        branch_id: str,
        branch_info: Dict[str, Any],
        team_groups: List[Tuple[str, ...]],
        team_colors: Dict[str, str],
        shape: str = "square",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("branchChip")
        self.setCheckable(True)
        self.setChecked(True)
        self.toggled.connect(self._on_branch_state_changed)
        self.setProperty("active", "true")
        self.setProperty("menu_open", "false")
        self.branch_id = branch_id
        self.branch_info = branch_info
        self.team_groups = list(team_groups) if team_groups else [("Неизвестный",)]
        self.team_colors = team_colors
        self.shape = shape
        self.teams: List[TeamWidgetItem] = []
        self.popup: Optional[BranchTeamsPopup] = None
        self.all_btn: Optional[QuickMenuButton] = None
        self.none_btn: Optional[QuickMenuButton] = None
        self._last_popup_close_time = 0.0
        self._drag_start_pos: Optional[QPoint] = None
        self._press_modifiers = Qt.KeyboardModifier.NoModifier
        self._is_dragging: bool = False

        self.setFixedHeight(CHIP_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._setup_ui()

    def isChecked(self) -> bool:
        return super().isChecked()

    def setChecked(self, checked: bool):
        super().setChecked(checked)

    def sizeHint(self) -> QSize:
        layout = self.layout()
        if layout:
            return layout.sizeHint()
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        if layout:
            return layout.minimumSize()
        return super().minimumSizeHint()

    def _setup_ui(self):
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 1, 3, 1)
        layout.setSpacing(5)

        branch_name = self.branch_info.get("name", f"Ветка {self.branch_id}")

        self.name_label = QLabel(branch_name)
        self.name_label.setObjectName("branchChipTitle")
        self.name_label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.name_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        font = self.name_label.font()
        font.setBold(True)
        self.name_label.setFont(font)
        self.name_label.setContentsMargins(0, 0, 2, 0)
        layout.addWidget(self.name_label, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.popup = BranchTeamsPopup(self)
        self._populate_teams_popup()

        self.grid_widget = TeamGridWidget(self)
        layout.addWidget(self.grid_widget, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.menu_button = ChipMenuButton(self)
        self.menu_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.menu_button.setFixedSize(20, 20)
        self.menu_button.setIcon(get_svg_icon(SVG_CHEVRON_DOWN))
        self.menu_button.setIconSize(QSize(12, 12))
        self.menu_button.setText("")
        self.menu_button.clicked.connect(lambda: self._toggle_teams_popup())
        layout.addWidget(self.menu_button, alignment=Qt.AlignmentFlag.AlignVCenter)

        self._update_shadow_effect()
        try:
            get_theme_manager().theme_changed.connect(self._on_theme_changed)
        except Exception:
            pass

        self._update_menu_button_text()
        self._update_chip_tooltip()
        self._update_active_property(True)
        self._update_empty_property(False)

    def _update_shadow_effect(self) -> None:
        """Настраивает мягкую тень чипа."""
        shadow = self.graphicsEffect()
        if not isinstance(shadow, QGraphicsDropShadowEffect):
            shadow = QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(6)
            shadow.setOffset(0, 1)
            self.setGraphicsEffect(shadow)
        is_dark = True
        try:
            is_dark = get_current_tokens().is_dark
        except Exception:
            pass
        shadow.setColor(QColor(0, 0, 0, 70 if is_dark else 35))

    def _on_theme_changed(self, mode: str, effective: str, tokens: Any) -> None:
        self._update_shadow_effect()
        if self.menu_button:
            self.menu_button.setIcon(get_svg_icon(SVG_CHEVRON_DOWN))
        self._update_team_styles()

    def mouseMoveEvent(self, event):
        if self.menu_button and self.menu_button.width() > 0:
            is_btn = event.pos().x() >= self.menu_button.x()
            self.menu_button.set_hovered(is_btn)
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        if (
            event.buttons() & Qt.MouseButton.LeftButton
            and self._drag_start_pos is not None
            and not self._is_dragging
        ):
            threshold = QApplication.startDragDistance()
            if (event.pos() - self._drag_start_pos).manhattanLength() >= threshold:
                self.setDown(False)
                self._start_drag()
                return

        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.menu_button:
            self.menu_button.set_hovered(False)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        super().leaveEvent(event)

    def focusInEvent(self, event):
        is_kbd = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        set_widget_property(self, "kbd_focus", is_kbd)

        if is_kbd:
            p = self.parent()
            while p:
                if isinstance(p, QScrollArea):
                    p.ensureWidgetVisible(self, 20, 0)
                    break
                p = p.parent()

        super().focusInEvent(event)

    def focusOutEvent(self, event):
        set_widget_property(self, "kbd_focus", False)
        super().focusOutEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if (
                self.menu_button
                and self.menu_button.width() > 0
                and event.pos().x() >= self.menu_button.x()
            ):
                self._toggle_teams_popup()
                event.accept()
                return

            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self._press_modifiers = event.modifiers()
                self._drag_start_pos = None
                event.accept()
                return

            self._drag_start_pos = event.pos()
            self._press_modifiers = event.modifiers()
            super().mousePressEvent(event)
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_dragging:
                self.setDown(False)
                self._drag_start_pos = None
                self._press_modifiers = Qt.KeyboardModifier.NoModifier
                event.accept()
                return

            if self._press_modifiers & Qt.KeyboardModifier.ControlModifier:
                self._drag_start_pos = None
                self._press_modifiers = Qt.KeyboardModifier.NoModifier
                if self.rect().contains(event.pos()):
                    self.solo_requested.emit(self.branch_id)
                event.accept()
                return

            self._drag_start_pos = None
            self._press_modifiers = Qt.KeyboardModifier.NoModifier
            super().mouseReleaseEvent(event)
            return
        super().mouseReleaseEvent(event)

    def _start_drag(self):
        self._is_dragging = True
        set_widget_property(self, "dragging", True)
        repolish(self)

        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_BRANCH_CHIP, self.branch_id.encode("utf-8"))
        drag.setMimeData(mime)

        pixmap = self.grab()
        transparent_pixmap = QPixmap(pixmap.size())
        transparent_pixmap.setDevicePixelRatio(pixmap.devicePixelRatio())
        transparent_pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(transparent_pixmap)
        p.setOpacity(0.7)
        p.drawPixmap(0, 0, pixmap)
        p.end()

        drag.setPixmap(transparent_pixmap)
        hotspot = (
            self._drag_start_pos
            if self._drag_start_pos is not None
            else self.rect().center()
        )
        drag.setHotSpot(hotspot)

        try:
            drag.exec(
                Qt.DropAction.MoveAction | Qt.DropAction.CopyAction,
                Qt.DropAction.MoveAction,
            )
        finally:
            self._is_dragging = False
            self._drag_start_pos = None
            self._press_modifiers = Qt.KeyboardModifier.NoModifier
            self.setDown(False)
            set_widget_property(self, "dragging", False)
            repolish(self)

    def _get_filter_widget(self) -> Optional[Any]:
        p = self.parent()
        if p and hasattr(p, "filter_widget"):
            return p.filter_widget
        while p:
            if hasattr(p, "move_chip_relative"):
                return p
            p = p.parent()
        return None

    def focusNextPrevChild(self, forward: bool) -> bool:
        filter_widget = self._get_filter_widget()
        if filter_widget:
            chips = filter_widget.get_chips()
            if chips:
                anchor = chips[0]
                target = anchor.nextInFocusChain() if forward else anchor.previousInFocusChain()
                while target is not anchor:
                    if (
                        not filter_widget.isAncestorOf(target)
                        and target.isVisible()
                        and target.isEnabled()
                        and target.focusPolicy() & Qt.FocusPolicy.TabFocus
                    ):
                        reason = Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason
                        target.setFocus(reason)
                        return True
                    target = target.nextInFocusChain() if forward else target.previousInFocusChain()
                return False
        return super().focusNextPrevChild(forward)

    def keyPressEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.key() == Qt.Key.Key_Left:
                filter_widget = self._get_filter_widget()
                if filter_widget and filter_widget.move_chip_relative(self.branch_id, -1):
                    self.setFocus(Qt.FocusReason.ShortcutFocusReason)
                    event.accept()
                    return
            elif event.key() == Qt.Key.Key_Right:
                filter_widget = self._get_filter_widget()
                if filter_widget and filter_widget.move_chip_relative(self.branch_id, 1):
                    self.setFocus(Qt.FocusReason.ShortcutFocusReason)
                    event.accept()
                    return

        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            filter_widget = self._get_filter_widget()
            if filter_widget:
                chips = [chip for chip in filter_widget.get_chips() if chip.isVisible() and chip.isEnabled()]
                if self in chips and not event.modifiers():
                    delta = -1 if event.key() == Qt.Key.Key_Left else 1
                    target = chips[(chips.index(self) + delta) % len(chips)]
                    target.setFocus(Qt.FocusReason.ShortcutFocusReason)
                    set_widget_property(target, "keyboard_focus", True)
                event.accept()
                return

        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        elif event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Menu):
            if self.menu_button:
                self._toggle_teams_popup(from_keyboard=True)
                event.accept()
                return
        super().keyPressEvent(event)

    def _populate_teams_popup(self):
        if not self.popup:
            return

        if len(self.team_groups) > 1:
            header_widget = QWidget()
            header_widget.setObjectName("menuHeaderWidget")
            header_widget.setMouseTracking(True)
            header_widget.installEventFilter(self.popup)
            self.popup.header_widget = header_widget
            header_layout = QHBoxLayout(header_widget)
            header_layout.setContentsMargins(6, 4, 6, 4)
            header_layout.setSpacing(6)

            self.all_btn = QuickMenuButton("Выбрать все")
            self.all_btn.clicked.connect(self._select_all_teams)
            self.all_btn.installEventFilter(self.popup)

            self.none_btn = QuickMenuButton("Снять все")
            self.none_btn.clicked.connect(self._deselect_all_teams)
            self.none_btn.installEventFilter(self.popup)

            header_layout.addWidget(self.all_btn)
            header_layout.addWidget(self.none_btn)
            header_layout.addStretch()

            self.popup.main_layout.addWidget(header_widget)

            separator = create_horizontal_separator()
            self.popup.main_layout.addWidget(separator)

        for group_tuple in self.team_groups:
            display_name = ", ".join(group_tuple)
            name_lbl = TeamBadgeLabel(display_name, self, tuple(sorted(group_tuple)))

            team_item = TeamWidgetItem(
                container=None,
                name_label=name_lbl,
                team_group=tuple(sorted(group_tuple)),
                is_checked=True,
                chip=self,
            )

            row_widget = TeamRowWidget(team_item, self)
            row_widget.installEventFilter(self.popup)
            team_item.container = row_widget
            self.popup.main_layout.addWidget(row_widget)
            self.teams.append(team_item)

    def _toggle_teams_popup(self, from_keyboard: bool = False):
        if not self.popup:
            return
        if self.popup.isVisible():
            self.popup.hide()
            return
        if time.monotonic() - self._last_popup_close_time < POPUP_DEBOUNCE_DELAY:
            return
        self._show_teams_popup(from_keyboard=from_keyboard)

    def _show_teams_popup(self, from_keyboard: bool = False):
        if not self.popup:
            return

        chip_pos = self.mapToGlobal(QPoint(0, self.height() + 2))

        screen = self.screen()
        if screen:
            screen_geom = screen.availableGeometry()
            popup_max_width = max(1, screen_geom.width() - 20)
            popup_max_height = max(1, screen_geom.height() - 40)
            popup_min_width = min(POPUP_MIN_WIDTH, popup_max_width)
            self.popup.setMinimumWidth(popup_min_width)
            self.popup.setMaximumWidth(popup_max_width)
            self.popup.setMaximumHeight(popup_max_height)
            popup_size = self.popup.sizeHint()
            popup_width = min(max(popup_min_width, popup_size.width()), popup_max_width)
            popup_height = min(popup_size.height(), popup_max_height)
            self.popup.resize(popup_width, popup_height)

            pad = self.popup.SHADOW_PADDING
            x = chip_pos.x() - pad
            if x + popup_width > screen_geom.right():
                x = max(screen_geom.left() + 5, screen_geom.right() - popup_width - 5)
            if x < screen_geom.left() + 5:
                x = screen_geom.left() + 5

            y = chip_pos.y() - pad
            if y + popup_height > screen_geom.bottom():
                y = max(
                    screen_geom.top() + 5,
                    chip_pos.y() - self.height() - popup_height - 4,
                )

            self.popup.move(x, y)
        else:
            self.popup.move(chip_pos.x() - self.popup.SHADOW_PADDING, chip_pos.y() - self.popup.SHADOW_PADDING)

        self.popup.show()
        self.popup.raise_()

        if from_keyboard:
            for team in self.teams:
                row = team.container
                if isinstance(row, TeamRowWidget) and row.isVisible() and row.isEnabled():
                    row.setFocus(Qt.FocusReason.ShortcutFocusReason)
                    if row.hasFocus():
                        set_widget_property(row, "keyboard_focus", True)
                    break

    def hideEvent(self, event):
        if self.popup and self.popup.isVisible():
            self.popup.hide()
        super().hideEvent(event)

    @property
    def _is_single_matching_team(self) -> bool:
        if len(self.teams) != 1:
            return False
        branch_name = self.branch_info.get("name", "")
        branch_teams = {t.strip() for t in branch_name.split(",") if t.strip()}
        item_teams = set(self.teams[0].team_group)
        return bool(branch_teams and branch_teams == item_teams)

    def _update_chip_tooltip(self):
        branch_name = self.branch_info.get("name", f"Ветка {self.branch_id}")
        total_count = len(self.teams)
        checked_count = sum(1 for t in self.teams if t.is_checked)
        state_str = "включена" if self.isChecked() else "выключена"
        tooltip_lines = [f"Ветка {branch_name}: {state_str}"]

        if not self._is_single_matching_team:
            if self.teams:
                team_names = list(dict.fromkeys(t for item in self.teams for t in item.team_group if t))
            elif self.team_groups:
                team_names = list(dict.fromkeys(t for group in self.team_groups for t in group if t))
            else:
                team_names = self.branch_info.get("team_names", [])
            if team_names:
                tooltip_lines.append(f"Переводчики: {', '.join(team_names)}")

        tooltip_lines.append(f"Выбрано переводчиков: {checked_count} из {total_count}")

        chapter_count = self.branch_info.get("chapter_count", 0)
        if chapter_count > 0:
            tooltip_lines.append(f"Глав: {chapter_count}")

        self.setToolTip("\n".join(tooltip_lines))
        self.setAccessibleName(f"Ветка {branch_name}, {state_str}, выбрано групп {checked_count} из {total_count}")

    def _update_menu_button_text(self):
        if not self.menu_button or not self.teams:
            return
        self.menu_button.setText("")
        self.menu_button.setIcon(get_svg_icon(SVG_CHEVRON_DOWN))
        branch_name = self.branch_info.get("name", f"Ветка {self.branch_id}")
        total_count = len(self.teams)
        checked_count = sum(1 for t in self.teams if t.is_checked)
        self.menu_button.setAccessibleName(
            f"Переводчики ветки {branch_name}: выбрано {checked_count} из {total_count}"
        )
        self._update_chip_tooltip()
        if hasattr(self, "grid_widget"):
            self.grid_widget.update()

    def _select_all_teams(self):
        changed = False
        for team in self.teams:
            if not team.is_checked:
                if team.container:
                    with QSignalBlocker(team.container):
                        team.container.setChecked(True)
                team.is_checked = True
                changed = True
        if changed:
            self._on_team_checkbox_changed()

    def _deselect_all_teams(self):
        changed = False
        for team in self.teams:
            if team.is_checked:
                if team.container:
                    with QSignalBlocker(team.container):
                        team.container.setChecked(False)
                team.is_checked = False
                changed = True
        if changed:
            self._on_team_checkbox_changed()

    def _on_branch_state_changed(self, is_checked: bool):
        if self.all_btn:
            self.all_btn.setEnabled(is_checked)
        if self.none_btn:
            self.none_btn.setEnabled(is_checked)

        for team in self.teams:
            if team.is_menu_item and team.container:
                team.container.setEnabled(is_checked)

        self._update_active_property(is_checked)
        self._update_chip_tooltip()
        if hasattr(self, "grid_widget"):
            self.grid_widget.update()
        self._on_team_checkbox_changed()

    def _update_empty_property(self, is_empty: bool) -> None:
        """Обновляет свойство empty и реполишит дочерние виджеты, чтобы CSS применился немедленно."""
        prev = self.property("empty")
        set_widget_property(self, "empty", is_empty)
        if self.property("empty") != prev:
            repolish(self.name_label)
            repolish(self.menu_button)

    def _update_team_styles(self) -> None:
        """Обновляет визуальное оформление элементов команд без испускания сигналов изменения фильтров."""
        self._update_menu_button_text()

        branch_is_active = self.isChecked()
        has_active_teams = any(t.is_checked for t in self.teams) if self.teams else True
        is_empty = branch_is_active and not has_active_teams
        self._update_empty_property(is_empty)

        for team in self.teams:
            team.name_label.set_active(team.is_checked and branch_is_active)

        if hasattr(self, "grid_widget"):
            self.grid_widget.update()

    def _on_team_checkbox_changed(self, *args):
        self._update_team_styles()
        self.filters_changed.emit()

    def _set_menu_open(self, is_open: bool):
        set_widget_property(self, "menu_open", is_open)
        repolish(self.menu_button)

    def _update_active_property(self, active: bool):
        prev = self.property("active")
        set_widget_property(self, "active", active)
        if self.property("active") != prev:
            repolish(self.name_label)
            repolish(self.menu_button)
