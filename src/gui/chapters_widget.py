"""
Виджет для отображения и выбора глав новеллы с поддержкой поиска,
фильтрации и компактного представления.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple

from PyQt6.QtCore import QEvent, QPoint, QRectF, QSize, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QKeyEvent,
    QKeySequence,
    QPaintEvent,
    QPainter,
    QPainterPath,
    QPen,
    QShortcut,
    QShowEvent,
)
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..branches import (
    branch_sort_key,
    compute_natural_branch_order,
    extract_branch_id,
    extract_team_names,
    get_formatted_branches_with_teams,
    parse_chapter_number,
    parse_volume_number,
)
from ..cache import ChapterCache
from ..novel_service import get_novel_display_name
from .branch_visual import (
    BRANCH_SHAPES,
    BranchVisualSpec,
)
from .chapter_tree import ChapterTree
from .filter_widget import TranslationFilterWidget
from .resources import (
    SVG_DESELECT_ALL,
    SVG_RANGE_FILTER,
    SVG_RANGE_FILTER_ACTIVE,
    SVG_SEARCH,
    SVG_SELECT_ALL,
    SVG_SELECT_DEFAULT,
    SVG_TAG,
    get_svg_icon,
    get_svg_pixmap,
)
from .settings_widget import SettingsWidget
from .theme import get_current_tokens, get_theme_manager
from .widgets import (
    CursorAdaptiveLineEdit,
    ElidedLabel,
    ThemedComboBox,
    create_horizontal_separator,
    create_icon_button,
)

logger = logging.getLogger(__name__)

BRANCH_PRIORITY_FALLBACK = 999_999


class ChapterSearchLineEdit(CursorAdaptiveLineEdit):
    """Поле поиска глав с ведущей иконкой поиска, завершающей иконкой диапазона и очисткой по Esc."""

    range_clicked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._range_button: Optional[QToolButton] = None
        self.search_action = self.addAction(
            get_svg_icon(SVG_SEARCH),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_action.triggered.connect(self.setFocus)

        self.range_action = self.addAction(
            get_svg_icon(SVG_RANGE_FILTER),
            QLineEdit.ActionPosition.TrailingPosition,
        )
        self.range_action.setText("Фильтр по диапазону глав")
        self.range_action.triggered.connect(self.range_clicked.emit)
        self.set_range_active(False)
        self.set_range_enabled(False)
        self.set_range_tooltip("Фильтр по диапазону глав (нет данных)")

    def _get_range_button(self) -> Optional[QToolButton]:
        """Возвращает дочерний QToolButton, связанный с действием range_action."""
        if self._range_button is None:
            for btn in self.findChildren(QToolButton):
                if btn.defaultAction() == self.range_action:
                    self._range_button = btn
                    break
        return self._range_button

    def set_range_active(self, active: bool) -> None:
        """Устанавливает визуальный статус активности фильтра диапазона."""
        icon = get_svg_icon(SVG_RANGE_FILTER_ACTIVE if active else SVG_RANGE_FILTER)
        self.range_action.setIcon(icon)
        val = "true" if active else "false"
        if self.property("range_active") != val:
            self.setProperty("range_active", val)
        self.update()

    def set_range_enabled(self, enabled: bool) -> None:
        """Включает или отключает действие фильтра диапазона."""
        self.range_action.setEnabled(enabled)
        self.update()

    def set_range_tooltip(self, tooltip: str) -> None:
        """Обновляет всплывающую подсказку для иконки диапазона."""
        self.range_action.setToolTip(tooltip)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Отрисовывает поле ввода и рамку вокруг активной кнопки диапазона."""
        super().paintEvent(event)
        if self.property("range_active") == "true":
            btn = self._get_range_button()
            if btn is not None and btn.isVisible():
                painter = QPainter(self)
                try:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    center = QRectF(btn.geometry()).center()
                    w = 22.0
                    h = 16.0
                    target = QRectF(center.x() - w / 2.0, center.y() - h / 2.0, w, h)
                    tokens = get_current_tokens()
                    color = tokens.accent if self.isEnabled() and btn.isEnabled() else tokens.text_disabled
                    painter.setPen(QPen(QColor(color), 1.0))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(target, 2.0, 2.0)
                finally:
                    painter.end()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Escape:
            if self.text():
                self.clear()
            self.clearFocus()
            event.accept()
            return
        super().keyPressEvent(event)


class ChapterRangePopup(QFrame):
    """Всплывающее окно для выбора диапазона глав (От том+глава — До том+глава)."""

    range_changed = pyqtSignal(int, int)
    SHADOW_PADDING: int = 8

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setObjectName("chapterRangePopup")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._ordered_pairs: List[Tuple[str, str]] = []
        self._pair_to_idx: Dict[Tuple[str, str], int] = {}
        self._volumes: List[str] = []
        self._vol_to_chapters: Dict[str, List[str]] = {}
        self._from_idx: int = 0
        self._to_idx: int = 0
        self._last_close_time: float = 0.0
        self._is_updating: bool = False

        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        p = self.SHADOW_PADDING
        layout.setContentsMargins(10 + p, 8 + p, 10 + p, 8 + p)
        layout.setSpacing(6)

        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)

        self.title_label = QLabel("Диапазон глав", self)
        self.title_label.setObjectName("rangeTitleLabel")
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        header_layout.addWidget(self.title_label)
        header_layout.addStretch()

        self.reset_btn = QPushButton("Сбросить", self)
        self.reset_btn.setObjectName("rangeResetBtn")
        self.reset_btn.setToolTip("Сбросить диапазон (показать все главы)")
        self.reset_btn.clicked.connect(self.reset)
        header_layout.addWidget(self.reset_btn)
        layout.addLayout(header_layout)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)

        lbl_from = QLabel("От:", self)
        lbl_from.setObjectName("rangeLabel")
        lbl_from.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.from_vol_combo = ThemedComboBox(self)
        self.from_vol_combo.setObjectName("rangeComboBox")
        self.from_vol_combo.setAccessibleName("Начальный том")

        self.from_num_combo = ThemedComboBox(self)
        self.from_num_combo.setObjectName("rangeComboBox")
        self.from_num_combo.setAccessibleName("Начальная глава")

        grid.addWidget(lbl_from, 0, 0)
        grid.addWidget(self.from_vol_combo, 0, 1)
        grid.addWidget(self.from_num_combo, 0, 2)

        lbl_to = QLabel("До:", self)
        lbl_to.setObjectName("rangeLabel")
        lbl_to.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.to_vol_combo = ThemedComboBox(self)
        self.to_vol_combo.setObjectName("rangeComboBox")
        self.to_vol_combo.setAccessibleName("Конечный том")

        self.to_num_combo = ThemedComboBox(self)
        self.to_num_combo.setObjectName("rangeComboBox")
        self.to_num_combo.setAccessibleName("Конечная глава")

        grid.addWidget(lbl_to, 1, 0)
        grid.addWidget(self.to_vol_combo, 1, 1)
        grid.addWidget(self.to_num_combo, 1, 2)

        for combo in (self.from_vol_combo, self.from_num_combo, self.to_vol_combo, self.to_num_combo):
            combo.setView(QListView(combo))
            combo.setMaxVisibleItems(15)

        layout.addLayout(grid)

        self.summary_label = QLabel(self)
        self.summary_label.setObjectName("rangeSummaryLabel")
        self.summary_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.summary_label)

        self.from_vol_combo.currentIndexChanged.connect(self._on_from_vol_changed)
        self.from_num_combo.currentIndexChanged.connect(self._on_from_num_changed)
        self.to_vol_combo.currentIndexChanged.connect(self._on_to_vol_changed)
        self.to_num_combo.currentIndexChanged.connect(self._on_to_num_changed)

        QWidget.setTabOrder(self.reset_btn, self.from_vol_combo)
        QWidget.setTabOrder(self.from_vol_combo, self.from_num_combo)
        QWidget.setTabOrder(self.from_num_combo, self.to_vol_combo)
        QWidget.setTabOrder(self.to_vol_combo, self.to_num_combo)

    def paintEvent(self, event) -> None:
        """Отрисовка мягкой тени, скругленного фона и рамки всплывающего окна."""
        tokens = get_current_tokens()
        radius = 6.0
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
        base = super().sizeHint()
        p2 = self.SHADOW_PADDING * 2
        return QSize(max(270 + p2, base.width()), max(115 + p2, base.height()))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            parent = self.parent()
            if parent and hasattr(parent, "search_input"):
                parent.search_input.setFocus()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        self._last_close_time = time.monotonic()
        super().hideEvent(event)

    def get_last_close_time(self) -> float:
        return self._last_close_time

    def _populate_num_combo(self, combo: QComboBox, vol: str) -> None:
        combo.clear()
        chapters = self._vol_to_chapters.get(vol, [])
        for n in chapters:
            label = f"Гл. {n}" if n else "Гл. 0"
            combo.addItem(label, n)

    def populate(self, ordered_pairs: List[Tuple[str, str]]) -> None:
        """Заполняет списки доступными томами и главами в натуральном порядке."""
        self._ordered_pairs = list(ordered_pairs)
        self._pair_to_idx = {p: i for i, p in enumerate(self._ordered_pairs)}
        self._vol_to_chapters = {}
        self._volumes = []

        for v, n in self._ordered_pairs:
            if v not in self._vol_to_chapters:
                self._vol_to_chapters[v] = []
                self._volumes.append(v)
            self._vol_to_chapters[v].append(n)

        self._is_updating = True
        try:
            self.from_vol_combo.clear()
            self.to_vol_combo.clear()

            for v in self._volumes:
                label = f"Том {v}" if v else "Том 0"
                self.from_vol_combo.addItem(label, v)
                self.to_vol_combo.addItem(label, v)

            if self._volumes:
                first_vol = self._volumes[0]
                last_vol = self._volumes[-1]

                self._populate_num_combo(self.from_num_combo, first_vol)
                self.from_vol_combo.setCurrentIndex(0)
                self.from_num_combo.setCurrentIndex(0)

                self._populate_num_combo(self.to_num_combo, last_vol)
                self.to_vol_combo.setCurrentIndex(len(self._volumes) - 1)
                last_ch_idx = self.to_num_combo.count() - 1
                self.to_num_combo.setCurrentIndex(max(0, last_ch_idx))

                self._from_idx = 0
                self._to_idx = len(self._ordered_pairs) - 1
            else:
                self.from_num_combo.clear()
                self.to_num_combo.clear()
                self._from_idx = 0
                self._to_idx = 0
        finally:
            self._is_updating = False

        self._update_summary()

    def _on_from_vol_changed(self, index: int) -> None:
        if self._is_updating or index < 0:
            return
        vol = self.from_vol_combo.itemData(index)
        prev_num = self.from_num_combo.currentData()

        self._is_updating = True
        try:
            self._populate_num_combo(self.from_num_combo, vol)
            new_idx = self.from_num_combo.findData(prev_num)
            if new_idx >= 0:
                self.from_num_combo.setCurrentIndex(new_idx)
            else:
                self.from_num_combo.setCurrentIndex(0)
        finally:
            self._is_updating = False

        self._validate_and_emit(sender="from")

    def _on_from_num_changed(self, index: int) -> None:
        if self._is_updating or index < 0:
            return
        self._validate_and_emit(sender="from")

    def _on_to_vol_changed(self, index: int) -> None:
        if self._is_updating or index < 0:
            return
        vol = self.to_vol_combo.itemData(index)
        prev_num = self.to_num_combo.currentData()

        self._is_updating = True
        try:
            self._populate_num_combo(self.to_num_combo, vol)
            new_idx = self.to_num_combo.findData(prev_num)
            if new_idx >= 0:
                self.to_num_combo.setCurrentIndex(new_idx)
            else:
                last_idx = self.to_num_combo.count() - 1
                self.to_num_combo.setCurrentIndex(max(0, last_idx))
        finally:
            self._is_updating = False

        self._validate_and_emit(sender="to")

    def _on_to_num_changed(self, index: int) -> None:
        if self._is_updating or index < 0:
            return
        self._validate_and_emit(sender="to")

    def _set_from_pair(self, pair: Tuple[str, str]) -> None:
        vol, num = pair
        vol_idx = self.from_vol_combo.findData(vol)
        if vol_idx >= 0:
            self.from_vol_combo.setCurrentIndex(vol_idx)
            self._populate_num_combo(self.from_num_combo, vol)
            num_idx = self.from_num_combo.findData(num)
            if num_idx >= 0:
                self.from_num_combo.setCurrentIndex(num_idx)

    def _set_to_pair(self, pair: Tuple[str, str]) -> None:
        vol, num = pair
        vol_idx = self.to_vol_combo.findData(vol)
        if vol_idx >= 0:
            self.to_vol_combo.setCurrentIndex(vol_idx)
            self._populate_num_combo(self.to_num_combo, vol)
            num_idx = self.to_num_combo.findData(num)
            if num_idx >= 0:
                self.to_num_combo.setCurrentIndex(num_idx)

    def _validate_and_emit(self, sender: str) -> None:
        if self._is_updating or not self._ordered_pairs:
            return

        from_vol = self.from_vol_combo.currentData()
        from_num = self.from_num_combo.currentData()
        to_vol = self.to_vol_combo.currentData()
        to_num = self.to_num_combo.currentData()

        if from_vol is None or from_num is None or to_vol is None or to_num is None:
            return

        from_pair = (str(from_vol), str(from_num))
        to_pair = (str(to_vol), str(to_num))

        from_idx = self._pair_to_idx.get(from_pair, 0)
        to_idx = self._pair_to_idx.get(to_pair, len(self._ordered_pairs) - 1)

        if from_idx > to_idx:
            self._is_updating = True
            try:
                if sender == "from":
                    self._set_to_pair(from_pair)
                    to_idx = from_idx
                else:
                    self._set_from_pair(to_pair)
                    from_idx = to_idx
            finally:
                self._is_updating = False

        self._from_idx = from_idx
        self._to_idx = to_idx
        self._update_summary()
        self.range_changed.emit(from_idx, to_idx)

    def reset(self) -> None:
        """Сбрасывает диапазон к полному списку глав."""
        if not self._ordered_pairs:
            return
        self._is_updating = True
        try:
            first_pair = self._ordered_pairs[0]
            last_pair = self._ordered_pairs[-1]
            self._set_from_pair(first_pair)
            self._set_to_pair(last_pair)
            self._from_idx = 0
            self._to_idx = len(self._ordered_pairs) - 1
        finally:
            self._is_updating = False

        self._update_summary()
        self.range_changed.emit(self._from_idx, self._to_idx)

    def _update_summary(self) -> None:
        total = len(self._ordered_pairs)
        if total == 0:
            self.summary_label.setText("Нет глав")
            self.reset_btn.setEnabled(False)
            return

        is_active = self.is_range_active()
        self.reset_btn.setEnabled(is_active)

        selected_count = max(0, self._to_idx - self._from_idx + 1)
        if not is_active:
            self.summary_label.setText(f"Все главы ({total})")
        else:
            self.summary_label.setText(f"Выбрано глав: {selected_count} из {total}")

    def is_range_active(self) -> bool:
        """Проверяет, активен ли диапазон."""
        if not self._ordered_pairs:
            return False
        return self._from_idx > 0 or self._to_idx < len(self._ordered_pairs) - 1

    def get_range_indices(self) -> Tuple[int, int]:
        """Возвращает текущие индексы диапазона (from_idx, to_idx)."""
        return self._from_idx, self._to_idx

    def clear(self) -> None:
        """Очищает данные попапа."""
        self._ordered_pairs.clear()
        self._pair_to_idx.clear()
        self._vol_to_chapters.clear()
        self._volumes.clear()
        self._from_idx = 0
        self._to_idx = 0
        self._is_updating = True
        try:
            self.from_vol_combo.clear()
            self.from_num_combo.clear()
            self.to_vol_combo.clear()
            self.to_num_combo.clear()
        finally:
            self._is_updating = False
        self._update_summary()


class EmptyStateOverlay(QFrame):
    """Интерактивный оверлей пустого состояния при активных фильтрах с кнопками сброса."""

    MIN_WIDTH: int = 320
    MAX_WIDTH: int = 460

    def __init__(self, viewport: Optional[QWidget], chapters_widget: "ChaptersWidget"):
        super().__init__(viewport)
        self._viewport = viewport
        self.chapters_widget = chapters_widget
        self._last_filters: Optional[Tuple[str, Optional[str], bool]] = None
        self._empty_novel_mode: bool = False
        self._empty_novel_message: Optional[str] = None
        self.setObjectName("emptyStateOverlay")
        self.setVisible(False)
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
        if not self.isVisible() or not self._viewport:
            return
        margin = 16
        avail = max(160, self._viewport.width() - margin)
        w = min(self.MAX_WIDTH, avail)
        w = max(w, min(self.MIN_WIDTH, avail))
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
                SVG_TAG,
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
        self._clear_filter_rows()
        self.title_label.setText("В этой новелле пока нет глав")
        subtitle = message or "Главы для данного произведения ещё не добавлены или отсутствуют."
        self.subtitle_label.setText(subtitle)
        self.reset_all_btn.setVisible(False)
        self.setVisible(True)
        self.reposition()

    def update_theme(self) -> None:
        """Обновляет тему иконок и геометрию при смене оформления приложения."""
        self._update_shadow()
        if not self.isVisible():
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


@dataclass
class PrecomputedTranslation:
    """Предвычисленная информация об одном переводе главы."""
    branch_id: str
    teams: List[str]
    team_group: Tuple[str, ...]
    priority: int


@dataclass
class PrecomputedChapter:
    """Предвычисленная информация о главе новеллы."""
    chapter_dict: Dict[str, Any]
    volume: str
    number: str
    translations: List[PrecomputedTranslation]
    search_text: str
    order_index: int = 0


class ChaptersWidget(QWidget):
    """Виджет для отображения и выбора глав"""

    def __init__(self, cache: ChapterCache):
        super().__init__()
        self.cache = cache
        self.novel_info: Optional[Dict[str, Any]] = None
        self.chapters_data: Optional[List[Dict[str, Any]]] = None
        self._indexed_volumes: Dict[str, List[PrecomputedChapter]] = {}
        self._range_ordered_pairs: List[Tuple[str, str]] = []
        self._range_pair_index: Dict[Tuple[str, str], int] = {}
        self._range_from_idx: Optional[int] = None
        self._range_to_idx: Optional[int] = None
        self.branches: Dict[str, Any] = {}
        self.team_colors: Dict[str, str] = {}
        self.chapters_state: Dict[Tuple[str, str, str], Qt.CheckState] = {}
        self.branch_priority: Dict[str, int] = {}
        self._branch_shapes: Dict[str, str] = {}
        self._selected_chapters_count = 0
        self._last_stats: Tuple[int, int, int] = (0, 0, 0)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(25)
        self._filter_timer.timeout.connect(self._update_chapters_tree)

        self._setup_ui()
        try:
            get_theme_manager().theme_changed.connect(self._on_theme_changed)
        except Exception:
            pass

        self.select_all_button.setVisible(False)
        self.select_default_button.setVisible(False)
        self.deselect_all_button.setVisible(False)

    def set_api_components(self, api, parser, image_handler):
        """Передает API компоненты в дерево глав для предпросмотра"""
        self._api_components = {
            'api': api,
            'parser': parser,
            'image_handler': image_handler
        }

        if hasattr(self, 'chapters_tree') and hasattr(self.chapters_tree, 'set_api_components'):
            if self.novel_info:
                self.chapters_tree.set_api_components(api, parser, image_handler, self.novel_info)

    def _setup_ui(self):
        """Настройка интерфейса виджета"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(6)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        chapters_container = QWidget()
        chapters_container_layout = QVBoxLayout(chapters_container)
        chapters_container_layout.setContentsMargins(0, 0, 5, 0)
        chapters_container_layout.setSpacing(4)

        self.title_label = QLabel("Главы")
        self.title_label.setObjectName("chaptersTitleLabel")
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        chapters_container_layout.addWidget(self.title_label)

        self.chapters_card = QFrame()
        self.chapters_card.setObjectName("chaptersCard")
        chapters_card_layout = QVBoxLayout(self.chapters_card)
        chapters_card_layout.setContentsMargins(8, 8, 8, 8)
        chapters_card_layout.setSpacing(6)

        self.filter_widget = TranslationFilterWidget()
        chapters_card_layout.addWidget(self.filter_widget)

        self.search_input = ChapterSearchLineEdit()
        self.search_input.setObjectName("chapterSearchInput")
        self.search_input.setPlaceholderText("Поиск по номеру или названию главы (Ctrl+F)...")
        self.search_input.setAccessibleName("Поиск по номеру или названию главы")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setEnabled(False)
        self.search_input.textChanged.connect(self._on_filters_changed)

        self.range_popup = ChapterRangePopup(self)
        self.range_popup.range_changed.connect(self._on_range_changed)
        self.search_input.range_clicked.connect(self._toggle_range_popup)

        search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        search_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        search_shortcut.activated.connect(self._focus_search_input)

        chapters_card_layout.addWidget(self.search_input)

        stats_row = QHBoxLayout()
        stats_row.setContentsMargins(0, 0, 0, 0)
        stats_row.setSpacing(6)

        try:
            stats_muted_color = get_current_tokens().text_muted
        except Exception:
            stats_muted_color = "#888888"

        self.chapters_label = QLabel(
            f'<span style="font-weight:normal; color:{stats_muted_color};">Глав: 0 · Переводов: 0 · Отмечено: 0</span>'
        )
        self.chapters_label.setObjectName("chaptersLabel")
        font = self.chapters_label.font()
        font.setBold(False)
        self.chapters_label.setFont(font)
        stats_row.addWidget(self.chapters_label)
        stats_row.addStretch()

        self.select_all_button = create_icon_button(
            get_svg_icon(SVG_SELECT_ALL),
            "Отметить все главы",
            size=16,
            object_name="selectAllButton",
        )
        stats_row.addWidget(self.select_all_button)

        self.select_default_button = create_icon_button(
            get_svg_icon(SVG_SELECT_DEFAULT),
            "Отметить главы по умолчанию",
            size=16,
            object_name="selectDefaultButton",
        )
        stats_row.addWidget(self.select_default_button)

        self.deselect_all_button = create_icon_button(
            get_svg_icon(SVG_DESELECT_ALL),
            "Снять отметку со всех глав",
            size=16,
            object_name="deselectAllButton",
        )
        stats_row.addWidget(self.deselect_all_button)

        chapters_card_layout.addLayout(stats_row)

        self.chapters_separator = create_horizontal_separator("chaptersSeparator")
        chapters_card_layout.addWidget(self.chapters_separator)

        self.chapters_tree = ChapterTree(self.cache)
        chapters_card_layout.addWidget(self.chapters_tree, 1)

        self.empty_state_overlay = EmptyStateOverlay(self.chapters_tree.viewport(), self)

        chapters_container_layout.addWidget(self.chapters_card, 1)

        settings_container = QWidget()
        settings_layout = QVBoxLayout(settings_container)
        settings_layout.setContentsMargins(5, 0, 0, 0)

        self.settings_widget = SettingsWidget(self.cache)
        self.chapters_tree.set_settings_widget(self.settings_widget)
        settings_layout.addWidget(self.settings_widget)

        self.splitter.addWidget(chapters_container)
        self.splitter.addWidget(settings_container)

        self.splitter.setChildrenCollapsible(False)
        chapters_container.setMinimumWidth(380)
        settings_container.setMinimumWidth(260)

        self.splitter.setSizes([625, 260])
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)

        main_layout.addWidget(self.splitter, 1)

        bottom_container = QWidget()
        bottom_layout = QVBoxLayout(bottom_container)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.addWidget(self.settings_widget.download_panel)
        main_layout.addWidget(bottom_container, 0)

        self.download_panel = self.settings_widget.download_panel
        self.download_button = self.settings_widget.download_button

        self.select_all_button.clicked.connect(
            lambda: self.chapters_tree.set_check_state_for_all_items(Qt.CheckState.Checked)
        )
        self.select_default_button.clicked.connect(self._select_default_chapters)
        self.deselect_all_button.clicked.connect(
            lambda: self.chapters_tree.set_check_state_for_all_items(Qt.CheckState.Unchecked)
        )
        self.filter_widget.filters_changed.connect(self._on_filters_changed)
        self.filter_widget.branch_order_changed.connect(self._on_branch_order_changed)
        self.settings_widget.cache_cleared.connect(self.refresh_cached_chapters)
        self.settings_widget.settings_changed.connect(self._update_download_summary)
        self.settings_widget.formats_changed.connect(self._update_download_summary)
        self.chapters_tree.stats_changed.connect(self._update_stats_label)
        self._apply_tab_order()
        self._update_download_summary()

    def _focus_search_input(self) -> None:
        """Фокусирует поле поиска при нажатии Ctrl+F."""
        if self.search_input.isEnabled():
            self.search_input.setFocus()
            self.search_input.selectAll()

    def clear(self):
        """Очищает виджет от информации о новелле."""
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()
        if hasattr(self, "range_popup") and self.range_popup:
            self.range_popup.hide()
            self.range_popup.clear()
        self.novel_info = None
        self.chapters_data = None
        self._indexed_volumes.clear()
        self._range_ordered_pairs.clear()
        self._range_pair_index.clear()
        self._range_from_idx = None
        self._range_to_idx = None
        self.branches = {}
        self.chapters_state = {}
        self.branch_priority = {}
        self._branch_shapes = {}
        self._selected_chapters_count = 0
        self.search_input.clear()
        self.search_input.setEnabled(False)
        self.search_input.set_range_active(False)
        self.search_input.set_range_enabled(False)
        self.search_input.set_range_tooltip("Фильтр по диапазону глав (нет данных)")
        if hasattr(self, "settings_widget") and self.settings_widget:
            self.settings_widget.set_current_novel_id("")
        self.chapters_tree.clear_chapters_data()
        self.chapters_tree.set_novel_info(None)
        self.filter_widget.clear()
        self._update_stats_label(0, 0, 0)
        self._update_download_summary()

    def _toggle_range_popup(self) -> None:
        """Открывает или закрывает всплывающее окно фильтрации по диапазону."""
        if not self._range_ordered_pairs:
            return

        if self.range_popup.isVisible():
            self.range_popup.hide()
            return

        now = time.monotonic()
        if now - self.range_popup.get_last_close_time() < 0.2:
            return

        self._show_range_popup()

    def _show_range_popup(self) -> None:
        """Позиционирует и отображает всплывающее окно диапазона."""
        if not self._range_ordered_pairs:
            return

        self.range_popup.adjustSize()
        popup_size = self.range_popup.sizeHint()
        popup_w = max(270, popup_size.width())
        popup_h = popup_size.height()

        bottom_right = self.search_input.mapToGlobal(
            QPoint(self.search_input.width(), self.search_input.height() + 2)
        )
        x = bottom_right.x() - popup_w + self.range_popup.SHADOW_PADDING
        y = bottom_right.y() - self.range_popup.SHADOW_PADDING

        screen = self.search_input.screen() or self.screen()
        if screen:
            screen_geom = screen.availableGeometry()
            if x + popup_w - self.range_popup.SHADOW_PADDING > screen_geom.right():
                x = screen_geom.right() - popup_w + self.range_popup.SHADOW_PADDING - 5
            if x + self.range_popup.SHADOW_PADDING < screen_geom.left():
                x = screen_geom.left() - self.range_popup.SHADOW_PADDING + 5
            if y + popup_h - self.range_popup.SHADOW_PADDING > screen_geom.bottom():
                top_right = self.search_input.mapToGlobal(QPoint(self.search_input.width(), 0))
                y = max(screen_geom.top() + 5, top_right.y() - popup_h + self.range_popup.SHADOW_PADDING - 4)

        self.range_popup.move(x, y)
        self.range_popup.show()
        self.range_popup.raise_()
        self.range_popup.setFocus()

    def _on_range_changed(self, from_idx: int, to_idx: int) -> None:
        """Обработчик изменения диапазона глав в попапе."""
        self._range_from_idx = from_idx
        self._range_to_idx = to_idx
        self._update_range_indicator()
        self._on_filters_changed()

    def _range_active(self) -> bool:
        """Проверяет, активен ли фильтр диапазона (ограничивает ли он главы)."""
        if not self._range_ordered_pairs or self._range_from_idx is None or self._range_to_idx is None:
            return False
        total = len(self._range_ordered_pairs)
        return self._range_from_idx > 0 or self._range_to_idx < total - 1

    def _update_range_indicator(self) -> None:
        """Обновляет статус и подсказку иконки фильтра диапазона."""
        if not self._range_ordered_pairs:
            self.search_input.set_range_active(False)
            self.search_input.set_range_enabled(False)
            self.search_input.set_range_tooltip("Фильтр по диапазону глав (нет данных)")
            return

        self.search_input.set_range_enabled(True)
        is_active = self._range_active()
        self.search_input.set_range_active(is_active)

        if is_active and self._range_from_idx is not None and self._range_to_idx is not None:
            from_vol, from_num = self._range_ordered_pairs[self._range_from_idx]
            to_vol, to_num = self._range_ordered_pairs[self._range_to_idx]
            from_text = f"Том {from_vol} Глава {from_num}" if from_vol else f"Глава {from_num}"
            to_text = f"Том {to_vol} Глава {to_num}" if to_vol else f"Глава {to_num}"
            tooltip = f"Диапазон активен:\n{from_text} — {to_text}"
        else:
            total = len(self._range_ordered_pairs)
            tooltip = f"Диапазон:\nВесь список ({total} глав)"

        self.search_input.set_range_tooltip(tooltip)

    def refresh_cached_chapters(self):
        """Публичный метод для обновления статуса кэширования глав."""
        if self.novel_info:
            novel_id = str(self.novel_info.get("id", ""))
            try:
                cached = self.cache.get_cached_chapters(novel_id) if novel_id else set()
            except Exception:
                cached = set()
            self.chapters_tree.set_cached_chapters(cached)

    def flush_filter_updates(self):
        """Принудительно выполняет отложенное обновление дерева глав."""
        if hasattr(self, "_filter_timer") and self._filter_timer.isActive():
            self._filter_timer.stop()
            self._update_chapters_tree()

    def _on_filters_changed(self):
        """Слот для объединения серии сигналов фильтра/поиска через таймер (дебаунс)."""
        self._filter_timer.start(25)

    def update_chapters(self, novel_info: Dict[str, Any], chapters_data: List[Dict[str, Any]]):
        """Обновление списка глав на основе данных новеллы"""
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()

        self.novel_info = novel_info

        merged_chapters: List[Dict[str, Any]] = []
        chapter_by_vol_num: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for raw_ch in chapters_data or []:
            vol_str = str(raw_ch.get("volume", "0"))
            num_str = str(raw_ch.get("number", "0"))
            key = (vol_str, num_str)
            if key not in chapter_by_vol_num:
                ch_copy = dict(raw_ch)
                ch_copy["branches"] = list(raw_ch.get("branches", []) or [])
                chapter_by_vol_num[key] = ch_copy
                merged_chapters.append(ch_copy)
            else:
                existing_entry = chapter_by_vol_num[key]
                if raw_ch.get("name") and raw_ch.get("name") != existing_entry.get("name"):
                    logger.debug(
                        f"Разные названия у дубликатов главы (том {vol_str}, номер {num_str}): "
                        f"'{existing_entry.get('name')}' vs '{raw_ch.get('name')}'"
                    )
                existing_bids = {
                    extract_branch_id(b)
                    for b in existing_entry["branches"]
                    if isinstance(b, (dict, Mapping))
                }
                for b in raw_ch.get("branches", []) or []:
                    if isinstance(b, (dict, Mapping)):
                        bid = extract_branch_id(b)
                        if bid in existing_bids:
                            existing_b = next(
                                (x for x in existing_entry["branches"] if extract_branch_id(x) == bid),
                                None,
                            )
                            if existing_b != b:
                                logger.warning(
                                    f"Конфликт дубликатов для главы том {vol_str}, номер {num_str}, ветка {bid}: "
                                    f"существующая ветка отличается от новой. Использована первая запись."
                                )
                        else:
                            existing_bids.add(bid)
                            existing_entry["branches"].append(b)

        self.chapters_data = merged_chapters
        self.chapters_state.clear()
        self._indexed_volumes.clear()
        self.search_input.clear()
        self.search_input.setEnabled(bool(self.chapters_data))
        self.chapters_tree.clear_chapters_data()
        self.chapters_tree.set_novel_info(novel_info)

        novel_id = str(novel_info.get("id", "")) if novel_info else ""
        if hasattr(self, "settings_widget") and self.settings_widget:
            self.settings_widget.set_current_novel_id(novel_id)

        if not self.chapters_data:
            self.branches.clear()
            self.branch_priority.clear()
            self._branch_shapes.clear()
            self._range_ordered_pairs.clear()
            self._range_pair_index.clear()
            self._range_from_idx = None
            self._range_to_idx = None
            if hasattr(self, "range_popup") and self.range_popup:
                self.range_popup.clear()
            self._update_range_indicator()
            self.filter_widget.update_filters({}, {})
            self.chapters_tree.update_chapters_tree({}, {})
            self._update_stats_label(0, 0, 0)
            if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
                if novel_info:
                    self.empty_state_overlay.show_empty_novel()
                else:
                    self.empty_state_overlay.hide()
            return

        novel_name = get_novel_display_name(novel_info, fallback_id=novel_id)
        cached_chapters: Set[Tuple[str, str, str]] = set()
        if novel_id:
            self.cache.save_novel_info(novel_id, str(novel_name))
            try:
                cached_chapters = self.cache.get_cached_chapters(novel_id)
            except Exception:
                cached_chapters = set()

        self.chapters_tree.set_cached_chapters(cached_chapters)
        self.branches = get_formatted_branches_with_teams(novel_info, self.chapters_data)
        initial_order = compute_natural_branch_order(self.chapters_data, self.branches)

        self._branch_shapes = {
            bid: BRANCH_SHAPES[idx % len(BRANCH_SHAPES)]
            for idx, bid in enumerate(initial_order)
        }
        self.filter_widget.set_branch_shapes(self._branch_shapes)

        branch_team_groups_ordered = {bid: [] for bid in self.branches}
        seen_per_branch = {bid: set() for bid in self.branches}

        for chapter in self.chapters_data or []:
            for branch in chapter.get("branches", []) or []:
                if not isinstance(branch, (dict, Mapping)):
                    continue

                branch_id = extract_branch_id(branch)
                display_group = extract_team_names(branch)
                key_group = tuple(sorted(display_group))

                if key_group not in seen_per_branch.get(branch_id, set()):
                    if branch_id not in branch_team_groups_ordered:
                        branch_team_groups_ordered[branch_id] = []
                        seen_per_branch[branch_id] = set()
                    branch_team_groups_ordered[branch_id].append(display_group)
                    seen_per_branch[branch_id].add(key_group)

        self.filter_widget.update_filters(
            self.branches,
            branch_team_groups_ordered,
            branch_order=initial_order,
            branch_shapes=self._branch_shapes,
        )
        self.team_colors = self.filter_widget.get_team_colors()
        self.chapters_tree.set_team_colors(self.team_colors)

        current_order = self.filter_widget.get_branch_order() or initial_order
        self.branch_priority = {str(bid): idx for idx, bid in enumerate(current_order)}
        self.chapters_tree.set_branch_priority_order(current_order)

        specs = [
            BranchVisualSpec(
                branch_id=str(bid),
                branch_name=self.branches.get(str(bid), {}).get("name", f"Ветка {bid}"),
                shape=self._branch_shapes.get(str(bid), "circle"),
            )
            for bid in current_order
        ]
        self.chapters_tree.set_branch_specs(specs)

        if hasattr(self.chapters_tree, 'set_api_components') and hasattr(self, '_api_components'):
            self.chapters_tree.set_api_components(
                self._api_components['api'],
                self._api_components['parser'],
                self._api_components['image_handler'],
                self.novel_info
            )

        unique_pairs = {
            (str(ch.get("volume", "0")), str(ch.get("number", "0")))
            for ch in (self.chapters_data or [])
        }
        self._range_ordered_pairs = sorted(
            unique_pairs,
            key=lambda p: (parse_volume_number(p[0]), parse_chapter_number(p[1])),
        )
        self._range_pair_index = {
            pair: idx for idx, pair in enumerate(self._range_ordered_pairs)
        }
        self._range_from_idx = 0 if self._range_ordered_pairs else None
        self._range_to_idx = (len(self._range_ordered_pairs) - 1) if self._range_ordered_pairs else None

        if hasattr(self, "range_popup") and self.range_popup:
            self.range_popup.populate(self._range_ordered_pairs)

        self._update_range_indicator()

        self._indexed_volumes = {}
        for chapter in self.chapters_data or []:
            vol_str = str(chapter.get("volume", "0"))
            num_str = str(chapter.get("number", "0"))
            ch_name = str(chapter.get("name", "") or "").strip()

            search_text = f"{num_str} глава {num_str} {ch_name}".casefold()
            order_idx = self._range_pair_index.get((vol_str, num_str), 0)

            precomputed_translations = []
            for branch in chapter.get("branches", []) or []:
                if not isinstance(branch, (dict, Mapping)):
                    continue
                branch_id = extract_branch_id(branch)
                display_group = extract_team_names(branch)
                current_group_tuple = tuple(sorted(display_group))
                teams = list(display_group)

                priority = self.branch_priority.get(str(branch_id), BRANCH_PRIORITY_FALLBACK)

                precomputed_translations.append(
                    PrecomputedTranslation(
                        branch_id=str(branch_id),
                        teams=teams,
                        team_group=current_group_tuple,
                        priority=priority,
                    )
                )

            precomputed_translations.sort(
                key=lambda t: (t.priority, branch_sort_key(t.branch_id))
            )

            if vol_str not in self._indexed_volumes:
                self._indexed_volumes[vol_str] = []

            self._indexed_volumes[vol_str].append(
                PrecomputedChapter(
                    chapter_dict=chapter,
                    volume=vol_str,
                    number=num_str,
                    translations=precomputed_translations,
                    search_text=search_text,
                    order_index=order_idx,
                )
            )

        self.chapters_tree.set_chapters_data(self.chapters_data)
        self._update_chapters_tree()
        self.chapters_tree.select_default_chapters(branch_priority_order=current_order)
        self._apply_tab_order()
        self.chapters_tree.verticalScrollBar().setValue(0)

    def _select_default_chapters(self):
        """Отмечает главы по умолчанию с учетом актуального порядка чипов."""
        order = self.filter_widget.get_branch_order()
        self.chapters_tree.set_branch_priority_order(order)
        self.chapters_tree.select_default_chapters(branch_priority_order=order)

    def _on_branch_order_changed(self, new_order: List[str]):
        """Обработчик изменения порядка чипов веток перевода."""
        self.branch_priority = {str(bid): idx for idx, bid in enumerate(new_order)}
        self.chapters_tree.set_branch_priority_order(new_order)

        for ch_list in self._indexed_volumes.values():
            for ch in ch_list:
                for t in ch.translations:
                    t.priority = self.branch_priority.get(str(t.branch_id), BRANCH_PRIORITY_FALLBACK)
                ch.translations.sort(key=lambda t: (t.priority, branch_sort_key(t.branch_id)))

        self._filter_timer.start(25)
        QTimer.singleShot(0, self._apply_tab_order)

    def _update_chapters_tree(self):
        """Обновление дерева глав с учетом текущих фильтров и поискового запроса"""
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()

        if not self.chapters_data or not self._indexed_volumes:
            self.chapters_tree.update_chapters_tree({}, {})
            self._update_stats_label(0, 0, 0)
            return

        self.chapters_state = self.chapters_tree.save_chapters_state()

        selected_branch_ids = self.filter_widget.get_selected_branch_ids()
        selected_team_groups = self.filter_widget.get_selected_branch_team_groups()
        query = self.search_input.text().strip().casefold()

        filtered_volumes = {}
        is_range_active = self._range_active()
        range_from_idx = self._range_from_idx
        range_to_idx = self._range_to_idx

        for vol_str, ch_list in self._indexed_volumes.items():
            vol_chapters = []
            for ch in ch_list:
                if query and query not in ch.search_text:
                    continue

                if is_range_active and range_from_idx is not None and range_to_idx is not None:
                    if not (range_from_idx <= ch.order_index <= range_to_idx):
                        continue

                available_translations = [
                    {"id": t.branch_id, "teams": t.teams}
                    for t in ch.translations
                    if t.branch_id in selected_branch_ids and (t.branch_id, t.team_group) in selected_team_groups
                ]
                if available_translations:
                    vol_chapters.append((ch.chapter_dict, available_translations))

            if vol_chapters:
                filtered_volumes[vol_str] = vol_chapters

        current_order = self.filter_widget.get_branch_order() or list(self.branches.keys())
        self.chapters_tree.set_branch_priority_order(current_order)
        active_branch_ids = {
            str(bid) for bid in selected_branch_ids
            if any(str(bid) == str(t_bid) for (t_bid, _) in selected_team_groups)
        }
        specs = [
            BranchVisualSpec(
                branch_id=str(bid),
                branch_name=self.branches.get(str(bid), {}).get("name", f"Ветка {bid}"),
                shape=self._branch_shapes.get(str(bid), "circle"),
            )
            for bid in current_order
            if str(bid) in active_branch_ids
        ]
        self.chapters_tree.set_branch_specs(specs)

        self.chapters_tree.update_chapters_tree(filtered_volumes, self.chapters_state)

        has_chapters = bool(self.chapters_data)
        total_filtered = sum(len(chs) for chs in filtered_volumes.values())
        if has_chapters and total_filtered == 0:
            query = self.search_input.text().strip()
            is_range = self._range_active()
            range_desc = None
            if is_range and self._range_from_idx is not None and self._range_to_idx is not None and self._range_ordered_pairs:
                from_vol, from_num = self._range_ordered_pairs[self._range_from_idx]
                to_vol, to_num = self._range_ordered_pairs[self._range_to_idx]
                from_text = f"Том {from_vol} Глава {from_num}" if from_vol else f"Глава {from_num}"
                to_text = f"Том {to_vol} Глава {to_num}" if to_vol else f"Глава {to_num}"
                range_desc = f"{from_text} — {to_text}"
            branches_active = self.filter_widget.is_branch_filter_active()
            if query or range_desc or branches_active:
                if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
                    self.empty_state_overlay.show_for_filters(query, range_desc, branches_active)
            else:
                if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
                    self.empty_state_overlay.show_empty_novel("В главах нет доступных переводов.")
        else:
            if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
                self.empty_state_overlay.hide()

    def flush_stats_updates(self) -> None:
        """Сбрасывает отложенную фильтрацию и таймер пересчета статистики."""
        self.flush_filter_updates()
        self.chapters_tree.flush_stats_updates()

    def get_selected_chapters(self) -> List[Dict[str, Any]]:
        """Возвращает список выбранных для скачивания глав-переводов"""
        self.flush_stats_updates()
        return self.chapters_tree.get_selected_chapters()

    def _on_theme_changed(self, user_mode: str, effective_theme: str, tokens: Any) -> None:
        """Обновляет цветовую разметку статистики при смене темы оформления."""
        if hasattr(self, "_last_stats") and hasattr(self, "chapters_label") and self.chapters_label:
            self._update_stats_label(*self._last_stats)
        if hasattr(self, "search_input") and self.search_input:
            self.search_input.set_range_active(self._range_active())
        if hasattr(self, "range_popup") and self.range_popup:
            self.range_popup.update()
        if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
            self.empty_state_overlay.update_theme()

    def _update_stats_label(self, total_chapters: int, total_translations: int, selected_translations: int):
        """Обновляет текст метки с информацией о количестве глав"""
        self._last_stats = (total_chapters, total_translations, selected_translations)
        self._selected_chapters_count = selected_translations
        try:
            stats_muted_color = get_current_tokens().text_muted
        except Exception:
            stats_muted_color = "#888888"

        self.chapters_label.setText(
            f'<span style="font-weight:normal; color:{stats_muted_color};">Глав: {total_chapters} · Переводов: {total_translations} · Отмечено: {selected_translations}</span>'
        )

        is_visible = total_translations > 0
        self.select_all_button.setVisible(is_visible)
        self.select_default_button.setVisible(is_visible)
        self.deselect_all_button.setVisible(is_visible)
        self._update_download_summary()

    def _update_download_summary(self):
        """Синхронизирует строку-сводку и доступность кнопки скачивания."""
        novel_loaded = bool(self.novel_info and self.chapters_data)
        if hasattr(self, "settings_widget") and hasattr(self.settings_widget, "update_download_summary"):
            self.settings_widget.update_download_summary(novel_loaded, self._selected_chapters_count)

    def _apply_tab_order(self) -> None:
        """Устанавливает явный порядок перехода по Tab: filter_widget -> search_input -> chapters_tree -> settings_widget."""
        try:
            last_filter_widget = None
            for w in self.filter_widget.get_focus_chain():
                if w:
                    if last_filter_widget and last_filter_widget.window() == w.window():
                        QWidget.setTabOrder(last_filter_widget, w)
                    last_filter_widget = w

            current = last_filter_widget or self.filter_widget
            if self.search_input and current.window() == self.search_input.window():
                QWidget.setTabOrder(current, self.search_input)
                current = self.search_input

            if self.chapters_tree and current.window() == self.chapters_tree.window():
                QWidget.setTabOrder(current, self.chapters_tree)
                current = self.chapters_tree

            for w in self.settings_widget.get_focus_chain():
                if w and current.window() == w.window():
                    QWidget.setTabOrder(current, w)
                    current = w
        except Exception:
            pass