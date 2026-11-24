"""
Основной виджет отображения и выбора глав новеллы (ChaptersWidget).
"""

import logging
import time
from typing import Any, Callable, Dict, Generator, List, Optional, Tuple

from PyQt6.QtCore import QPoint, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...branches import branch_sort_key, format_chapter_count
from ...cache import ChapterCache
from ...novel_service import get_novel_display_name
from ..branch_visual import BRANCH_SHAPES, BranchVisualSpec
from ..filter import TranslationFilterWidget
from ..resources import (
    SVG_DESELECT_ALL,
    SVG_SELECT_ALL,
    SVG_SELECT_DEFAULT,
    get_svg_icon,
)
from ..settings_widget import SettingsWidget
from ..theme import get_current_tokens, get_theme_manager
from ..tree import ChapterTree
from ..widgets import create_horizontal_separator, create_icon_button
from .empty_state import EmptyStateOverlay
from .model import (
    BRANCH_PRIORITY_FALLBACK,
    PrecomputedChapter,
    PreparedChapters,
    prepare_chapters,
)
from .range_popup import ChapterRangePopup, ChapterSearchLineEdit
from .splitter import SettingsSplitter
from .start_page import ChaptersStartPage

logger = logging.getLogger(__name__)
_POPULATION_BUDGET_SECONDS = 0.008


class ChaptersWidget(QWidget):
    """Виджет для отображения и выбора глав новеллы."""

    novel_selected = pyqtSignal(str)
    retry_requested = pyqtSignal()
    focus_chain_changed = pyqtSignal()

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
        self._population_timer = QTimer(self)
        self._population_timer.setSingleShot(True)
        self._population_timer.timeout.connect(self._populate_next_batch)
        self._population_iterator: Optional[Generator[None, None, None]] = None
        self._population_finished: Optional[Callable[[Optional[str]], None]] = None
        self._population_was_enabled = True
        self._shutdown_requested = False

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

        chapters_container = QWidget()
        chapters_container_layout = QVBoxLayout(chapters_container)
        chapters_container_layout.setContentsMargins(0, 0, 3, 0)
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
        chapters_card_layout.setContentsMargins(0, 0, 0, 0)
        chapters_card_layout.setSpacing(0)

        self.stacked_widget = QStackedWidget(self.chapters_card)
        self.stacked_widget.setObjectName("chaptersStackedWidget")
        chapters_card_layout.addWidget(self.stacked_widget, 1)

        self.start_page = ChaptersStartPage()
        self.start_page.novel_selected.connect(self.novel_selected)
        self.start_page.retry_requested.connect(self.retry_requested)
        self.stacked_widget.addWidget(self.start_page)

        self.working_page = QWidget()
        self.working_page.setObjectName("chaptersWorkingPage")
        working_layout = QVBoxLayout(self.working_page)
        working_layout.setContentsMargins(8, 8, 8, 8)
        working_layout.setSpacing(6)

        self.filter_widget = TranslationFilterWidget(self.working_page)
        working_layout.addWidget(self.filter_widget)

        self.search_input = ChapterSearchLineEdit(self.working_page)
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
        search_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        search_shortcut.activated.connect(self._focus_search_input)

        working_layout.addWidget(self.search_input)

        stats_row = QHBoxLayout()
        stats_row.setContentsMargins(0, 0, 0, 0)
        stats_row.setSpacing(6)

        try:
            stats_muted_color = get_current_tokens().text_muted
        except Exception:
            stats_muted_color = "#888888"

        self.chapters_label = QLabel(
            f'<span style="font-weight:normal; color:{stats_muted_color};">Глав: 0 · Переводов: 0 · Отмечено: 0</span>',
            self.working_page,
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
            "Отметить по одному переводу на главу с учетом приоритета веток",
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

        working_layout.addLayout(stats_row)

        self.chapters_separator = create_horizontal_separator("chaptersSeparator")
        working_layout.addWidget(self.chapters_separator)

        self.chapters_tree = ChapterTree(self.cache)
        working_layout.addWidget(self.chapters_tree, 1)

        self.empty_state_overlay = EmptyStateOverlay(self.chapters_tree.viewport(), self)
        self.chapters_tree.empty_state_overlay = self.empty_state_overlay

        self.stacked_widget.addWidget(self.working_page)
        self.stacked_widget.setCurrentWidget(self.start_page)

        chapters_container_layout.addWidget(self.chapters_card, 1)

        settings_container = QWidget()
        settings_layout = QVBoxLayout(settings_container)
        settings_layout.setContentsMargins(3, 0, 0, 0)

        self.settings_widget = SettingsWidget(self.cache)
        self.chapters_tree.set_settings_widget(self.settings_widget)
        settings_layout.addWidget(self.settings_widget)

        self.splitter = SettingsSplitter(self.chapters_card)
        self.splitter.addWidget(chapters_container)
        self.splitter.addWidget(settings_container)

        self.splitter.setChildrenCollapsible(False)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, True)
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
        self.stacked_widget.currentChanged.connect(self._apply_tab_order)
        self.empty_state_overlay.focus_chain_changed.connect(self._apply_tab_order)
        self._apply_tab_order()
        self._update_download_summary()

    def _focus_search_input(self) -> None:
        """Фокусирует поле поиска при нажатии Ctrl+F только на рабочей странице."""
        if not self.is_working_page():
            return
        if self.search_input.isEnabled():
            self.activateWindow()
            self.search_input.setFocus()
            self.search_input.selectAll()

    def show_prompt(self) -> None:
        """Переключает карточку в состояние стартового приглашения."""
        if hasattr(self, "range_popup") and self.range_popup.isVisible():
            self.range_popup.close()
        if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
            self.empty_state_overlay.hide()
        self.start_page.show_prompt()
        self.stacked_widget.setCurrentWidget(self.start_page)

    def show_loading(self, message: str = "Загружаем список глав...") -> None:
        """Отображает процесс первой сетевой загрузки новеллы."""
        if hasattr(self, "range_popup") and self.range_popup.isVisible():
            self.range_popup.close()
        if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
            self.empty_state_overlay.hide()
        self.start_page.show_loading(message)
        self.stacked_widget.setCurrentWidget(self.start_page)

    def show_preparing(self, message: str = "Подготавливаем список глав...") -> None:
        """Отображает процесс порционного построения дерева глав."""
        if hasattr(self, "range_popup") and self.range_popup.isVisible():
            self.range_popup.close()
        if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
            self.empty_state_overlay.hide()
        self.start_page.show_preparing(message)
        self.stacked_widget.setCurrentWidget(self.start_page)

    def show_cancelling(self, message: str = "Отмена загрузки...") -> None:
        """Отображает статус отмены загрузки или построения."""
        if hasattr(self, "range_popup") and self.range_popup.isVisible():
            self.range_popup.close()
        if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
            self.empty_state_overlay.hide()
        self.start_page.show_cancelling(message)
        self.stacked_widget.setCurrentWidget(self.start_page)

    def show_error(self, error_message: str, retry_url: Optional[str] = None) -> None:
        """Отображает сообщение об ошибке и кнопку повтора."""
        if hasattr(self, "range_popup") and self.range_popup.isVisible():
            self.range_popup.close()
        if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
            self.empty_state_overlay.hide()
        self.start_page.show_error(error_message, retry_url=retry_url)
        self.stacked_widget.setCurrentWidget(self.start_page)

    def show_working_page(self) -> None:
        """Переключает карточку на рабочую страницу со списком глав."""
        self.stacked_widget.setCurrentWidget(self.working_page)
        tree = getattr(self, "chapters_tree", None)
        if tree is not None and hasattr(tree, "_recalculate_visible_lanes"):
            tree._recalculate_visible_lanes(force=True)

    def is_working_page(self) -> bool:
        """Возвращает True, если активна рабочая страница с деревом глав."""
        return self.stacked_widget.currentWidget() is self.working_page

    def set_recent_novels(self, entries: List[Dict[str, str]]) -> None:
        """Передаёт последние новеллы на стартовую страницу."""
        self.start_page.set_recent_novels(entries)
        self._apply_tab_order()

    def set_start_page_busy(self, busy: bool) -> None:
        """Синхронизирует флаг занятости контроллера со стартовой страницей."""
        if hasattr(self, "start_page") and self.start_page:
            self.start_page.set_busy(busy)

    def clear(self):
        """Очищает виджет от информации о новелле и возвращает на стартовую страницу."""
        self.cancel_population()
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()
        if hasattr(self, "range_popup") and self.range_popup:
            self.range_popup.hide()
            self.range_popup.clear()
        if hasattr(self, "empty_state_overlay") and self.empty_state_overlay:
            self.empty_state_overlay.hide()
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
        self.show_prompt()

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
        self.range_popup.from_vol_combo.setFocus(Qt.FocusReason.OtherFocusReason)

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
            tooltip = f"Диапазон:\nВесь список ({format_chapter_count(total)})"

        self.search_input.set_range_tooltip(tooltip)

    def refresh_cached_chapters(self):
        """Публичный метод для обновления статуса кэширования глав."""
        if self.is_shutting_down():
            return
        if self.novel_info:
            novel_id = str(self.novel_info.get("id", ""))
            try:
                cached = self.cache.get_cached_chapters(novel_id) if novel_id else set()
            except Exception:
                cached = set()
            self.chapters_tree.set_cached_chapters(cached)

    def cancel_cache_workers(self, timeout_ms: int = 2000) -> None:
        """Отменяет активные операции кэширования в дереве глав и ожидает их завершения."""
        if hasattr(self, "chapters_tree") and hasattr(self.chapters_tree, "cancel_cache_workers"):
            self.chapters_tree.cancel_cache_workers(timeout_ms)

    def request_shutdown(self) -> None:
        """Запрещает новые операции и останавливает отложенные обновления."""
        self._shutdown_requested = True
        self.cancel_population()
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()
        tree = getattr(self, "chapters_tree", None)
        if tree is not None and hasattr(tree, "request_shutdown"):
            tree.request_shutdown()

    def is_shutting_down(self) -> bool:
        """Признак выполненного решения о закрытии."""
        if getattr(self, "_shutdown_requested", False):
            return True
        tree = getattr(self, "chapters_tree", None)
        return bool(tree is not None and tree.is_shutting_down())

    def request_cancel_cache_workers(self) -> None:
        """Кооперативная отмена воркеров кэша без ожидания."""
        tree = getattr(self, "chapters_tree", None)
        if tree is not None and hasattr(tree, "request_cancel_cache_workers"):
            tree.request_cancel_cache_workers()

    def pending_cache_workers(self):
        """Начатые воркеры кэша до их GUI-cleanup."""
        tree = getattr(self, "chapters_tree", None)
        if tree is not None and hasattr(tree, "pending_cache_workers"):
            return tree.pending_cache_workers()
        return []

    def pending_cover_workers(self):
        """Начатые загрузки обложек до их GUI-cleanup."""
        return self.chapters_tree.pending_cover_workers()

    def flush_filter_updates(self):
        """Принудительно выполняет отложенное обновление дерева глав."""
        if hasattr(self, "_filter_timer") and self._filter_timer.isActive():
            self._filter_timer.stop()
            self._update_chapters_tree()

    def _on_filters_changed(self):
        """Слот для объединения серии сигналов фильтра/поиска через таймер (дебаунс)."""
        if self.is_populating() or self.is_shutting_down():
            return
        self._filter_timer.start(25)

    def is_populating(self) -> bool:
        return self._population_iterator is not None

    def cancel_population(self) -> None:
        """Останавливает порционное построение и восстанавливает состояние сигналов и отрисовки Qt."""
        self._population_timer.stop()
        iterator = self._population_iterator
        self._population_iterator = None
        self._population_finished = None
        if iterator is not None:
            iterator.close()
            self.setEnabled(self._population_was_enabled)

    def closeEvent(self, event) -> None:
        self.request_shutdown()
        super().closeEvent(event)

    def _populate_next_batch(self) -> None:
        iterator = self._population_iterator
        if iterator is None or self.is_shutting_down():
            return
        deadline = time.perf_counter() + _POPULATION_BUDGET_SECONDS
        error = None
        try:
            while True:
                next(iterator)
                if time.perf_counter() >= deadline:
                    self._population_timer.start(0)
                    return
        except StopIteration:
            pass
        except Exception as exc:
            logger.exception("Не удалось заполнить список глав")
            error = str(exc) or type(exc).__name__

        finished = self._population_finished
        self.cancel_population()
        if error is not None:
            self.clear()
        else:
            self.show_working_page()
        self._update_download_summary()
        if finished is not None:
            finished(error)

    def update_chapters(
        self,
        novel_info: Optional[Dict[str, Any]],
        chapters_data: Optional[List[Dict[str, Any]]],
        *,
        prepared: Optional[PreparedChapters] = None,
        incremental: bool = False,
        on_finished: Optional[Callable[[Optional[str]], None]] = None,
    ) -> None:
        """Обновляет главы синхронно или порциями на основе предварительно подготовленных данных."""
        self.cancel_population()
        if self.is_shutting_down():
            return
        if prepared is None:
            prepared = prepare_chapters(novel_info, chapters_data)
        iterator = self._iter_update_chapters(novel_info, prepared)
        if incremental:
            self.show_preparing("Подготавливаем список глав...")
            self._population_was_enabled = self.isEnabled()
            self.setEnabled(False)
            self._population_iterator = iterator
            self._population_finished = on_finished
            self.download_button.setEnabled(False)
            self._population_timer.start(0)
        else:
            for _ in iterator:
                pass
            if novel_info is not None:
                self.show_working_page()
            if on_finished is not None:
                on_finished(None)

    def _iter_update_chapters(
        self, novel_info: Optional[Dict[str, Any]], prepared: PreparedChapters
    ) -> Generator[None, None, None]:
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()

        self.novel_info = novel_info
        self.chapters_data = prepared.chapters
        self.chapters_state.clear()
        self._indexed_volumes.clear()
        self.search_input.clear()
        self.search_input.setEnabled(bool(self.chapters_data))
        self.chapters_tree.clear_chapters_data()
        self.chapters_tree.set_novel_info(novel_info)
        if hasattr(self.chapters_tree, 'set_api_components') and hasattr(self, '_api_components'):
            self.chapters_tree.set_api_components(
                self._api_components['api'],
                self._api_components['parser'],
                self._api_components['image_handler'],
                novel_info,
            )

        novel_id = str(novel_info.get("id", "")) if novel_info else ""
        if hasattr(self, "settings_widget") and self.settings_widget:
            self.settings_widget.set_current_novel_id(novel_id)

        yield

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
        cached_chapters = prepared.cached_chapters
        if cached_chapters is None and novel_id:
            self.cache.save_novel_info(novel_id, str(novel_name))
            try:
                cached_chapters = self.cache.get_cached_chapters(novel_id)
            except Exception:
                cached_chapters = set()

        self.chapters_tree.set_cached_chapters(cached_chapters or set())
        self.branches = prepared.branches
        initial_order = prepared.branch_order

        self._branch_shapes = {
            bid: BRANCH_SHAPES[idx % len(BRANCH_SHAPES)]
            for idx, bid in enumerate(initial_order)
        }
        self.filter_widget.set_branch_shapes(self._branch_shapes)

        self.filter_widget.update_filters(
            self.branches,
            prepared.team_groups,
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

        yield

        self._range_ordered_pairs = prepared.range_pairs
        self._range_pair_index = prepared.range_index
        self._range_from_idx = 0 if self._range_ordered_pairs else None
        self._range_to_idx = (len(self._range_ordered_pairs) - 1) if self._range_ordered_pairs else None

        if hasattr(self, "range_popup") and self.range_popup:
            self.range_popup.populate(self._range_ordered_pairs)

        self._update_range_indicator()

        self._indexed_volumes = prepared.indexed_volumes
        self.chapters_state = {
            key: Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            for key, checked in prepared.initial_states.items()
        }
        volumes = {}
        for vol, chapters in self._indexed_volumes.items():
            entries = [
                (chapter.chapter_dict, [{"id": t.branch_id, "teams": t.teams} for t in chapter.translations])
                for chapter in chapters if chapter.translations
            ]
            if entries:
                volumes[vol] = entries

        self.chapters_tree.set_chapters_data(self.chapters_data)
        self._filter_timer.stop()
        yield
        yield from self.chapters_tree.iter_update_chapters_tree(volumes, self.chapters_state)
        if volumes:
            self.empty_state_overlay.hide()
        else:
            self.empty_state_overlay.show_empty_novel("В главах нет доступных переводов.")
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

    def get_cover_source(self):
        """Возвращает отдельный источник общей обложки книги."""
        return self.chapters_tree.get_cover_source()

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
        if hasattr(self, "start_page") and self.start_page:
            self.start_page.update_theme()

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
        if self.is_populating():
            self.download_button.setEnabled(False)
            return
        novel_loaded = bool(self.novel_info and self.chapters_data)
        if hasattr(self, "settings_widget") and hasattr(self.settings_widget, "update_download_summary"):
            self.settings_widget.update_download_summary(novel_loaded, self._selected_chapters_count)

    def get_focus_chain(self) -> List[QWidget]:
        """Возвращает полный визуальный маршрут текущей страницы и настроек."""
        if self.is_working_page():
            chain = self.filter_widget.get_focus_chain()
            chain.append(self.search_input)
            range_button = self.search_input._get_range_button()
            if range_button is not None:
                chain.append(range_button)
            chain.extend([self.select_all_button, self.select_default_button, self.deselect_all_button])
            if self.empty_state_overlay.isHidden():
                chain.append(self.chapters_tree)
            else:
                chain.extend(self.empty_state_overlay.get_focus_chain())
        else:
            chain = [self.start_page.retry_button, *self.start_page.recent_buttons]
        chain.append(self.splitter.handle(1).expand_button)
        chain.extend(self.settings_widget.get_focus_chain())
        return chain

    def _apply_tab_order(self) -> None:
        """Синхронизирует Tab при смене страницы и динамических действий."""
        tree_available = (
            self.is_working_page()
            and self.empty_state_overlay.isHidden()
            and self.chapters_tree.topLevelItemCount() > 0
        )
        self.chapters_tree.setFocusPolicy(Qt.FocusPolicy.StrongFocus if tree_available else Qt.FocusPolicy.NoFocus)
        chain = self.get_focus_chain()
        anchor = self.previousInFocusChain()
        while anchor is not self and (
            not anchor.focusPolicy() & Qt.FocusPolicy.TabFocus or self.isAncestorOf(anchor)
        ):
            anchor = anchor.previousInFocusChain()
        if anchor is not self:
            chain = [anchor, *chain]
        for first, second in zip(chain, chain[1:]):
            if first.window() == second.window():
                QWidget.setTabOrder(first, second)
        if self.chapters_tree.hasFocus() and not tree_available:
            targets = self.empty_state_overlay.get_focus_chain() + [self.search_input]
            targets.extend(self.settings_widget.get_focus_chain())
            for target in targets:
                if target.isVisible() and target.isEnabled() and target.focusPolicy() & Qt.FocusPolicy.TabFocus:
                    target.setFocus(Qt.FocusReason.OtherFocusReason)
                    break
        self.focus_chain_changed.emit()
