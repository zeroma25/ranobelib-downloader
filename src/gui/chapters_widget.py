"""
Виджет для отображения и выбора глав новеллы с поддержкой поиска,
фильтрации и компактного представления.
"""

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..branches import (
    branch_sort_key,
    compute_natural_branch_order,
    extract_branch_id,
    extract_team_names,
    get_formatted_branches_with_teams,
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
    SVG_SEARCH,
    SVG_SELECT_ALL,
    SVG_SELECT_DEFAULT,
    get_svg_icon,
)
from .settings_widget import SettingsWidget
from .theme import get_current_tokens, get_theme_manager
from .widgets import CursorAdaptiveLineEdit, create_icon_button

logger = logging.getLogger(__name__)

BRANCH_PRIORITY_FALLBACK = 999_999


class ChapterSearchLineEdit(CursorAdaptiveLineEdit):
    """Поле поиска глав с иконкой и очисткой по Esc только при активном фокусе."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.search_action = self.addAction(
            get_svg_icon(SVG_SEARCH),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_action.triggered.connect(self.setFocus)

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Escape:
            if self.text():
                self.clear()
            self.clearFocus()
            event.accept()
            return
        super().keyPressEvent(event)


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


class ChaptersWidget(QWidget):
    """Виджет для отображения и выбора глав"""

    def __init__(self, cache: ChapterCache):
        super().__init__()
        self.cache = cache
        self.novel_info: Optional[Dict[str, Any]] = None
        self.chapters_data: Optional[List[Dict[str, Any]]] = None
        self._indexed_volumes: Dict[str, List[PrecomputedChapter]] = {}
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

        self.filter_widget = TranslationFilterWidget()
        main_layout.addWidget(self.filter_widget)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        chapters_widget = QWidget()
        chapters_layout = QVBoxLayout(chapters_widget)
        chapters_layout.setContentsMargins(0, 0, 3, 0)
        chapters_layout.setSpacing(4)

        header_layout = QHBoxLayout()

        try:
            stats_muted_color = get_current_tokens().text_muted
        except Exception:
            stats_muted_color = "#888888"

        self.chapters_label = QLabel(
            f'<b>Главы</b>&nbsp;&nbsp;<span style="font-weight:normal; color:{stats_muted_color};">Глав: 0 · Переводов: 0 · Отмечено: 0</span>'
        )
        font = self.chapters_label.font()
        font.setBold(False)
        self.chapters_label.setFont(font)
        header_layout.addWidget(self.chapters_label)
        header_layout.addStretch()

        self.select_all_button = create_icon_button(
            get_svg_icon(SVG_SELECT_ALL),
            "Отметить все главы",
            size=16,
            object_name="selectAllButton",
        )
        header_layout.addWidget(self.select_all_button)

        self.select_default_button = create_icon_button(
            get_svg_icon(SVG_SELECT_DEFAULT),
            "Отметить главы по умолчанию",
            size=16,
            object_name="selectDefaultButton",
        )
        header_layout.addWidget(self.select_default_button)

        self.deselect_all_button = create_icon_button(
            get_svg_icon(SVG_DESELECT_ALL),
            "Снять отметку со всех глав",
            size=16,
            object_name="deselectAllButton",
        )
        header_layout.addWidget(self.deselect_all_button)

        chapters_layout.addLayout(header_layout)

        self.search_input = ChapterSearchLineEdit()
        self.search_input.setObjectName("chapterSearchInput")
        self.search_input.setPlaceholderText("Поиск по номеру или названию главы (Ctrl+F)...")
        self.search_input.setAccessibleName("Поиск по номеру или названию главы")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setEnabled(False)
        self.search_input.textChanged.connect(self._on_filters_changed)

        search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        search_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        search_shortcut.activated.connect(self._focus_search_input)

        chapters_layout.addWidget(self.search_input)

        self.chapters_tree = ChapterTree(self.cache)
        chapters_layout.addWidget(self.chapters_tree)

        settings_container = QWidget()
        settings_layout = QVBoxLayout(settings_container)
        settings_layout.setContentsMargins(3, 0, 0, 0)

        self.settings_widget = SettingsWidget(self.cache)
        self.chapters_tree.set_settings_widget(self.settings_widget)
        settings_layout.addWidget(self.settings_widget)

        self.splitter.addWidget(chapters_widget)
        self.splitter.addWidget(settings_container)

        self.splitter.setChildrenCollapsible(False)
        chapters_widget.setMinimumWidth(380)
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
        self.novel_info = None
        self.chapters_data = None
        self._indexed_volumes.clear()
        self.branches = {}
        self.chapters_state = {}
        self.branch_priority = {}
        self._branch_shapes = {}
        self._selected_chapters_count = 0
        self.search_input.clear()
        self.search_input.setEnabled(False)
        if hasattr(self, "settings_widget") and self.settings_widget:
            self.settings_widget.set_current_novel_id("")
        self.chapters_tree.clear_chapters_data()
        self.chapters_tree.set_novel_info(None)
        self.filter_widget.clear()
        self._update_stats_label(0, 0, 0)
        self._update_download_summary()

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
            self.filter_widget.update_filters({}, {})
            self.chapters_tree.update_chapters_tree({}, {})
            self._update_stats_label(0, 0, 0)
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

        self._indexed_volumes = {}
        for chapter in self.chapters_data or []:
            vol_str = str(chapter.get("volume", "0"))
            num_str = str(chapter.get("number", "0"))
            ch_name = str(chapter.get("name", "") or "").strip()

            search_text = f"{num_str} глава {num_str} {ch_name}".casefold()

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

        for vol_str, ch_list in self._indexed_volumes.items():
            vol_chapters = []
            for ch in ch_list:
                if query and query not in ch.search_text:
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

    def _update_stats_label(self, total_chapters: int, total_translations: int, selected_translations: int):
        """Обновляет текст метки с информацией о количестве глав"""
        self._last_stats = (total_chapters, total_translations, selected_translations)
        self._selected_chapters_count = selected_translations
        try:
            stats_muted_color = get_current_tokens().text_muted
        except Exception:
            stats_muted_color = "#888888"

        self.chapters_label.setText(
            f'<b>Главы</b>&nbsp;&nbsp;<span style="font-weight:normal; color:{stats_muted_color};">Глав: {total_chapters} · Переводов: {total_translations} · Отмечено: {selected_translations}</span>'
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