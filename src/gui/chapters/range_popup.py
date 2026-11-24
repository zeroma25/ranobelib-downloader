"""
Компоненты поиска и выбора диапазона глав (попап и поле ввода).
"""

import time
from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import QEvent, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QKeyEvent,
    QPaintEvent,
    QPainter,
    QPen,
)
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..floating import FLOATING_SHADOW_PADDING, paint_floating_card
from ..resources import (
    SVG_RANGE_FILTER,
    SVG_RANGE_FILTER_ACTIVE,
    SVG_SEARCH,
    get_svg_icon,
)
from ..theme import get_current_tokens
from ..widgets import CursorAdaptiveLineEdit, ThemedComboBox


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
        button = self._get_range_button()
        if button is not None:
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setAccessibleName(self.range_action.text())
            button.installEventFilter(self)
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

    def eventFilter(self, watched, event):
        if watched is self._range_button:
            if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._range_button.click()
                event.accept()
                return True
            if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut, QEvent.Type.DynamicPropertyChange):
                self.update()
        return super().eventFilter(watched, event)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Отрисовывает поле и рамку активности или клавиатурного фокуса диапазона."""
        super().paintEvent(event)
        btn = self._get_range_button()
        keyboard_focus = btn is not None and btn.property("keyboard_focus") == "true"
        if self.property("range_active") == "true" or keyboard_focus:
            if btn is not None and btn.isVisible():
                painter = QPainter(self)
                try:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    center = QRectF(btn.geometry()).center()
                    w = 22.0
                    h = 16.0
                    target = QRectF(center.x() - w / 2.0, center.y() - h / 2.0, w, h)
                    tokens = get_current_tokens()
                    color = tokens.border_focus if keyboard_focus else tokens.accent
                    if not self.isEnabled() or not btn.isEnabled():
                        color = tokens.text_disabled
                    painter.setPen(QPen(QColor(color), 2.0 if keyboard_focus else 1.0))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(target, 2.0, 2.0)
                finally:
                    painter.end()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Escape:
            if self.text():
                self.clear()
            event.accept()
            return
        super().keyPressEvent(event)


class ChapterRangePopup(QFrame):
    """Всплывающее окно для выбора диапазона глав (От том+глава — До том+глава)."""

    range_changed = pyqtSignal(int, int)
    SHADOW_PADDING: int = FLOATING_SHADOW_PADDING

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
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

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
        painter = QPainter(self)
        if not painter.isActive():
            return
        try:
            paint_floating_card(painter, self.rect(), pad=self.SHADOW_PADDING)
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
                button = parent.search_input._get_range_button()
                target = button if button is not None and button.isVisible() and button.isEnabled() else parent.search_input
                target.setFocus(Qt.FocusReason.OtherFocusReason)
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
            self.summary_label.setText(f"Глав в диапазоне: {selected_count} из {total}")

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
