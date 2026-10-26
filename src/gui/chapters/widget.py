"""
Основной виджет отображения и выбора глав новеллы (ChaptersWidget).
"""

import logging
import time
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from PyQt6.QtCore import QPoint, QTimer, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ...branches import (
    branch_sort_key,
    compute_natural_branch_order,
    extract_branch_id,
    extract_team_names,
    get_formatted_branches_with_teams,
)
from ...cache import ChapterCache
from ...novel_service import get_novel_display_name
from ..branch_visual import (
    BRANCH_SHAPES,
    BranchVisualSpec,
)
from ..tree import ChapterTree
from ..filter import TranslationFilterWidget
from ..resources import (
    SVG_DESELECT_ALL,
    SVG_SELECT_ALL,
    SVG_SELECT_DEFAULT,
    get_svg_icon,
)
from ..settings_widget import SettingsWidget
from ..theme import get_current_tokens, get_theme_manager
from ..widgets import (
    create_horizontal_separator,
    create_icon_button,
)
from .empty_state import EmptyStateOverlay
from .model import (
    BRANCH_PRIORITY_FALLBACK,
    PrecomputedChapter,
    build_indexed_volumes,
    compute_range_ordered_pairs,
    merge_duplicate_chapters,
)
from .range_popup import ChapterRangePopup, ChapterSearchLineEdit

logger = logging.getLogger(__name__)


class ChaptersWidget(QWidget):
    """Виджет для отображения и выбора глав новеллы."""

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
        self.chapters_tree.empty_state_overlay = self.empty_state_overlay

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
            self.activateWindow()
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
        self.chapters_data = merge_duplicate_chapters(chapters_data)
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

        self._range_ordered_pairs = compute_range_ordered_pairs(self.chapters_data)
        self._range_pair_index = {
            pair: idx for idx, pair in enumerate(self._range_ordered_pairs)
        }
        self._range_from_idx = 0 if self._range_ordered_pairs else None
        self._range_to_idx = (len(self._range_ordered_pairs) - 1) if self._range_ordered_pairs else None

        if hasattr(self, "range_popup") and self.range_popup:
            self.range_popup.populate(self._range_ordered_pairs)

        self._update_range_indicator()

        self._indexed_volumes = build_indexed_volumes(
            self.chapters_data,
            self.branch_priority,
            self._range_pair_index,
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
