"""
Перетаскиваемая панель настроек с кнопкой на краю только в свёрнутом состоянии.
"""

from typing import Any, Dict, Optional

from PyQt6.QtCore import QEvent, QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QSplitter, QSplitterHandle, QToolButton, QWidget

from ..gui_state import decode_qt_state, encode_qt_state
from ..resources import SVG_CHEVRON_LEFT, get_svg_icon
from ..theme import get_theme_manager
from ..utils import set_widget_property


class SettingsSplitterHandle(QSplitterHandle):
    def __init__(self, splitter: "SettingsSplitter"):
        super().__init__(Qt.Orientation.Horizontal, splitter)
        self.expand_button = QToolButton(self)
        self.expand_button.setObjectName("settingsExpandButton")
        self.expand_button.setIcon(get_svg_icon(SVG_CHEVRON_LEFT))
        self.expand_button.setIconSize(QSize(14, 14))
        self.expand_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.expand_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.expand_button.setToolTip("Показать настройки")
        self.expand_button.setAccessibleName("Показать панель настроек")
        self.expand_button.clicked.connect(splitter.expand_settings)
        for key in ("Return", "Enter"):
            shortcut = QShortcut(QKeySequence(key), self.expand_button)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(self.expand_button.click)
        self.expand_button.hide()

    def sizeHint(self) -> QSize:
        size = super().sizeHint()
        size.setWidth(self.splitter().handleWidth())
        return size

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_button_geometry()

    def update_button_geometry(self) -> None:
        card = self.splitter()._content_card
        geometry = self.rect()
        if card is not None:
            top = card.mapTo(self.splitter(), QPoint(0, 0)).y()
            geometry = QRect(0, top, self.width(), card.height()).intersected(geometry)
        self.expand_button.setGeometry(geometry)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.splitter().begin_drag()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.splitter().end_drag()


class SettingsSplitter(QSplitter):
    """Сохраняет ширину панели настроек независимо от её свёрнутого состояния."""

    state_changed = pyqtSignal()
    _NORMAL_HANDLE_WIDTH = 4
    _COLLAPSED_HANDLE_WIDTH = 14
    _DEFAULT_PANEL_WIDTH = 260

    def __init__(self, content_card: Optional[QWidget] = None):
        super().__init__(Qt.Orientation.Horizontal)
        self.setObjectName("settingsSplitter")
        self.setProperty("settingsPanelCollapsed", "false")
        self._content_card = content_card
        if content_card is not None:
            content_card.installEventFilter(self)
        self._collapsed = False
        self._expanded_width = self._DEFAULT_PANEL_WIDTH
        self._drag_width: Optional[int] = None
        self._pending_restore = False
        self.setChildrenCollapsible(False)
        self.setHandleWidth(self._NORMAL_HANDLE_WIDTH)
        self.splitterMoved.connect(self._on_splitter_moved)
        get_theme_manager().theme_changed.connect(self._update_theme)

    def createHandle(self) -> QSplitterHandle:
        return SettingsSplitterHandle(self)

    def eventFilter(self, watched, event) -> bool:
        if watched is self._content_card and self.count() > 1 and event.type() in (
            QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show,
        ):
            self.handle(1).update_button_geometry()
        return super().eventFilter(watched, event)

    def begin_drag(self) -> None:
        sizes = self.sizes()
        if len(sizes) == 2 and sizes[1] > 0:
            self._drag_width = sizes[1]

    def end_drag(self) -> None:
        if not self._collapsed:
            self._expanded_width = self.sizes()[1]
        self._drag_width = None
        self.state_changed.emit()

    def _on_splitter_moved(self, _position: int, _index: int) -> None:
        sizes = self.sizes()
        collapsed = sizes[1] == 0
        if collapsed and self._drag_width is not None:
            self._expanded_width = self._drag_width
        elif not collapsed:
            self._expanded_width = sizes[1]
        self._set_collapsed(collapsed)
        self.state_changed.emit()

    def _set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        set_widget_property(self, "settingsPanelCollapsed", collapsed)
        self.setHandleWidth(self._COLLAPSED_HANDLE_WIDTH if collapsed else self._NORMAL_HANDLE_WIDTH)
        handle = self.handle(1)
        handle.update_button_geometry()
        self.widget(1).setEnabled(not collapsed)
        handle.expand_button.setVisible(collapsed)

    def _apply_panel_width(self) -> None:
        if self._collapsed:
            self.setSizes([max(1, self.width() - self.handleWidth()), 0])
            return
        available = max(0, self.width() - self.handleWidth())
        left_minimum = self.widget(0).minimumWidth()
        right_minimum = self.widget(1).minimumWidth()
        width = max(right_minimum, min(self._expanded_width, available - left_minimum))
        self.setSizes([max(left_minimum, available - width), width])

    def expand_settings(self) -> None:
        if not self._collapsed:
            return
        self._set_collapsed(False)
        self._apply_panel_width()
        self._expanded_width = self.sizes()[1]
        self.state_changed.emit()

    def restore_panel_state(self, state: Dict[str, Any]) -> None:
        raw = decode_qt_state(state.get("splitter_state"))
        restored = raw is not None and self.restoreState(raw)
        self.setChildrenCollapsible(False)
        self.setCollapsible(0, False)
        self.setCollapsible(1, True)
        sizes = self.sizes()
        width = state.get("settings_panel_width", sizes[1] or self._DEFAULT_PANEL_WIDTH)
        if not isinstance(width, int) or isinstance(width, bool) or not 1 <= width <= 32768:
            width = self._DEFAULT_PANEL_WIDTH
        self._expanded_width = max(self._DEFAULT_PANEL_WIDTH, width)
        collapsed = state.get("settings_panel_collapsed")
        self._set_collapsed(collapsed if isinstance(collapsed, bool) else restored and sizes[1] == 0)
        self._pending_restore = not self.isVisible()
        self._apply_panel_width()

    def panel_state(self) -> Dict[str, Any]:
        sizes = self.sizes()
        if not self._collapsed and not self._pending_restore and self._drag_width is None:
            self._expanded_width = sizes[1]
        return {
            "splitter_state": encode_qt_state(self.saveState()),
            "settings_panel_collapsed": self._collapsed,
            "settings_panel_width": self._expanded_width,
        }

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._pending_restore:
            self._pending_restore = False
            self._apply_panel_width()

    def _update_theme(self, *_args) -> None:
        for index in range(1, self.count()):
            self.handle(index).expand_button.setIcon(get_svg_icon(SVG_CHEVRON_LEFT))
