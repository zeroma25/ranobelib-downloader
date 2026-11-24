"""
Всплывающее меню выбора команд и сетка маркеров команд для чипа ветки.
"""

import time
from typing import Any, Optional, Tuple

from PyQt6.QtCore import QEvent, QPoint, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..branch_visual import (
    BADGE_HEIGHT,
    BADGE_PAD_H,
    BADGE_SHAPE_PREFIX,
    BADGE_SHAPE_SIZE,
    BADGE_SLACK,
    draw_badge_shape,
    draw_team_badge,
    get_team_badge_colors,
    get_team_badge_font,
    get_team_group_color,
)
from ..floating import FLOATING_SHADOW_PADDING, paint_floating_card
from ..theme import get_current_tokens
from ..utils import set_widget_property
from .models import (
    CHIP_HEIGHT,
    GRID_GAP,
    GRID_MARKER_SIZE,
    GRID_PAD,
    GRID_SINGLE_WIDTH,
    POPUP_MIN_WIDTH,
)


def _is_team_row(widget: Any) -> bool:
    """Проверяет, является ли виджет строкой команды в popup-меню."""
    return widget is not None and getattr(widget, "team_item", None) is not None


class BranchTeamsPopup(QFrame):
    """Всплывающее окно выбора команд перевода для чипа ветки."""

    SHADOW_PADDING: int = FLOATING_SHADOW_PADDING

    def __init__(self, chip: Any, parent=None):
        super().__init__(
            parent or chip,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.chip = chip
        self.setObjectName("branchTeamsMenu")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self.setMouseTracking(True)
        self.setMinimumWidth(POPUP_MIN_WIDTH)
        self.header_widget: Optional[QWidget] = None

        self.main_layout = QVBoxLayout(self)
        p = self.SHADOW_PADDING
        self.main_layout.setContentsMargins(p, p + 2, p, p + 2)
        self.main_layout.setSpacing(0)

    def paintEvent(self, event) -> None:
        """Отрисовка мягкой тени, скругленного фона и рамки всплывающего окна."""
        painter = QPainter(self)
        if not painter.isActive():
            return
        try:
            paint_floating_card(painter, self.rect(), pad=self.SHADOW_PADDING)
        finally:
            painter.end()

    def sizeHint(self) -> QSize:
        base_size = super().sizeHint()
        min_w = self.minimumWidth() if self.minimumWidth() > 0 else POPUP_MIN_WIDTH
        return QSize(max(min_w, base_size.width()), base_size.height())

    def minimumSizeHint(self) -> QSize:
        base_size = super().minimumSizeHint()
        min_w = self.minimumWidth() if self.minimumWidth() > 0 else POPUP_MIN_WIDTH
        return QSize(max(min_w, base_size.width()), base_size.height())

    def showEvent(self, event):
        self.chip._set_menu_open(True)
        super().showEvent(event)

    def _clear_hover_states(self):
        if self.chip.all_btn and hasattr(self.chip.all_btn, "set_hovered"):
            self.chip.all_btn.set_hovered(False)
        if self.chip.none_btn and hasattr(self.chip.none_btn, "set_hovered"):
            self.chip.none_btn.set_hovered(False)
        for team in self.chip.teams:
            if _is_team_row(team.container):
                team.container.set_hovered(False)

    def _update_hover_states(self, pos: QPoint):
        hovered_row = None
        all_hover = False
        none_hover = False

        if self.rect().contains(pos):
            for team in self.chip.teams:
                if _is_team_row(team.container):
                    geom = team.container.geometry()
                    if geom.top() <= pos.y() < geom.bottom():
                        hovered_row = team.container
                        break

            if self.chip.all_btn and self.chip.all_btn.isVisible() and self.chip.all_btn.isEnabled():
                all_hover = self.chip.all_btn.rect().contains(self.chip.all_btn.mapFrom(self, pos))

            if self.chip.none_btn and self.chip.none_btn.isVisible() and self.chip.none_btn.isEnabled():
                none_hover = self.chip.none_btn.rect().contains(self.chip.none_btn.mapFrom(self, pos))

        for team in self.chip.teams:
            if _is_team_row(team.container):
                team.container.set_hovered(team.container is hovered_row)

        if self.chip.all_btn and hasattr(self.chip.all_btn, "set_hovered"):
            self.chip.all_btn.set_hovered(all_hover)
        if self.chip.none_btn and hasattr(self.chip.none_btn, "set_hovered"):
            self.chip.none_btn.set_hovered(none_hover)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self._move_keyboard_focus(event.key() == Qt.Key.Key_Down)
            event.accept()
            return True
        if event.type() in (QEvent.Type.MouseMove, QEvent.Type.Enter):
            if _is_team_row(watched):
                for team in self.chip.teams:
                    if _is_team_row(team.container):
                        team.container.set_hovered(team.container is watched)
            elif watched in (self.chip.all_btn, self.chip.none_btn) or (
                self.header_widget and watched is self.header_widget
            ):
                pos = None
                if hasattr(event, "position"):
                    pos = watched.mapTo(self, event.position().toPoint())
                elif hasattr(event, "pos"):
                    pos = watched.mapTo(self, event.pos())
                if pos is not None:
                    self._update_hover_states(pos)
        elif event.type() == QEvent.Type.Leave:
            if _is_team_row(watched):
                watched.set_hovered(False)
            elif watched in (self.chip.all_btn, self.chip.none_btn):
                if hasattr(watched, "set_hovered"):
                    watched.set_hovered(False)
        return super().eventFilter(watched, event)

    def mouseMoveEvent(self, event):
        self._update_hover_states(event.pos())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._clear_hover_states()
        super().leaveEvent(event)

    def _move_keyboard_focus(self, forward: bool) -> None:
        if forward:
            self.focusNextChild()
        else:
            self.focusPreviousChild()
        focused = QApplication.focusWidget()
        if focused is not None and focused.window() == self:
            set_widget_property(focused, "keyboard_focus", True)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            if self.chip:
                self.chip.setFocus(Qt.FocusReason.ShortcutFocusReason)
                if self.chip.hasFocus():
                    set_widget_property(self.chip, "keyboard_focus", True)
            event.accept()
            return
        elif event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self._move_keyboard_focus(event.key() == Qt.Key.Key_Down)
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event):
        self.chip._last_popup_close_time = time.monotonic()
        self.chip._set_menu_open(False)
        self._clear_hover_states()
        super().hideEvent(event)


class TeamBadgeLabel(QLabel):
    """Мини-бейдж меню с той же отрисовкой, что у переводчиков в дереве глав."""

    def __init__(self, text: str, chip: Any, team_group: Tuple[str, ...], parent=None):
        super().__init__(text, parent or chip)
        self.chip = chip
        self.team_group = team_group
        self.is_active = True
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.set_active(True)

    def set_active(self, is_active: bool) -> None:
        self.is_active = is_active
        font = get_team_badge_font(self.chip.font())
        font.setStrikeOut(not is_active)
        if not is_active:
            font.setWeight(QFont.Weight.Normal)
        self.setFont(font)
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        width = (
            fm.horizontalAdvance(self.text())
            + 2 * BADGE_PAD_H + BADGE_SLACK + BADGE_SHAPE_PREFIX
        )
        height = max(BADGE_HEIGHT, fm.height())
        return QSize(int(width) + 1, int(height) + 1)

    def minimumSizeHint(self) -> QSize:
        fm = self.fontMetrics()
        ellipsis_width = max(fm.horizontalAdvance("..."), fm.horizontalAdvance("\u2026"))
        width = (
            ellipsis_width + 2 * BADGE_PAD_H + BADGE_SLACK + BADGE_SHAPE_PREFIX
        )
        return QSize(min(self.sizeHint().width(), int(width) + 1), self.sizeHint().height())

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        if not painter.isActive():
            return
        try:
            fm = self.fontMetrics()
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            badge_width = (
                fm.horizontalAdvance(self.text())
                + 2 * BADGE_PAD_H + BADGE_SLACK + BADGE_SHAPE_PREFIX
            )
            rect.setWidth(min(rect.width(), badge_width))
            prefix = BADGE_SHAPE_PREFIX if rect.width() >= 2 * BADGE_PAD_H + BADGE_SHAPE_SIZE else 0.0
            inner_width = max(0, int(rect.width() - 2 * BADGE_PAD_H - prefix))
            text = fm.elidedText(self.text(), Qt.TextElideMode.ElideRight, inner_width)
            draw_team_badge(
                painter=painter,
                badge_rect=rect,
                text=text,
                base_color=get_team_group_color(self.team_group, self.chip.team_colors),
                is_dark=get_current_tokens().is_dark,
                font=self.font(),
                marker_shape=self.chip.shape,
                is_active=self.is_active,
            )
        finally:
            painter.end()


class TeamGridWidget(QWidget):
    """Сетка цветных маркеров команд переводчиков на чипе ветки."""

    def __init__(self, chip: Any, parent: Optional[QWidget] = None):
        super().__init__(parent or chip)
        self.chip = chip
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        count = len(self.chip.teams)
        if count == 0:
            return QSize(0, 0)
        if count == 1:
            return QSize(GRID_SINGLE_WIDTH, CHIP_HEIGHT)
        cols = max(1, (count + 1) // 2)
        w = int(cols * GRID_MARKER_SIZE + max(0, cols - 1) * GRID_GAP + 2 * GRID_PAD + 0.5)
        return QSize(w, CHIP_HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event):
        teams = self.chip.teams
        if not teams:
            return
        painter = QPainter(self)
        if not painter.isActive():
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        shape = getattr(self.chip, "shape", "square")
        is_branch_checked = self.chip.isChecked()
        is_dark = get_current_tokens().is_dark

        if len(teams) == 1:
            team = teams[0]
            cx = self.width() / 2.0
            cy = self.height() / 2.0
            rect = QRectF(
                cx - GRID_MARKER_SIZE / 2.0,
                cy - GRID_MARKER_SIZE / 2.0,
                GRID_MARKER_SIZE,
                GRID_MARKER_SIZE,
            )
            color_hex = get_team_group_color(team.team_group, self.chip.team_colors)
            color = QColor(color_hex)
            draw_badge_shape(
                painter,
                shape=shape,
                target_rect=rect,
                color=color,
                outline_color=get_team_badge_colors(color_hex, is_dark)[2],
                is_filled=team.is_checked,
                is_muted=not is_branch_checked,
            )
        else:
            block_h = 2 * GRID_MARKER_SIZE + GRID_GAP
            y_start = (self.height() - block_h) / 2.0
            for idx, team in enumerate(teams):
                row = idx % 2
                col = idx // 2
                x = GRID_PAD + col * (GRID_MARKER_SIZE + GRID_GAP)
                y = y_start + row * (GRID_MARKER_SIZE + GRID_GAP)
                rect = QRectF(x, y, GRID_MARKER_SIZE, GRID_MARKER_SIZE)
                color_hex = get_team_group_color(team.team_group, self.chip.team_colors)
                color = QColor(color_hex)
                draw_badge_shape(
                    painter,
                    shape=shape,
                    target_rect=rect,
                    color=color,
                    outline_color=get_team_badge_colors(color_hex, is_dark)[2],
                    is_filled=team.is_checked,
                    is_muted=not is_branch_checked,
                )
        painter.end()
