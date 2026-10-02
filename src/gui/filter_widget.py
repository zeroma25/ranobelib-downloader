"""
Виджет для отображения фильтров веток и команд переводчиков в виде горизонтальных чипов
"""

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt6.QtCore import (
    QByteArray,
    QEvent,
    QMimeData,
    QPoint,
    QRectF,
    QSignalBlocker,
    QSize,
    QTimer,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QDrag, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..branches import branch_sort_key
from .branch_visual import (
    BADGE_PAD_H,
    BADGE_RADIUS,
    BRANCH_SHAPES,
    draw_shape,
    get_team_badge_colors,
    get_team_group_color,
)
from .resources import (
    SVG_CHEVRON_DOWN,
    SVG_CHEVRON_LEFT,
    SVG_CHEVRON_RIGHT,
    SVG_RESET_ORDER,
    SVG_TRANSLATE,
    get_svg_icon,
)
from .theme import get_current_tokens, get_theme_manager
from .utils import repolish, set_widget_property
from .widgets import PANEL_BAR_HEIGHT, create_horizontal_separator

TOOLTIP_CHIPS_HELP = (
    "Ветки перевода\n"
    "• ЛКМ — включить/выключить ветку\n"
    "• Drag & Drop — перетаскивание для изменения приоритета ветки\n"
    "• Ctrl + ← / → — переместить выбранную ветку влево/вправо\n"
    "• Ctrl + ЛКМ — выбрать только эту ветку (solo-режим)\n"
    "• Меню чипа (▾) или ↓ — меню фильтрация переводчиков ветки"
)
TOOLTIP_RESET_ORDER = "Сбросить порядок веток по умолчанию"

TEAM_COLORS = [
    "#ff6b6b",
    "#739dff",
    "#51cf66",
    "#bc8d00",
    "#cc5de8",
    "#22b8cf",
    "#f06595",
    "#6da412",
    "#ff922b",
    "#20c997",
    "#a78bfa",
    "#e8590c",
    "#13a3b6",
    "#f44cc1",
    "#da77f2",
    "#18a87e",
]

def get_focus_outline_color() -> str:
    return get_current_tokens().accent


def get_row_hover_bg_color() -> str:
    return get_current_tokens().row_hover_bg


def get_disabled_chip_text_color() -> str:
    return get_current_tokens().text_disabled


def get_disabled_popup_text_color() -> str:
    return get_current_tokens().text_disabled


def get_team_badge_stylesheet(
    base_color: Any,
    is_dark: bool,
    font_pt: Optional[float] = None,
) -> str:
    """Генерирует QSS стиль для микро-бейджа команды с адаптивным размером шрифта."""
    bg, border, text = get_team_badge_colors(base_color, is_dark)
    if font_pt is None:
        try:
            base_pt = QApplication.font().pointSizeF()
            font_pt = max(6.0, base_pt - 0.5) if base_pt > 0 else 8.5
        except Exception:
            font_pt = 8.5

    return (
        f"color: {text.name(QColor.NameFormat.HexRgb)}; "
        f"background-color: rgba({bg.red()}, {bg.green()}, {bg.blue()}, {bg.alphaF():.2f}); "
        f"border: 1px solid rgba({border.red()}, {border.green()}, {border.blue()}, {border.alphaF():.2f}); "
        f"border-radius: {int(BADGE_RADIUS)}px; "
        f"padding: 1px {int(BADGE_PAD_H)}px; "
        f"font-weight: 500; "
        f"font-size: {font_pt:.1f}pt;"
    )


def get_disabled_team_badge_stylesheet(font_pt: Optional[float] = None) -> str:
    """Генерирует QSS стиль для отключённого микро-бейджа команды с адаптивным размером шрифта."""
    disabled_color = get_disabled_popup_text_color()
    if font_pt is None:
        try:
            base_pt = QApplication.font().pointSizeF()
            font_pt = max(6.0, base_pt - 0.5) if base_pt > 0 else 8.5
        except Exception:
            font_pt = 8.5

    return (
        f"color: {disabled_color}; "
        f"text-decoration: line-through; "
        f"font-style: normal; "
        f"background-color: transparent; "
        f"border: 1px solid transparent; "
        f"border-radius: {int(BADGE_RADIUS)}px; "
        f"padding: 1px {int(BADGE_PAD_H)}px; "
        f"font-weight: normal; "
        f"font-size: {font_pt:.1f}pt;"
    )

CHIP_HEIGHT = 26
FILTER_BAR_HEIGHT = 30
FILTER_BUTTON_SIZE = 24
FILTER_BUTTON_ICON_SIZE = 18
FADE_BUTTON_WIDTH = 38
NAV_BUTTON_HIT_WIDTH = 20
NAV_BUTTON_ICON_SIZE = 18
SCROLL_STEP = 160
POPUP_DEBOUNCE_DELAY = 0.25
POPUP_MIN_WIDTH = 160
MIME_BRANCH_CHIP = "application/x-branch-chip-id"

GRID_MARKER_SIZE = 7.5
GRID_GAP = 2.0
GRID_PAD = 2.0
GRID_SINGLE_WIDTH = 12


@dataclass
class TeamWidgetItem:
    """Внутреннее UI-состояние одной группы-команды."""

    name_label: QLabel
    original_stylesheet: str
    team_group: Tuple[str, ...]
    container: Optional[QWidget] = None
    is_checked: bool = True
    chip: Optional["BranchChipWidget"] = None

    @property
    def is_menu_item(self) -> bool:
        """True, если элемент находится внутри выпадающего меню (строка), а не на панели чипов."""
        return self.container is not None

    def isChecked(self) -> bool:
        return self.is_checked

    def setChecked(self, checked: bool):
        if self.is_checked != checked:
            self.is_checked = checked
            if self.container and self.container.isChecked() != checked:
                self.container.setChecked(checked)
            else:
                if self.chip:
                    self.chip._on_team_checkbox_changed()


@dataclass
class BranchWidgetItem:
    """Внутреннее UI-состояние одной ветки перевода и её команд."""

    branch_id: str
    teams: List[TeamWidgetItem] = field(default_factory=list)
    chip_widget: Optional["BranchChipWidget"] = None

    @property
    def is_checked(self) -> bool:
        return self.chip_widget.isChecked() if self.chip_widget else True

    def isChecked(self) -> bool:
        return self.is_checked

    def setChecked(self, checked: bool):
        if self.chip_widget:
            self.chip_widget.setChecked(checked)


class FilterScrollArea(QScrollArea):
    """QScrollArea для горизонтального ряда чипов с поддержкой прокрутки колесом мыши."""

    def wheelEvent(self, event):
        h_bar = self.horizontalScrollBar()
        if not h_bar or h_bar.maximum() <= 0:
            event.ignore()
            return

        delta_y = event.angleDelta().y()
        delta_x = event.angleDelta().x()

        scroll_delta = -delta_y if delta_y != 0 else delta_x
        if scroll_delta != 0:
            lines = QApplication.wheelScrollLines() if QApplication.instance() else 3
            multiplier = max(1, lines) / 3.0
            step = int(scroll_delta * multiplier)
            old_val = h_bar.value()
            new_val = max(0, min(h_bar.maximum(), old_val + step))
            if new_val != old_val:
                h_bar.setValue(new_val)
                event.accept()
                return

        event.ignore()


class ScrollFadeSmokeOverlay(QWidget):
    """Визуальный оверлей полупрозрачного затухания («дымка»)."""

    def __init__(self, direction: str, parent=None):
        super().__init__(parent)
        self.direction = direction
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def paintEvent(self, event):
        painter = QPainter(self)
        if not painter.isActive():
            return

        rect = self.rect()
        w = float(rect.width())
        if w <= 0:
            painter.end()
            return

        tokens = get_current_tokens()
        bg_hex = getattr(tokens, "surface_content", "#1c1c1c")
        bg_color = QColor(bg_hex)
        r, g, b = bg_color.red(), bg_color.green(), bg_color.blue()

        gradient = QLinearGradient(0.0, 0.0, w, 0.0)
        if self.direction == "left":
            gradient.setColorAt(0.0, QColor(r, g, b, 255))
            gradient.setColorAt(0.10, QColor(r, g, b, 255))
            gradient.setColorAt(0.35, QColor(r, g, b, 230))
            gradient.setColorAt(0.70, QColor(r, g, b, 100))
            gradient.setColorAt(1.0, QColor(r, g, b, 0))
        else:
            gradient.setColorAt(0.0, QColor(r, g, b, 0))
            gradient.setColorAt(0.30, QColor(r, g, b, 100))
            gradient.setColorAt(0.65, QColor(r, g, b, 230))
            gradient.setColorAt(0.90, QColor(r, g, b, 255))
            gradient.setColorAt(1.0, QColor(r, g, b, 255))

        painter.fillRect(rect, gradient)
        painter.end()


class ScrollFadeNavButton(QToolButton):
    """Навигационная кнопка со стрелкой прокрутки поверх края панели над ScrollFadeSmokeOverlay."""

    def __init__(self, direction: str, parent=None):
        super().__init__(parent)
        self.direction = direction
        self.setObjectName("filterNavBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAutoRepeat(True)
        self.setAutoRepeatDelay(350)
        self.setAutoRepeatInterval(90)
        self.setToolTip("Прокрутить влево" if direction == "left" else "Прокрутить вправо")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setAcceptDrops(True)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def wheelEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "filter_scroll"):
            parent.filter_scroll.wheelEvent(event)
        else:
            super().wheelEvent(event)

    def dragEnterEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "chips_container"):
            parent.chips_container.handle_external_drag_enter(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "chips_container"):
            global_pos = self.mapToGlobal(event.position().toPoint())
            parent.chips_container.handle_external_drag_move(global_pos, event)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "chips_container"):
            parent.chips_container.reset_drag_state()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        parent = self.parent()
        if parent and hasattr(parent, "chips_container"):
            global_pos = self.mapToGlobal(event.position().toPoint())
            parent.chips_container.handle_external_drop(global_pos, event)
        else:
            event.ignore()

    def paintEvent(self, event):
        painter = QPainter(self)
        if not painter.isActive():
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = self.rect()
        w = float(rect.width())
        h = float(rect.height())
        if w <= 0 or h <= 0:
            painter.end()
            return

        tokens = get_current_tokens()

        is_hovered = self.underMouse()
        arrow_color = (
            getattr(tokens, "text_primary", "#ffffff")
            if is_hovered
            else getattr(tokens, "text_secondary", "#888888")
        )

        icon_size = NAV_BUTTON_ICON_SIZE
        y = (h - icon_size) / 2.0
        if self.direction == "left":
            x = (w - icon_size) / 2.0 - 1.0
            svg_data = SVG_CHEVRON_LEFT
        else:
            x = (w - icon_size) / 2.0 + 1.0
            svg_data = SVG_CHEVRON_RIGHT

        themed_svg = svg_data.replace('stroke="#888888"', f'stroke="{arrow_color}"')
        renderer = QSvgRenderer(QByteArray(themed_svg.encode("utf-8")))
        renderer.render(painter, QRectF(x, y, icon_size, icon_size))
        painter.end()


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
        layout.addStretch()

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
        if self._hovered or self._kbd_focused:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor(get_row_hover_bg_color()))
            painter.setPen(Qt.PenStyle.NoPen)
            hover_rect = self.rect().adjusted(2, 0, -2, 0)
            painter.drawRoundedRect(hover_rect, 3, 3)
            if self._kbd_focused:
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


class BranchTeamsPopup(QFrame):
    """Всплывающее окно выбора команд перевода для чипа ветки."""
    SHADOW_PADDING: int = 8

    def __init__(self, chip: "BranchChipWidget", parent=None):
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
        tokens = get_current_tokens()
        radius = 5.0
        p = float(self.SHADOW_PADDING)
        card_rect = QRectF(self.rect()).adjusted(p, p, -p, -p)

        painter = QPainter(self)
        if not painter.isActive():
            return
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            is_dark = tokens.is_dark
            shadow_max_alpha = 40 if is_dark else 25
            for i in range(self.SHADOW_PADDING, 0, -1):
                s_rect = card_rect.adjusted(-i + 0.5, -i + 2.5, i - 0.5, i + 0.5)
                factor = 1.0 - (i / self.SHADOW_PADDING) ** 0.65
                alpha = int(shadow_max_alpha * factor)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(0, 0, 0, alpha))
                painter.drawRoundedRect(s_rect, radius + i * 0.5, radius + i * 0.5)

            path = QPainterPath()
            path.addRoundedRect(card_rect, radius, radius)
            painter.setPen(QPen(QColor(tokens.menu_border), 1))
            painter.setBrush(QColor(tokens.surface_float))
            painter.drawPath(path)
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
            if isinstance(team.container, TeamRowWidget):
                team.container.set_hovered(False)

    def _update_hover_states(self, pos: QPoint):
        hovered_row = None
        all_hover = False
        none_hover = False

        if self.rect().contains(pos):
            for team in self.chip.teams:
                if isinstance(team.container, TeamRowWidget):
                    geom = team.container.geometry()
                    if geom.top() <= pos.y() < geom.bottom():
                        hovered_row = team.container
                        break

            if self.chip.all_btn and self.chip.all_btn.isVisible() and self.chip.all_btn.isEnabled():
                all_hover = self.chip.all_btn.rect().contains(self.chip.all_btn.mapFrom(self, pos))

            if self.chip.none_btn and self.chip.none_btn.isVisible() and self.chip.none_btn.isEnabled():
                none_hover = self.chip.none_btn.rect().contains(self.chip.none_btn.mapFrom(self, pos))

        for team in self.chip.teams:
            if isinstance(team.container, TeamRowWidget):
                team.container.set_hovered(team.container is hovered_row)

        if self.chip.all_btn and hasattr(self.chip.all_btn, "set_hovered"):
            self.chip.all_btn.set_hovered(all_hover)
        if self.chip.none_btn and hasattr(self.chip.none_btn, "set_hovered"):
            self.chip.none_btn.set_hovered(none_hover)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.MouseMove, QEvent.Type.Enter):
            if isinstance(watched, TeamRowWidget):
                for team in self.chip.teams:
                    if isinstance(team.container, TeamRowWidget):
                        team.container.set_hovered(team.container is watched)
            elif watched in (self.chip.all_btn, self.chip.none_btn) or (self.header_widget and watched is self.header_widget):
                pos = None
                if hasattr(event, "position"):
                    pos = watched.mapTo(self, event.position().toPoint())
                elif hasattr(event, "pos"):
                    pos = watched.mapTo(self, event.pos())
                if pos is not None:
                    self._update_hover_states(pos)
        elif event.type() == QEvent.Type.Leave:
            if isinstance(watched, TeamRowWidget):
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

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            if self.chip:
                self.chip.setFocus()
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

    def hideEvent(self, event):
        self.chip._last_popup_close_time = time.monotonic()
        self.chip._set_menu_open(False)
        self._clear_hover_states()
        super().hideEvent(event)


class TeamGridWidget(QWidget):
    """Сетка цветных маркеров команд переводчиков на чипе ветки."""

    def __init__(self, chip: "BranchChipWidget", parent: Optional[QWidget] = None):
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

        if len(teams) == 1:
            team = teams[0]
            cx = self.width() / 2.0
            cy = self.height() / 2.0
            rect = QRectF(cx - GRID_MARKER_SIZE / 2.0, cy - GRID_MARKER_SIZE / 2.0, GRID_MARKER_SIZE, GRID_MARKER_SIZE)
            color_hex = get_team_group_color(team.team_group, self.chip.team_colors)
            color = QColor(color_hex)
            draw_shape(
                painter,
                shape=shape,
                target_rect=rect,
                color=color,
                is_filled=team.is_checked,
                is_muted=not is_branch_checked,
                stroke_width=1.1,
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
                draw_shape(
                    painter,
                    shape=shape,
                    target_rect=rect,
                    color=color,
                    is_filled=team.is_checked,
                    is_muted=not is_branch_checked,
                    stroke_width=1.1,
                )
        painter.end()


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

    def _get_filter_widget(self) -> Optional["TranslationFilterWidget"]:
        p = self.parent()
        if isinstance(p, ChipsContainerWidget):
            return p.filter_widget
        while p:
            if isinstance(p, TranslationFilterWidget):
                return p
            p = p.parent()
        return None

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

        font_pt = max(6.0, self.font().pointSizeF() - 0.5) if self.font().pointSizeF() > 0 else None
        for group_tuple in self.team_groups:
            display_name = ", ".join(group_tuple)
            first_team = group_tuple[0] if group_tuple else ""
            color = self.team_colors.get(first_team, "#e0e0e0")

            is_dark = True
            try:
                is_dark = get_current_tokens().is_dark
            except Exception:
                pass

            name_lbl = QLabel(display_name)
            orig_style = get_team_badge_stylesheet(color, is_dark, font_pt=font_pt)
            name_lbl.setStyleSheet(orig_style)

            team_item = TeamWidgetItem(
                container=None,
                name_label=name_lbl,
                original_stylesheet=orig_style,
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

        if from_keyboard and self.teams and isinstance(self.teams[0].container, TeamRowWidget):
            self.teams[0].container.setFocus(Qt.FocusReason.TabFocusReason)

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

        is_dark = get_current_tokens().is_dark

        font_pt = max(6.0, self.font().pointSizeF() - 0.5) if self.font().pointSizeF() > 0 else None
        for team in self.teams:
            first_team = team.team_group[0] if team.team_group else ""
            color = self.team_colors.get(first_team, "#e0e0e0")
            team.original_stylesheet = get_team_badge_stylesheet(color, is_dark, font_pt=font_pt)

            is_active = team.is_checked and branch_is_active

            target_style = (
                team.original_stylesheet
                if is_active
                else get_disabled_team_badge_stylesheet(font_pt=font_pt)
            )
            if team.name_label.styleSheet() != target_style:
                team.name_label.setStyleSheet(target_style)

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


class ChipsContainerWidget(QWidget):
    """Контейнер для чипов веток с поддержкой Drag-and-Drop перетаскивания и индикатора вставки."""

    def __init__(self, filter_widget: "TranslationFilterWidget", parent=None):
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

    def _calc_drop_target(self, cursor_x: int) -> Tuple[int, int]:
        chips = self.filter_widget.get_chips()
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


class TranslationFilterWidget(QFrame):
    """Виджет для отображения и выбора фильтров веток в виде горизонтальных чипов."""

    filters_changed = pyqtSignal()
    branch_order_changed = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("translationFilterBar")
        self._branch_items: Dict[str, BranchWidgetItem] = {}
        self.team_colors: Dict[str, str] = {}
        self._all_branch_ids: Set[str] = set()
        self._all_team_groups: Set[Tuple[str, ...]] = set()
        self._all_branch_team_groups: Set[Tuple[str, Tuple[str, ...]]] = set()
        self._default_branch_order: List[str] = []
        self._current_branch_order: List[str] = []
        self._setup_ui()
        try:
            get_theme_manager().theme_changed.connect(self._on_theme_changed)
        except Exception:
            pass

    def _on_theme_changed(self, user_mode: str, effective_theme: str, tokens: Any) -> None:
        """Реакция на смену темы оформления."""
        self.update_theme()

    def update_theme(self) -> None:
        """Обновление стилей чипов и элементов при смене темы без испускания бизнес-сигналов."""
        for branch_item in self._branch_items.values():
            if branch_item.chip_widget:
                branch_item.chip_widget._update_team_styles()
                if hasattr(branch_item.chip_widget, "grid_widget"):
                    branch_item.chip_widget.grid_widget.update()
        if hasattr(self, "reset_btn") and self.reset_btn:
            self._update_reset_button_state()
        if hasattr(self, "left_smoke") and self.left_smoke:
            self.left_smoke.update()
        if hasattr(self, "right_smoke") and self.right_smoke:
            self.right_smoke.update()
        if hasattr(self, "left_btn") and self.left_btn:
            self.left_btn.update()
        if hasattr(self, "right_btn") and self.right_btn:
            self.right_btn.update()
        self.update()

    def eventFilter(self, watched, event):
        if watched == getattr(self, "filter_scroll", None) and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
        ):
            self._reposition_nav_buttons()
        return super().eventFilter(watched, event)

    def _setup_ui(self):
        """Настройка интерфейса виджета."""
        self.setFixedHeight(PANEL_BAR_HEIGHT)
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(4)
        main_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.reset_btn = QToolButton(self)
        self.reset_btn.setObjectName("filterResetOrderBtn")
        self.reset_btn.setIcon(get_svg_icon(SVG_TRANSLATE, disabled_opacity=0.75))
        self.reset_btn.setIconSize(QSize(FILTER_BUTTON_ICON_SIZE, FILTER_BUTTON_ICON_SIZE))
        self.reset_btn.setToolTip(TOOLTIP_CHIPS_HELP)
        self.reset_btn.setAccessibleName("Подсказка по управлению чипами")
        self.reset_btn.setFixedSize(FILTER_BUTTON_SIZE, FILTER_BUTTON_SIZE)
        self.reset_btn.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self.reset_btn.setCursor(Qt.CursorShape.ArrowCursor)
        self.reset_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.reset_btn.setVisible(False)
        self.reset_btn.setEnabled(False)
        self.reset_btn.clicked.connect(self.reset_branch_order)
        main_layout.addWidget(self.reset_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.filter_scroll = FilterScrollArea(self)
        self.filter_scroll.setObjectName("translationFilterScroll")
        self.filter_scroll.setFixedHeight(FILTER_BAR_HEIGHT)
        self.filter_scroll.setWidgetResizable(True)
        self.filter_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.filter_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.filter_scroll.installEventFilter(self)

        self.chips_container = ChipsContainerWidget(self)
        self.chips_layout = QHBoxLayout(self.chips_container)
        self.chips_layout.setContentsMargins(6, 2, 6, 2)
        self.chips_layout.setSpacing(6)
        self.chips_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.chips_layout.addStretch()

        self.filter_scroll.setWidget(self.chips_container)
        main_layout.addWidget(self.filter_scroll, 1, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.left_smoke = ScrollFadeSmokeOverlay("left", self)
        self.left_smoke.setVisible(False)

        self.left_btn = ScrollFadeNavButton("left", self)
        self.left_btn.clicked.connect(self._scroll_left)
        self.left_btn.setVisible(False)

        self.right_smoke = ScrollFadeSmokeOverlay("right", self)
        self.right_smoke.setVisible(False)

        self.right_btn = ScrollFadeNavButton("right", self)
        self.right_btn.clicked.connect(self._scroll_right)
        self.right_btn.setVisible(False)

        h_bar = self.filter_scroll.horizontalScrollBar()
        if h_bar:
            h_bar.rangeChanged.connect(self._update_nav_buttons)
            h_bar.valueChanged.connect(self._update_nav_buttons)

        self.setVisible(False)

    def _reposition_nav_buttons(self):
        """Позиционирует плавающие кнопки прокрутки и эффект дымки поверх filter_scroll."""
        if (
            not hasattr(self, "filter_scroll")
            or not hasattr(self, "left_btn")
            or not hasattr(self, "right_btn")
            or not hasattr(self, "left_smoke")
            or not hasattr(self, "right_smoke")
        ):
            return

        fs_geo = self.filter_scroll.geometry()
        if fs_geo.width() <= 0 or fs_geo.height() <= 0:
            return

        smoke_w = min(FADE_BUTTON_WIDTH, max(10, fs_geo.width() // 2))
        btn_w = min(NAV_BUTTON_HIT_WIDTH, smoke_w)
        h = fs_geo.height()
        y = fs_geo.y()
        left_x = fs_geo.x()
        right_smoke_x = fs_geo.x() + fs_geo.width() - smoke_w
        right_btn_x = fs_geo.x() + fs_geo.width() - btn_w

        self.left_smoke.setGeometry(left_x, y, smoke_w, h)
        self.right_smoke.setGeometry(right_smoke_x, y, smoke_w, h)

        self.left_btn.setGeometry(left_x, y, btn_w, h)
        self.right_btn.setGeometry(right_btn_x, y, btn_w, h)

        if self.left_smoke.isVisible():
            self.left_smoke.raise_()
        if self.left_btn.isVisible():
            self.left_btn.raise_()
        if self.right_smoke.isVisible():
            self.right_smoke.raise_()
        if self.right_btn.isVisible():
            self.right_btn.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reposition_nav_buttons()
        self._update_nav_buttons()

    def showEvent(self, event):
        super().showEvent(event)
        self._reposition_nav_buttons()
        self._update_nav_buttons()

    def _update_nav_buttons(self, *args):
        self._reposition_nav_buttons()
        h_bar = self.filter_scroll.horizontalScrollBar()
        if not h_bar or h_bar.maximum() <= 0:
            self.left_smoke.setVisible(False)
            self.left_btn.setVisible(False)
            self.right_smoke.setVisible(False)
            self.right_btn.setVisible(False)
            return

        can_scroll_left = h_bar.value() > 0
        can_scroll_right = h_bar.value() < h_bar.maximum()

        self.left_smoke.setVisible(can_scroll_left)
        self.left_btn.setVisible(can_scroll_left)
        self.right_smoke.setVisible(can_scroll_right)
        self.right_btn.setVisible(can_scroll_right)

        if can_scroll_left:
            self.left_smoke.raise_()
            self.left_btn.raise_()
        if can_scroll_right:
            self.right_smoke.raise_()
            self.right_btn.raise_()

    def _scroll_left(self):
        h_bar = self.filter_scroll.horizontalScrollBar()
        if h_bar:
            h_bar.setValue(max(0, h_bar.value() - SCROLL_STEP))

    def _scroll_right(self):
        h_bar = self.filter_scroll.horizontalScrollBar()
        if h_bar:
            h_bar.setValue(min(h_bar.maximum(), h_bar.value() + SCROLL_STEP))

    def _solo_branch(self, solo_branch_id: str):
        """Активирует только указанную ветку; если она уже единственная активная — включает все."""
        other_active = any(
            item.isChecked() for bid, item in self._branch_items.items() if bid != solo_branch_id
        )
        if other_active:
            for bid, item in self._branch_items.items():
                item.setChecked(bid == solo_branch_id)
        else:
            for item in self._branch_items.values():
                item.setChecked(True)

    def _clear_state(self):
        """Синхронно очищает layout и внутренние ссылки на Qt-виджеты."""
        if hasattr(self, "chips_container") and self.chips_container:
            self.chips_container.reset_drag_state()
        for item in self._branch_items.values():
            if item.chip_widget and item.chip_widget.popup:
                item.chip_widget.popup.close()
                item.chip_widget.popup.deleteLater()
                item.chip_widget.popup = None
        self._clear_layout(self.chips_layout)
        self._branch_items.clear()
        self.team_colors = {}
        self._all_branch_ids = set()
        self._all_team_groups = set()
        self._all_branch_team_groups = set()
        self._default_branch_order = []
        self._current_branch_order = []
        if hasattr(self, "reset_btn"):
            self.reset_btn.setVisible(False)
            self.reset_btn.setEnabled(False)
            self.reset_btn.setIcon(get_svg_icon(SVG_TRANSLATE, disabled_opacity=0.75))
            self.reset_btn.setToolTip(TOOLTIP_CHIPS_HELP)
            self.reset_btn.setAccessibleName("Подсказка по управлению чипами")
            self.reset_btn.setCursor(Qt.CursorShape.ArrowCursor)

    def clear(self):
        """Очищает фильтры и скрывает панель."""
        self._clear_state()
        self.setVisible(False)

    def update_filters(
        self,
        branches: Dict[str, Dict[str, Any]],
        team_groups_by_branch: Dict[str, List[Tuple[str, ...]]],
        branch_order: Optional[List[str]] = None,
        branch_shapes: Optional[Dict[str, str]] = None,
    ):
        """Обновление фильтров на основе данных о ветках и командах."""
        self._clear_state()

        if not branches:
            self.setVisible(False)
            return

        self._all_branch_ids = set(branches.keys())
        self._all_branch_team_groups = {
            (bid, tuple(sorted(g)))
            for bid, teams in team_groups_by_branch.items()
            for g in (teams or [("Неизвестный",)])
            if g
        }
        self._all_team_groups = {
            tuple(sorted(g))
            for teams in team_groups_by_branch.values()
            for g in (teams or [("Неизвестный",)])
            if g
        }
        self._branch_shapes = dict(branch_shapes or {})

        global_team_groups_ordered = []
        seen_global_keys = set()

        for branch_id, teams_list in team_groups_by_branch.items():
            for display_group in teams_list:
                key_group = tuple(sorted(display_group))
                if key_group not in seen_global_keys:
                    global_team_groups_ordered.append(display_group)
                    seen_global_keys.add(key_group)

        clusters = []
        for group_tuple in global_team_groups_ordered:
            current_set = set(group_tuple)
            if not current_set:
                continue

            to_remove = []
            for cluster in clusters:
                if cluster & current_set:
                    current_set |= cluster
                    to_remove.append(cluster)
            for r in to_remove:
                clusters.remove(r)
            clusters.append(current_set)

        for idx, cluster in enumerate(clusters):
            color = TEAM_COLORS[idx % len(TEAM_COLORS)]
            for team_name in cluster:
                self.team_colors[team_name] = color

        if branch_order:
            ordered_keys = [bid for bid in branch_order if bid in branches]
            remaining = [bid for bid in branches if bid not in ordered_keys]
            remaining.sort(key=branch_sort_key)
            effective_order = ordered_keys + remaining
        else:
            effective_order = [
                item[0]
                for item in sorted(branches.items(), key=lambda item: branch_sort_key(item[0]))
            ]

        self._default_branch_order = list(effective_order)
        self._current_branch_order = list(effective_order)

        total_teams = sum(len(teams) for teams in team_groups_by_branch.values())
        if len(branches) <= 1 and total_teams <= 1:
            self.setVisible(False)
            return

        self.setVisible(True)

        for idx, branch_id in enumerate(effective_order):
            branch_info = branches[branch_id]
            teams_in_branch = team_groups_by_branch.get(branch_id, [])
            if not teams_in_branch:
                teams_in_branch = [("Неизвестный",)]

            shape = self._branch_shapes.get(
                branch_id, BRANCH_SHAPES[idx % len(BRANCH_SHAPES)]
            )

            chip = BranchChipWidget(
                branch_id=branch_id,
                branch_info=branch_info,
                team_groups=teams_in_branch,
                team_colors=self.team_colors,
                shape=shape,
                parent=self.chips_container,
            )

            branch_item = BranchWidgetItem(
                branch_id=branch_id,
                teams=chip.teams,
                chip_widget=chip,
            )
            self._branch_items[branch_id] = branch_item

            chip.filters_changed.connect(self.filters_changed.emit)
            chip.solo_requested.connect(self._solo_branch)
            self.chips_layout.addWidget(chip, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.chips_layout.addStretch()
        self._update_reset_button_state()
        self._update_nav_buttons()

    def set_branch_shapes(self, branch_shapes: Dict[str, str]) -> None:
        """Обновляет формы для чипов веток."""
        self._branch_shapes = dict(branch_shapes)
        for chip in self.get_chips():
            if chip.branch_id in self._branch_shapes:
                chip.shape = self._branch_shapes[chip.branch_id]
                if hasattr(chip, "grid_widget"):
                    chip.grid_widget.update()

    def get_chips(self) -> List[BranchChipWidget]:
        """Возвращает список чипов в текущем визуальном порядке в layout."""
        chips = []
        for i in range(self.chips_layout.count()):
            item = self.chips_layout.itemAt(i)
            if item and item.widget() and isinstance(item.widget(), BranchChipWidget):
                chips.append(item.widget())
        return chips

    def get_branch_order(self) -> List[str]:
        """Возвращает текущий список ID веток в порядке следования чипов слева направо."""
        chips = self.get_chips()
        if chips:
            return [c.branch_id for c in chips]
        return list(self._current_branch_order)

    def reorder_branches(self, new_order: List[str]):
        """Переставляет чипы в layout в соответствии с новым порядком new_order."""
        if new_order == self._current_branch_order:
            return

        self._current_branch_order = list(new_order)
        self.chips_container.setUpdatesEnabled(False)
        try:
            for idx, bid in enumerate(new_order):
                item = self._branch_items.get(bid)
                if item and item.chip_widget:
                    self.chips_layout.removeWidget(item.chip_widget)
                    self.chips_layout.insertWidget(idx, item.chip_widget, alignment=Qt.AlignmentFlag.AlignVCenter)
        finally:
            self.chips_container.setUpdatesEnabled(True)

        self._current_branch_order = [c.branch_id for c in self.get_chips()]
        self._update_reset_button_state()
        self._update_nav_buttons()
        self.branch_order_changed.emit(list(self._current_branch_order))

    def move_chip_relative(self, branch_id: str, delta: int) -> bool:
        """Смещает чип с branch_id на delta позиций (например, -1 влево, +1 вправо)."""
        chips = self.get_chips()
        order = [c.branch_id for c in chips]
        if branch_id not in order:
            return False
        curr_idx = order.index(branch_id)
        new_idx = max(0, min(len(order) - 1, curr_idx + delta))
        if new_idx == curr_idx:
            return False
        order.pop(curr_idx)
        order.insert(new_idx, branch_id)
        self.reorder_branches(order)
        item = self._branch_items.get(branch_id)
        if item and item.chip_widget:
            self.filter_scroll.ensureWidgetVisible(item.chip_widget, 20, 0)
        return True

    def reset_branch_order(self):
        """Сбрасывает порядок чипов к исходному по умолчанию."""
        if self._default_branch_order and self._current_branch_order != self._default_branch_order:
            self.reorder_branches(list(self._default_branch_order))

    def handle_chip_drop(self, branch_id: str, target_index: int):
        """Обработчик завершения перетаскивания чипа на позицию target_index."""
        chips = self.get_chips()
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
        self.reorder_branches(order)

    def _update_reset_button_state(self):
        if hasattr(self, "reset_btn"):
            has_multiple = len(self._current_branch_order) > 1
            self.reset_btn.setVisible(has_multiple)
            is_modified = (
                bool(self._default_branch_order)
                and self._current_branch_order != self._default_branch_order
            )
            if is_modified:
                self.reset_btn.setIcon(get_svg_icon(SVG_RESET_ORDER))
                self.reset_btn.setToolTip(TOOLTIP_RESET_ORDER)
                self.reset_btn.setAccessibleName("Сбросить порядок веток по умолчанию")
                self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                self.reset_btn.setEnabled(True)
            else:
                self.reset_btn.setIcon(get_svg_icon(SVG_TRANSLATE, disabled_opacity=0.75))
                self.reset_btn.setToolTip(TOOLTIP_CHIPS_HELP)
                self.reset_btn.setAccessibleName("Подсказка по управлению чипами")
                self.reset_btn.setCursor(Qt.CursorShape.ArrowCursor)
                self.reset_btn.setEnabled(False)

    def get_selected_branch_ids(self) -> Set[str]:
        """Возвращает множество выбранных веток перевода."""
        if not self._branch_items:
            return set(self._all_branch_ids)
        return {
            branch_id
            for branch_id, item in self._branch_items.items()
            if item.isChecked()
        }

    def get_selected_team_groups(self) -> Set[Tuple[str, ...]]:
        """Возвращает множество выбранных групп команд."""
        if not self._branch_items:
            return set(self._all_team_groups)
        selected = set()
        for branch_id, item in self._branch_items.items():
            for team in item.teams:
                if team.isChecked():
                    selected.add(team.team_group)
        return selected

    def get_selected_branch_team_groups(self) -> Set[Tuple[str, Tuple[str, ...]]]:
        """Возвращает множество выбранных пар (branch_id, team_group)."""
        if not self._branch_items:
            return set(self._all_branch_team_groups)
        selected_groups = set()
        for branch_id, item in self._branch_items.items():
            if item.isChecked():
                for team in item.teams:
                    if team.isChecked():
                        selected_groups.add((branch_id, team.team_group))
        return selected_groups


    def get_team_colors(self) -> Dict[str, str]:
        """Возвращает словарь цветов для команд."""
        return self.team_colors

    def get_focus_chain(self) -> List[QWidget]:
        """Возвращает виджеты (в фокус-цепочке) в порядке их визуального расположения."""
        chain: List[QWidget] = []
        if hasattr(self, "reset_btn") and self.reset_btn.isVisible() and self.reset_btn.isEnabled():
            chain.append(self.reset_btn)
        if hasattr(self, "left_btn") and self.left_btn.isVisible() and self.left_btn.isEnabled():
            chain.append(self.left_btn)
        for chip in self.get_chips():
            chain.append(chip)
            if chip.menu_button:
                chain.append(chip.menu_button)
        if hasattr(self, "right_btn") and self.right_btn.isVisible() and self.right_btn.isEnabled():
            chain.append(self.right_btn)
        return chain

    def _clear_layout(self, layout):
        """Очищает все элементы из layout."""
        while layout.count():
            child = layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def is_branch_filter_active(self) -> bool:
        """Проверяет, отключены ли какие-либо ветки или команды перевода."""
        if not self._branch_items:
            return False
        return any(
            not item.isChecked() or any(not team.isChecked() for team in item.teams)
            for item in self._branch_items.values()
        )

    def select_all_branches_and_teams(self) -> None:
        """Включает все ветки и все команды перевода."""
        if not self._branch_items:
            return
        changed = False
        for item in self._branch_items.values():
            if not item.isChecked():
                item.setChecked(True)
                changed = True
            for team in item.teams:
                if not team.isChecked():
                    team.setChecked(True)
                    changed = True
        if changed:
            self.filters_changed.emit()
