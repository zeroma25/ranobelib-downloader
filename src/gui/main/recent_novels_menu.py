"""
История успешно открытых новелл и её меню в шапке приложения.
"""

import logging
from typing import Any, Dict, List, Optional
from urllib.parse import quote, unquote

from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QCursor, QHideEvent, QMouseEvent
from PyQt6.QtWidgets import QPushButton, QStyle, QStyleOptionMenuItem, QToolTip, QWidget

from ...novel_service import get_novel_display_name
from ...settings import Settings
from ..floating import FloatingMenu
from ..utils import repolish, set_widget_property

logger = logging.getLogger(__name__)

RECENT_NOVELS_LIMIT = 10


def _normalize_entry(value: Any) -> Optional[Dict[str, str]]:
    if not isinstance(value, dict):
        return None
    novel_id = value.get("id")
    title = value.get("title")
    slug = value.get("slug_url")
    if (
        isinstance(novel_id, bool)
        or not isinstance(novel_id, (int, str))
        or not isinstance(title, str)
        or not isinstance(slug, str)
    ):
        return None
    novel_id = str(novel_id).strip()
    title = " ".join(title.split())
    slug = unquote(slug.strip())
    if (
        not novel_id
        or not title
        or not slug
        or slug in (".", "..")
        or any(char.isspace() or ord(char) < 32 or char in "/\\?#" for char in slug)
    ):
        return None
    return {"id": novel_id, "title": title, "slug_url": quote(slug, safe="-_")}


class RecentNovelsMenu(FloatingMenu):
    """Ограниченная история новелл, сохраняемая отдельно от последнего введённого URL."""

    novel_selected = pyqtSignal(str)
    clear_requested = pyqtSignal()
    entries_changed = pyqtSignal()
    MAX_WIDTH = 360

    def __init__(
        self, button: QPushButton, settings: Settings, parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._button = button
        self._settings = settings
        self._entries: List[Dict[str, str]] = []
        self._novel_actions: List[QAction] = []
        self._loading = False
        self.setObjectName("recentNovelsMenu")
        self.setToolTipsVisible(True)

        stored = settings.get("recent_novels", [])
        seen = set()
        if isinstance(stored, list):
            for value in stored:
                entry = _normalize_entry(value)
                if entry is not None and entry["id"] not in seen:
                    seen.add(entry["id"])
                    self._entries.append(entry)
                    if len(self._entries) == RECENT_NOVELS_LIMIT:
                        break
        self.triggered.connect(self._on_action_triggered)
        self._rebuild_menu()

    @property
    def entries(self) -> List[Dict[str, str]]:
        return [entry.copy() for entry in self._entries]

    def record_novel(
        self, novel_info: Dict[str, Any], requested_slug: Optional[str] = None,
    ) -> Optional[bool]:
        """Возвращает None при некорректных данных, False при обновлении только в текущей сессии."""
        entry = _normalize_entry({
            "id": novel_info.get("id"),
            "title": get_novel_display_name(novel_info),
            "slug_url": novel_info.get("slug_url") or requested_slug,
        })
        if entry is None:
            logger.warning("Новелла не добавлена в историю: некорректный идентификатор или slug")
            return None
        self._entries = [entry] + [
            old for old in self._entries if old["id"] != entry["id"]
        ][:RECENT_NOVELS_LIMIT - 1]
        self.clear_action.setEnabled(True)
        saved = self._save_entries(self._entries)
        self.entries_changed.emit()
        return saved

    def clear_history(self) -> bool:
        if not self._save_entries([]):
            return False
        self._entries = []
        self.close()
        self._rebuild_menu()
        self.entries_changed.emit()
        return True

    def _save_entries(self, entries: List[Dict[str, str]]) -> bool:
        try:
            if self._settings.set("recent_novels", [entry.copy() for entry in entries]):
                return True
        except Exception:
            logger.warning("Не удалось сохранить историю новелл", exc_info=True)
            return False
        logger.warning("Не удалось сохранить историю новелл")
        return False

    def set_loading(self, loading: bool) -> None:
        self._loading = loading
        for action in self._novel_actions:
            action.setEnabled(not loading)

    def _rebuild_menu(self) -> None:
        self.clear()
        self._novel_actions = []
        screen = self._button.screen()
        width = min(self.MAX_WIDTH, screen.availableGeometry().width()) if screen else self.MAX_WIDTH
        self.setMinimumWidth(0)
        self.setMaximumWidth(width)
        metrics = self.fontMetrics()
        style = self.style()
        option = QStyleOptionMenuItem()
        option.initFrom(self)
        option.font = self.font()
        item_padding = style.sizeFromContents(
            QStyle.ContentsType.CT_MenuItem, option, QSize(0, metrics.height()), self,
        ).width()
        menu_margin = (
            style.pixelMetric(QStyle.PixelMetric.PM_MenuPanelWidth, None, self)
            + style.pixelMetric(QStyle.PixelMetric.PM_MenuHMargin, None, self)
        )
        margins = self.contentsMargins()
        text_width = max(
            1, width - margins.left() - margins.right() - 2 * menu_margin - item_padding,
        )
        for entry in self._entries:
            label = metrics.elidedText(entry["title"], Qt.TextElideMode.ElideRight, text_width)
            action = self.addAction(label.replace("&", "&&"))
            action.setData(entry["slug_url"])
            if label != entry["title"]:
                action.setToolTip(entry["title"])
                action.setProperty("titleElided", True)
            action.setEnabled(not self._loading)
            self._novel_actions.append(action)
        if not self._entries:
            self.addAction("История пуста").setEnabled(False)
        self.addSeparator()
        self.clear_action = self.addAction("Очистить историю")
        self.clear_action.setEnabled(bool(self._entries))

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            action = self.actionAt(event.pos())
            if action is None or not action.property("titleElided"):
                QToolTip.hideText()
                event.ignore()
                return True
        return super().event(event)

    def _on_action_triggered(self, action: QAction) -> None:
        if not action.isEnabled():
            return
        if action is self.clear_action:
            self.clear_requested.emit()
        elif isinstance(action.data(), str):
            self.novel_selected.emit(action.data())

    def show_menu(self) -> None:
        if self.isVisible():
            self.close()
            return
        self.ensurePolished()
        self._rebuild_menu()
        origin = self._button.mapToGlobal(QPoint(0, 0))
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, False)
        set_widget_property(self._button, "menuOpen", True)
        pad = self.SHADOW_PADDING
        self.popup(QPoint(
            origin.x() + self._button.width() - self.sizeHint().width() + pad,
            origin.y() + self._button.height() + 3 - pad,
        ))
        self.setActiveAction(
            self._novel_actions[0] if self._novel_actions and not self._loading else None
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        button_pos = self._button.mapFromGlobal(event.globalPosition().toPoint())
        if not self.rect().contains(event.position().toPoint()) and self._button.rect().contains(button_pos):
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
            self.close()
            event.accept()
            return
        super().mousePressEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        cursor_over_button = self._button.rect().contains(
            self._button.mapFromGlobal(QCursor.pos())
        )
        if not cursor_over_button:
            self._button.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
        set_widget_property(self._button, "menuOpen", False)
        repolish(self._button)
