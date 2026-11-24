"""
Интерактивный оверлей пустого состояния для списка глав.
"""

from typing import TYPE_CHECKING, Callable, List, Optional, Tuple

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QContextMenuEvent, QShowEvent
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..resources import (
    SVG_BRANCHES,
    SVG_RANGE_FILTER,
    SVG_SEARCH,
    get_svg_pixmap,
)
from ..theme import get_current_tokens
from ..widgets import ElidedLabel

if TYPE_CHECKING:
    from .widget import ChaptersWidget


class EmptyStateOverlay(QFrame):
    """Интерактивный оверлей пустого состояния при активных фильтрах с кнопками сброса."""

    MIN_WIDTH: int = 320
    MAX_WIDTH: int = 460
    focus_chain_changed = pyqtSignal()

    def __init__(self, viewport: Optional[QWidget], chapters_widget: "ChaptersWidget"):
        super().__init__(viewport)
        self._viewport = viewport
        self.chapters_widget = chapters_widget
        self._last_filters: Optional[Tuple[str, Optional[str], bool]] = None
        self._empty_novel_mode: bool = False
        self._empty_novel_message: Optional[str] = None
        self.setObjectName("emptyStateOverlay")
        self.setVisible(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.setMinimumWidth(self.MIN_WIDTH)
        self.setMaximumWidth(self.MAX_WIDTH)

        if self._viewport is not None:
            self._viewport.installEventFilter(self)

        self._setup_ui()

    def _setup_ui(self) -> None:
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(16, 14, 16, 14)
        self.main_layout.setSpacing(6)

        self.title_label = QLabel("Нет глав по заданным фильтрам", self)
        self.title_label.setObjectName("emptyStateTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        self.main_layout.addWidget(self.title_label)

        self.subtitle_label = QLabel("Измените параметры поиска или сбросьте активные фильтры:", self)
        self.subtitle_label.setObjectName("emptyStateSubtitle")
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.main_layout.addWidget(self.subtitle_label)

        self.filters_container = QWidget(self)
        self.filters_container.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        self.filters_layout = QVBoxLayout(self.filters_container)
        self.filters_layout.setContentsMargins(0, 4, 0, 4)
        self.filters_layout.setSpacing(6)
        self.main_layout.addWidget(self.filters_container)

        self.reset_all_btn = QPushButton("Сбросить все фильтры", self)
        self.reset_all_btn.setObjectName("emptyStateResetAllBtn")
        self.reset_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_all_btn.clicked.connect(self._reset_all)
        self.main_layout.addWidget(self.reset_all_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        self._shadow_effect = QGraphicsDropShadowEffect(self)
        self._shadow_effect.setBlurRadius(24)
        self._shadow_effect.setOffset(0, 4)
        self._update_shadow()
        self.setGraphicsEffect(self._shadow_effect)

    def _update_shadow(self) -> None:
        if hasattr(self, "_shadow_effect"):
            tokens = get_current_tokens()
            alpha = 80 if tokens.is_dark else 35
            self._shadow_effect.setColor(QColor(0, 0, 0, alpha))

    def eventFilter(self, watched: Optional[QWidget], event: Optional[QEvent]) -> bool:
        if watched == self._viewport and event is not None:
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
                self.reposition()
        return super().eventFilter(watched, event)

    def reposition(self) -> None:
        """Центрирует оверлей внутри вьюпорта дерева глав с адаптацией ширины и высоты."""
        if self.isHidden() or not self._viewport:
            return
        avail = max(160, self._viewport.width() - 16)
        w = max(min(self.MIN_WIDTH, avail), min(self.MAX_WIDTH, avail))
        self.setFixedWidth(w)
        self.main_layout.activate()
        h = self.heightForWidth(w) if self.hasHeightForWidth() else -1
        if h <= 0:
            h = self.sizeHint().height()
        self.setFixedHeight(h)
        x = max(8, (self._viewport.width() - w) // 2)
        y = max(8, (self._viewport.height() - h) // 2)
        self.move(x, y)
        self.raise_()

    def setVisible(self, visible: bool) -> None:
        super().setVisible(visible)
        tree = getattr(self.chapters_widget, "chapters_tree", None)
        covers = getattr(tree, "covers", None)
        if covers is not None:
            covers.update_visibility()
        self.focus_chain_changed.emit()

    def get_focus_chain(self) -> List[QWidget]:
        chain: List[QWidget] = []
        for idx in range(self.filters_layout.count()):
            row = self.filters_layout.itemAt(idx).widget()
            button = row.findChild(QPushButton, "emptyStateResetBtn") if row is not None else None
            if button is not None:
                chain.append(button)
        chain.append(self.reset_all_btn)
        return chain

    def contextMenuEvent(self, event: Optional[QContextMenuEvent]) -> None:
        """Подавляет всплытие контекстного меню при клике по оверлею пустого состояния."""
        if event is not None:
            event.accept()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.reposition()

    def _clear_filter_rows(self) -> None:
        while self.filters_layout.count():
            item = self.filters_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _add_filter_row(
        self,
        icon_svg: str,
        text: str,
        btn_text: str,
        on_click: Callable[[], None],
    ) -> None:
        """Создает и добавляет одну строку активного фильтра с иконкой, элидированным текстом и кнопкой сброса."""
        row = QWidget(self.filters_container)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(4, 0, 4, 0)
        row_layout.setSpacing(8)

        icon_lbl = QLabel(row)
        icon_lbl.setPixmap(get_svg_pixmap(icon_svg, width=14, height=14))
        icon_lbl.setFixedSize(16, 16)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row_layout.addWidget(icon_lbl)

        lbl = ElidedLabel(text, row)
        lbl.setObjectName("emptyStateFilterLabel")
        row_layout.addWidget(lbl, 1)

        btn = QPushButton(btn_text, row)
        btn.setObjectName("emptyStateResetBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(on_click)
        row_layout.addWidget(btn)

        self.filters_layout.addWidget(row)
        row.show()

    def show_for_filters(
        self,
        query: str = "",
        range_desc: Optional[str] = None,
        branches_active: bool = False,
    ) -> None:
        """Отображает оверлей с динамическим списком активных фильтров."""
        self._last_filters = (query, range_desc, branches_active)
        self._empty_novel_mode = False
        self._empty_novel_message = None
        if self.chapters_widget is not None and hasattr(self.chapters_widget, "show_working_page"):
            self.chapters_widget.show_working_page()
        self._clear_filter_rows()
        self.title_label.setText("Нет глав по заданным фильтрам")
        self.subtitle_label.setText("Измените параметры поиска или сбросьте активные фильтры:")

        active_count = 0

        if query:
            active_count += 1
            self._add_filter_row(SVG_SEARCH, f"Поиск: «{query}»", "Очистить", self._reset_search)

        if range_desc:
            active_count += 1
            self._add_filter_row(SVG_RANGE_FILTER, f"Диапазон: {range_desc}", "Сбросить", self._reset_range)

        if branches_active:
            active_count += 1
            self._add_filter_row(
                SVG_BRANCHES,
                "Ветки: отключены некоторые переводы",
                "Включить все",
                self._reset_branches,
            )

        buttons: List[QPushButton] = self.filters_container.findChildren(QPushButton, "emptyStateResetBtn")
        if buttons:
            max_btn_w = max(btn.sizeHint().width() for btn in buttons)
            for btn in buttons:
                btn.setFixedWidth(max_btn_w)

        self.reset_all_btn.setVisible(active_count > 1)
        self.setVisible(True)
        self.reposition()

    def show_empty_novel(self, message: Optional[str] = None) -> None:
        """Отображает оверлей при отсутствии глав в новелле изначально."""
        self._last_filters = None
        self._empty_novel_mode = True
        self._empty_novel_message = message
        if self.chapters_widget is not None and hasattr(self.chapters_widget, "show_working_page"):
            self.chapters_widget.show_working_page()
        self._clear_filter_rows()
        self.title_label.setText("В этой новелле пока нет глав")
        subtitle = message or "Главы для данного произведения ещё не добавлены или отсутствуют."
        self.subtitle_label.setText(subtitle)
        self.reset_all_btn.setVisible(False)
        self.setVisible(True)
        self.reposition()

    def hide(self) -> None:
        """Скрывает оверлей и очищает запомненное состояние фильтров."""
        self._last_filters = None
        self._empty_novel_mode = False
        self._empty_novel_message = None
        self.setVisible(False)

    def update_theme(self) -> None:
        """Обновляет тему иконок и геометрию при смене оформления приложения."""
        self._update_shadow()
        if self.isHidden():
            return
        if self.chapters_widget is not None and hasattr(self.chapters_widget, "is_working_page"):
            if not self.chapters_widget.is_working_page():
                self.hide()
                return
        if self._last_filters is not None:
            self.show_for_filters(*self._last_filters)
        elif self._empty_novel_mode:
            self.show_empty_novel(self._empty_novel_message)
        else:
            self.reposition()

    def _reset_search(self) -> None:
        self.chapters_widget.search_input.clear()

    def _reset_range(self) -> None:
        self.chapters_widget.range_popup.reset()

    def _reset_branches(self) -> None:
        self.chapters_widget.filter_widget.select_all_branches_and_teams()

    def _reset_all(self) -> None:
        """Сбрасывает все активные фильтры одновременно."""
        self.chapters_widget.search_input.clear()
        self.chapters_widget.range_popup.reset()
        self.chapters_widget.filter_widget.select_all_branches_and_teams()
