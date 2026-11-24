"""
Стартовая область карточки глав (ChaptersStartPage).
"""

import html
import logging
from typing import Dict, List, Optional

from PyQt6.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QEnterEvent, QFocusEvent, QKeyEvent
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLayout,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..resources import SVG_BOOK, SVG_CHEVRON_RIGHT, SVG_HISTORY, get_svg_pixmap
from ..theme import get_current_tokens
from ..widgets import ElidedLabel

logger = logging.getLogger(__name__)

START_CARD_WIDTH = 340


def to_qt_tooltip(text: str) -> str:
    """Форматирует текст для безопасного и корректного отображения в QToolTip rich text."""
    if not text:
        return ""
    escaped = html.escape(text).replace("\n", "<br>")
    return f"<qt>{escaped}</qt>"


class RecentNovelItemButton(QToolButton):
    """Компактная кнопка недавней новеллы с элидированным текстом."""

    def __init__(self, entry: Dict[str, str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.slug_url = entry.get("slug_url", "")
        title = entry.get("title", "")

        self.setObjectName("recentNovelItemBtn")
        self.setCheckable(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(28)
        self.setAccessibleName(f"Открыть новеллу: {title}")
        self.setToolTip(title)

        btn_layout = QHBoxLayout(self)
        btn_layout.setContentsMargins(6, 0, 6, 0)
        btn_layout.setSpacing(8)

        self.icon_label = QLabel(self)
        self.icon_label.setObjectName("recentNovelItemIcon")
        self.icon_label.setFixedSize(14, 14)
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        btn_layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.title_label = ElidedLabel(title, elide_mode=Qt.TextElideMode.ElideRight, parent=self)
        self.title_label.setObjectName("recentNovelItemTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        btn_layout.addWidget(self.title_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.chevron_label = QLabel(self)
        self.chevron_label.setObjectName("recentNovelItemChevron")
        self.chevron_label.setFixedSize(12, 12)
        self.chevron_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        btn_layout.addWidget(self.chevron_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.update_theme()

    def event(self, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.ToolTip
            and self.title_label.elided_text() == self.title_label.text()
        ):
            QToolTip.hideText()
            event.ignore()
            return True
        return super().event(event)

    def update_theme(self) -> None:
        """Обновляет иконки часов и шеврона под активную тему оформления и состояние доступности."""
        tokens = get_current_tokens()
        color = tokens.text_secondary if self.isEnabled() else tokens.text_disabled
        svg_history = SVG_HISTORY.replace('stroke="#fff"', f'stroke="{color}"')
        self.icon_label.setPixmap(get_svg_pixmap(svg_history, width=14, height=14))
        svg_chevron = SVG_CHEVRON_RIGHT.replace('stroke="#888888"', f'stroke="{color}"')
        self.chevron_label.setPixmap(get_svg_pixmap(svg_chevron, width=12, height=12))

    def _update_highlight_state(self) -> None:
        """Синхронизирует подсветку заголовка с комбинацией наведения мыши и фокуса ввода."""
        should_highlight = self.isEnabled() and (self.underMouse() or self.hasFocus())
        if bool(self.title_label.property("hover")) != should_highlight:
            self.title_label.setProperty("hover", should_highlight)
            self.title_label.style().unpolish(self.title_label)
            self.title_label.style().polish(self.title_label)

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)
        self._update_highlight_state()

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        self._update_highlight_state()

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self._update_highlight_state()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self._update_highlight_state()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.EnabledChange:
            is_enabled = self.isEnabled()
            self.title_label.setEnabled(is_enabled)
            self.icon_label.setEnabled(is_enabled)
            self.chevron_label.setEnabled(is_enabled)
            self.title_label.style().unpolish(self.title_label)
            self.title_label.style().polish(self.title_label)
            self._update_highlight_state()
            self.update_theme()
        super().changeEvent(event)

    def sizeHint(self) -> QSize:
        sh = super().sizeHint()
        return QSize(sh.width(), 28)

    def minimumSizeHint(self) -> QSize:
        return QSize(80, 28)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class RetryButton(QPushButton):
    """Кнопка повтора."""

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class ChaptersStartPage(QWidget):
    """Виджет стартовой области и служебных состояний внутри карточки глав."""

    novel_selected = pyqtSignal(str)
    retry_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("chaptersStartPage")
        self._current_state = "prompt"
        self._retry_url: Optional[str] = None
        self._recent_entries: List[Dict[str, str]] = []
        self._is_busy: bool = False

        self._setup_ui()
        self.update_theme()
        self.show_prompt()

    def minimumSizeHint(self) -> QSize:
        return QSize(200, 200)

    def _setup_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(0)

        self.container = QWidget(self)
        self.container.setObjectName("chaptersStartContainer")
        self.container.setFixedWidth(START_CARD_WIDTH)
        self.container.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(10)
        container_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        self.icon_label = QLabel(self.container)
        self.icon_label.setObjectName("chaptersStartIcon")
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setFixedSize(44, 44)
        container_layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_label = QLabel(self.container)
        self.title_label.setObjectName("chaptersStartTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setFixedWidth(START_CARD_WIDTH)
        container_layout.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.description_label = QLabel(self.container)
        self.description_label.setObjectName("chaptersStartDescription")
        self.description_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.description_label.setWordWrap(True)
        self.description_label.setFixedWidth(START_CARD_WIDTH)
        container_layout.addWidget(self.description_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.progress_bar = QProgressBar(self.container)
        self.progress_bar.setObjectName("chaptersStartProgressBar")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setFixedWidth(220)
        container_layout.addWidget(self.progress_bar, 0, Qt.AlignmentFlag.AlignHCenter)

        self.error_label = QLabel(self.container)
        self.error_label.setObjectName("chaptersStartError")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        self.error_label.setMaximumHeight(80)
        self.error_label.setFixedWidth(START_CARD_WIDTH)
        self.error_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        container_layout.addWidget(self.error_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.retry_button = RetryButton("Повторить", self.container)
        self.retry_button.setObjectName("chaptersStartRetryBtn")
        self.retry_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.retry_button.setAccessibleName("Повторить попытку загрузки новеллы")
        self.retry_button.clicked.connect(self._on_retry_clicked)
        container_layout.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignHCenter)

        self.recent_container = QWidget(self.container)
        self.recent_container.setObjectName("chaptersStartRecentContainer")
        self.recent_container.setFixedWidth(START_CARD_WIDTH)
        self.recent_container.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        recent_layout = QVBoxLayout(self.recent_container)
        recent_layout.setContentsMargins(0, 6, 0, 0)
        recent_layout.setSpacing(4)
        recent_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        self.recent_header = QLabel("Последние новеллы:", self.recent_container)
        self.recent_header.setObjectName("chaptersStartRecentHeader")
        recent_layout.addWidget(self.recent_header)

        self.recent_items_layout = QVBoxLayout()
        self.recent_items_layout.setContentsMargins(0, 0, 0, 0)
        self.recent_items_layout.setSpacing(4)
        recent_layout.addLayout(self.recent_items_layout)

        container_layout.addWidget(self.recent_container)

        main_layout.addStretch(1)
        center_h_layout = QHBoxLayout()
        center_h_layout.setContentsMargins(0, 0, 0, 0)
        center_h_layout.setSpacing(0)
        center_h_layout.addStretch(1)
        center_h_layout.addWidget(self.container)
        center_h_layout.addStretch(1)
        main_layout.addLayout(center_h_layout)
        main_layout.addStretch(1)
        self._update_container_geometry()

    def _update_container_geometry(self) -> None:
        """Пересчитывает и фиксирует высоту контейнера под текущее видимое состояние."""
        if self._current_state == "prompt" and self._recent_entries:
            n_entries = len(self._recent_entries)
            header_h = self.recent_header.sizeHint().height()
            recent_h = 6 + header_h + 4 + n_entries * 28 + max(0, n_entries - 1) * 4
            self.recent_container.setFixedHeight(recent_h)

        self.container.layout().activate()
        hint = self.container.layout().sizeHint()
        if hint.isValid() and hint.height() > 0:
            self.container.setFixedHeight(hint.height())
        self.container.adjustSize()
        self.updateGeometry()

    def set_busy(self, busy: bool) -> None:
        """Блокирует или разблокирует интерактивные действия на время фоновой активности."""
        self._is_busy = busy
        self.retry_button.setEnabled((not busy) and bool(self._retry_url))
        for btn in self.recent_buttons:
            btn.setEnabled(not busy)

    @property
    def current_state(self) -> str:
        return self._current_state

    @property
    def state(self) -> str:
        return self._current_state

    def show_prompt(self) -> None:
        """Переводит страницу в исходное состояние с подсказкой и историей."""
        self._current_state = "prompt"
        self._retry_url = None
        self.icon_label.setVisible(True)
        self.title_label.setText("Откройте новеллу")
        self.title_label.setVisible(True)
        self.description_label.setText(
            "Вставьте ссылку в поле сверху и нажмите Enter.\nЗдесь появятся главы и доступные переводы"
        )
        self.description_label.setVisible(True)
        self.progress_bar.setVisible(False)
        self.error_label.setVisible(False)
        self.retry_button.setVisible(False)
        self.recent_container.setVisible(bool(self._recent_entries))
        self._update_container_geometry()

    def show_loading(self, message: str = "Загружаем список глав...") -> None:
        """Отображает процесс первой сетевой загрузки новеллы."""
        self._current_state = "loading"
        self._retry_url = None
        self.icon_label.setVisible(False)
        self.title_label.setText(message)
        self.title_label.setVisible(True)
        self.description_label.setVisible(False)
        self.progress_bar.setVisible(True)
        self.error_label.setVisible(False)
        self.retry_button.setVisible(False)
        self.recent_container.setVisible(False)
        self._update_container_geometry()

    def show_preparing(self, message: str = "Подготавливаем список глав...") -> None:
        """Отображает процесс порционного построения дерева глав."""
        self._current_state = "preparing"
        self._retry_url = None
        self.icon_label.setVisible(False)
        self.title_label.setText(message)
        self.title_label.setVisible(True)
        self.description_label.setVisible(False)
        self.progress_bar.setVisible(True)
        self.error_label.setVisible(False)
        self.retry_button.setVisible(False)
        self.recent_container.setVisible(False)
        self._update_container_geometry()

    def show_cancelling(self, message: str = "Отмена загрузки...") -> None:
        """Отображает процесс отмены загрузки или построения."""
        self._current_state = "cancelling"
        self._retry_url = None
        self.icon_label.setVisible(False)
        self.title_label.setText(message)
        self.title_label.setVisible(True)
        self.description_label.setVisible(False)
        self.progress_bar.setVisible(True)
        self.error_label.setVisible(False)
        self.retry_button.setVisible(False)
        self.recent_container.setVisible(False)
        self._update_container_geometry()

    def show_error(self, error_message: str, retry_url: Optional[str] = None) -> None:
        """Отображает состояние ошибки с сообщением и кнопкой повтора."""
        self._current_state = "error"
        self._retry_url = retry_url
        self.icon_label.setVisible(False)
        self.title_label.setText("Не удалось загрузить новеллу")
        self.title_label.setVisible(True)
        self.description_label.setVisible(False)
        self.progress_bar.setVisible(False)
        self.error_label.setText(error_message)
        self.error_label.setToolTip(to_qt_tooltip(error_message))
        self.error_label.setVisible(True)
        self.retry_button.setVisible(bool(retry_url))
        self.retry_button.setEnabled((not self._is_busy) and bool(retry_url))
        if retry_url:
            self.retry_button.setToolTip(to_qt_tooltip(f"Повторить попытку: {retry_url}"))
        else:
            self.retry_button.setToolTip("")
        self.recent_container.setVisible(False)
        self._update_container_geometry()

    def set_recent_novels(self, entries: List[Dict[str, str]]) -> None:
        """Обновляет отображаемый список последних новелл (до 3 записей)."""
        self._recent_entries = list(entries[:3])

        while self.recent_items_layout.count():
            item = self.recent_items_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        for entry in self._recent_entries:
            slug = entry.get("slug_url", "")
            btn = RecentNovelItemButton(entry, self.recent_container)
            btn.setEnabled(not self._is_busy)
            btn.clicked.connect(lambda checked=False, s=slug: self.novel_selected.emit(s))
            btn.show()
            self.recent_items_layout.addWidget(btn)

        if self._current_state == "prompt":
            self.recent_container.setVisible(bool(self._recent_entries))
        else:
            self.recent_container.setVisible(False)

        self._update_container_geometry()

    @property
    def recent_buttons(self) -> List[RecentNovelItemButton]:
        """Возвращает текущие активные кнопки последних новелл."""
        buttons: List[RecentNovelItemButton] = []
        for i in range(self.recent_items_layout.count()):
            item = self.recent_items_layout.itemAt(i)
            widget = item.widget()
            if isinstance(widget, RecentNovelItemButton):
                buttons.append(widget)
        return buttons

    def update_theme(self) -> None:
        """Обновление ресурсов и иконок под активную тему оформления."""
        self.icon_label.setPixmap(get_svg_pixmap(SVG_BOOK, width=42, height=42))
        for btn in self.recent_buttons:
            btn.update_theme()

    def _on_retry_clicked(self) -> None:
        if self._retry_url:
            self.retry_requested.emit()
