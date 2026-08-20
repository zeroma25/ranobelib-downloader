"""
Виджет для отображения и выбора глав
"""

import base64
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Set, Tuple

from PyQt6.QtCore import QSize, QTimer, Qt
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSplitter, QVBoxLayout, QWidget

from ..branches import branch_sort_key, extract_branch_id, get_formatted_branches_with_teams
from ..cache import ChapterCache
from .chapter_tree import ChapterTree
from .filter_widget import TranslationFilterWidget
from .settings_widget import SettingsWidget


@dataclass
class PrecomputedTranslation:
    """Предвычисленная информация об одном переводе главы."""
    branch_id: str
    teams: List[str]
    team_group: Tuple[str, ...]
    priority: int
    key: Tuple[str, str, str]


@dataclass
class PrecomputedChapter:
    """Предвычисленная информация о главе новеллы."""
    chapter_dict: Dict[str, Any]
    volume: str
    number: str
    translations: List[PrecomputedTranslation]


class ChaptersWidget(QWidget):
    """Виджет для отображения и выбора глав"""

    def __init__(self, cache: ChapterCache):
        super().__init__()
        self.cache = cache
        self.novel_info = None
        self.chapters_data = None
        self._indexed_volumes: Dict[str, List[PrecomputedChapter]] = {}
        self.branches = {}
        self.team_colors = {}
        self.chapters_state = {}
        self.branch_priority: Dict[str, int] = {}

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(25)
        self._filter_timer.timeout.connect(self._update_chapters_tree)

        self._setup_ui()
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
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        filters_widget = QWidget()
        filters_layout = QVBoxLayout(filters_widget)
        filters_layout.setContentsMargins(5, 5, 5, 5)

        self.filter_widget = TranslationFilterWidget()
        filters_layout.addWidget(self.filter_widget)

        self.settings_widget = SettingsWidget(self.cache)
        filters_layout.addWidget(self.settings_widget)

        chapters_widget = QWidget()
        chapters_layout = QVBoxLayout(chapters_widget)
        chapters_layout.setContentsMargins(5, 5, 5, 5)

        header_layout = QHBoxLayout()

        self.chapters_label = QLabel(
            '<b>Главы</b> <span style="font-weight:normal;">(Отображено: 0 | Выбрано: 0)</span>'
        )
        font = self.chapters_label.font()
        font.setBold(False)
        self.chapters_label.setFont(font)
        header_layout.addWidget(self.chapters_label)
        header_layout.addStretch()

        self.select_all_button = QPushButton()
        self.select_all_button.setToolTip("Выбрать все главы")
        self.select_all_button.setObjectName("selectAllButton")
        select_icon_base64 = "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAACXBIWXMAAAsTAAALEwEAmpwYAAAAn0lEQVR4nN2UQQ6DIBAA/UQbn1TTl9TnyqF39B/TgJqgkXbdpYk6R4UZXBKr6jIAT2BgPz3QSAJhoRYvCUQUXx45TwC4A6/cvqxHEmCUu2lpawqEUwZhRu7md6pAOF0qIiO3BNZCtyW3jugGdPNz4A3Ugn3yS04im3JzIBnXYixFA784VKCnwM+OL4FGGfHAwzoJMccJYMP/M+DTOzk/H7uLPObilbBMAAAAAElFTkSuQmCC"
        select_pixmap = QPixmap()
        select_pixmap.loadFromData(base64.b64decode(select_icon_base64))
        self.select_all_button.setIcon(QIcon(select_pixmap))
        self.select_all_button.setIconSize(QSize(16, 16))
        self.select_all_button.setFixedSize(QSize(16, 16))
        header_layout.addWidget(self.select_all_button)

        self.select_default_button = QPushButton()
        self.select_default_button.setToolTip("Выбрать главы по умолчанию")
        self.select_default_button.setObjectName("selectDefaultButton")
        default_icon_base64 = "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAAAXNSR0IArs4c6QAAAARnQU1BAACxjwv8YQUAAAAJcEhZcwAADsMAAA7DAcdvqGQAAACVSURBVEhL7ZRtCoAgDIZnB+k+0T06eHoP2+RFxBipMH+ED6w12LuPDOk/xBhPtsDWi2c7UEYHiaPcKKODxIiwGchU3QZvhoNPk4h3TBlr1HlabL7BavDJatCO/L8CwmYgyzqEOZ76iYI8MEAzSUnk4V+UDS621KQTKS7aOWCxeWeQb9OacooBPF+mu7xYbDD3TIwhegBqO/gGN0mWuAAAAABJRU5ErkJggg=="
        default_pixmap = QPixmap()
        default_pixmap.loadFromData(base64.b64decode(default_icon_base64))
        self.select_default_button.setIcon(QIcon(default_pixmap))
        self.select_default_button.setIconSize(QSize(16, 16))
        self.select_default_button.setFixedSize(QSize(16, 16))
        header_layout.addWidget(self.select_default_button)

        self.deselect_all_button = QPushButton()
        self.deselect_all_button.setToolTip("Снять выбор со всех глав")
        self.deselect_all_button.setObjectName("deselectAllButton")
        deselect_icon_base64 = "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAAAXNSR0IArs4c6QAAAARnQU1BAACxjwv8YQUAAAAJcEhZcwAADsMAAA7DAcdvqGQAAACDSURBVEhL7ZQNCoAgDIVnB+k+0T06eHoP2+QRkog/5KDwgzkFt+dDlP6D937ncBytWI4NbfJgYy8n2uTBRo9lNSjL1i3Iw3hdAIZuR99z8GQKFJkCRVQFnAx4iNWESiKLnBALHBxBpBFpLrU6wJjeX2SQE+JTdGCNMatMRjjQvZPBEF2DJdgZJPXSzgAAAABJRU5ErkJggg=="
        deselect_pixmap = QPixmap()
        deselect_pixmap.loadFromData(base64.b64decode(deselect_icon_base64))
        self.deselect_all_button.setIcon(QIcon(deselect_pixmap))
        self.deselect_all_button.setIconSize(QSize(16, 16))
        self.deselect_all_button.setFixedSize(QSize(16, 16))
        header_layout.addWidget(self.deselect_all_button)

        chapters_layout.addLayout(header_layout)

        self.chapters_tree = ChapterTree(self.cache)
        chapters_layout.addWidget(self.chapters_tree)

        splitter.addWidget(chapters_widget)
        splitter.addWidget(filters_widget)

        splitter.setSizes([750, 300])

        main_layout.addWidget(splitter)

        self.select_all_button.clicked.connect(
            lambda: self.chapters_tree.set_check_state_for_all_items(Qt.CheckState.Checked)
        )
        self.select_default_button.clicked.connect(self.chapters_tree.select_default_chapters)
        self.deselect_all_button.clicked.connect(
            lambda: self.chapters_tree.set_check_state_for_all_items(Qt.CheckState.Unchecked)
        )
        self.filter_widget.filters_changed.connect(self._on_filters_changed)
        self.settings_widget.cache_cleared.connect(self.refresh_cached_chapters)
        self.chapters_tree.stats_changed.connect(self._update_stats_label)
        self._apply_tab_order()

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
        self.chapters_tree.clear_chapters_data()
        self.filter_widget.clear()
        self._update_stats_label(0, 0)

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
        """Слот для объединения серии сигналов фильтра через таймер (дебаунс)."""
        self._filter_timer.start(25)

    def get_selected_chapters_and_formats(self) -> Tuple[List[Dict[str, Any]], List[str], str]:
        """Возвращает кортеж с выбранными главами, форматами и путем сохранения."""
        self.flush_filter_updates()
        selected_chapters = self.get_selected_chapters()
        selected_formats = self.settings_widget.get_selected_formats()
        save_directory = self.settings_widget.get_save_directory()
        return selected_chapters, selected_formats, save_directory

    def get_settings_widget(self) -> SettingsWidget:
        """Возвращает экземпляр виджета настроек."""
        return self.settings_widget

    def update_chapters(self, novel_info: Dict[str, Any], chapters_data: List[Dict[str, Any]]):
        """Обновление списка глав на основе данных новеллы"""
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()

        self.novel_info = novel_info
        self.chapters_data = chapters_data
        self.chapters_state.clear()
        self._indexed_volumes.clear()
        self.chapters_tree.clear_chapters_data()
        
        novel_id = str(novel_info.get("id", ""))
        novel_name = novel_info.get("rus_name") or novel_info.get("eng_name") or novel_info.get("name") or f"Новелла {novel_id}"
        cached_chapters: Set[Tuple[str, str, str]] = set()
        if novel_id:
            self.cache.save_novel_info(novel_id, str(novel_name))
            self.settings_widget.set_current_novel_id(novel_id)
            try:
                cached_chapters = self.cache.get_cached_chapters(novel_id)
            except Exception:
                cached_chapters = set()

        self.chapters_tree.set_cached_chapters(cached_chapters)
        self.branches = get_formatted_branches_with_teams(novel_info, chapters_data)

        sorted_branches = sorted(self.branches.items(), key=lambda item: branch_sort_key(item[0]))

        branch_team_groups_ordered = {bid: [] for bid, _ in sorted_branches}
        seen_global_keys = set()
        seen_per_branch = {bid: set() for bid, _ in sorted_branches}

        self.branch_priority = {}

        for chapter in self.chapters_data or []:
            for branch in chapter.get("branches", []):
                if not isinstance(branch, dict):
                    continue

                branch_id = extract_branch_id(branch)
                teams_list = branch.get("teams", []) or []
                team_names = [team.get("name", "Неизвестный") for team in teams_list]
                if not team_names:
                    team_names = ["Неизвестный"]

                display_group = tuple(team_names)
                key_group = tuple(sorted(team_names))

                if key_group not in seen_global_keys:
                    seen_global_keys.add(key_group)

                if key_group not in seen_per_branch[branch_id]:
                    branch_team_groups_ordered[branch_id].append(display_group)
                    seen_per_branch[branch_id].add(key_group)

                if branch_id not in self.branch_priority:
                    self.branch_priority[branch_id] = len(self.branch_priority)

        self.filter_widget.update_filters(self.branches, branch_team_groups_ordered)
        self.team_colors = self.filter_widget.get_team_colors()
        self.chapters_tree.set_team_colors(self.team_colors)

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

            precomputed_translations = []
            for branch in chapter.get("branches", []):
                branch_id = extract_branch_id(branch)
                teams = []
                current_group_tuple = tuple()

                if isinstance(branch, dict):
                    teams_list = branch.get("teams", []) or []
                    teams = [team.get("name", "Неизвестный") for team in teams_list]
                    if not teams:
                        teams = ["Неизвестный"]
                    current_group_tuple = tuple(sorted(teams))
                elif branch is not None:
                    teams = ["Неизвестный"]
                    current_group_tuple = ("Неизвестный",)

                priority = self.branch_priority.get(str(branch_id), 999999)
                key = (vol_str, num_str, str(branch_id))

                precomputed_translations.append(
                    PrecomputedTranslation(
                        branch_id=str(branch_id),
                        teams=teams,
                        team_group=current_group_tuple,
                        priority=priority,
                        key=key,
                    )
                )

            precomputed_translations.sort(key=lambda t: t.priority)

            if vol_str not in self._indexed_volumes:
                self._indexed_volumes[vol_str] = []

            self._indexed_volumes[vol_str].append(
                PrecomputedChapter(
                    chapter_dict=chapter,
                    volume=vol_str,
                    number=num_str,
                    translations=precomputed_translations,
                )
            )

        self.chapters_tree.set_chapters_data(self.chapters_data)
        self._update_chapters_tree()
        self.chapters_tree.select_default_chapters()
        self._apply_tab_order()
        self.chapters_tree.verticalScrollBar().setValue(0)

    def _update_chapters_tree(self):
        """Обновление дерева глав с учетом текущих фильтров"""
        if hasattr(self, "_filter_timer"):
            self._filter_timer.stop()

        if not self.chapters_data or not self._indexed_volumes:
            return

        self.chapters_state = self.chapters_tree.save_chapters_state()

        selected_branch_ids = self.filter_widget.get_selected_branch_ids()
        selected_team_groups = self.filter_widget.get_selected_team_groups()

        filtered_volumes = {}

        for vol_str, ch_list in self._indexed_volumes.items():
            vol_chapters = []
            for ch in ch_list:
                available_translations = [
                    {"id": t.branch_id, "teams": t.teams}
                    for t in ch.translations
                    if t.branch_id in selected_branch_ids and t.team_group in selected_team_groups
                ]
                if available_translations:
                    vol_chapters.append((ch.chapter_dict, available_translations))

            if vol_chapters:
                filtered_volumes[vol_str] = vol_chapters

        self.chapters_tree.update_chapters_tree(filtered_volumes, self.chapters_state)

    def get_selected_chapters(self) -> List[Dict[str, Any]]:
        """Возвращает список выбранных для скачивания глав-переводов"""
        self.flush_filter_updates()
        return self.chapters_tree.get_selected_chapters()

    def _update_stats_label(self, total_translations: int, selected_translations: int):
        """Обновляет текст метки с информацией о количестве глав"""
        self.chapters_label.setText(
            f'<b>Главы</b> <span style="font-weight:normal;">(Отображено: {total_translations} | Выбрано: {selected_translations})</span>'
        )

        is_visible = total_translations > 0
        self.select_all_button.setVisible(is_visible)
        self.select_default_button.setVisible(is_visible)
        self.deselect_all_button.setVisible(is_visible)

    def _apply_tab_order(self) -> None:
        """Устанавливает явный порядок перехода по Tab."""
        try:
            current = self.chapters_tree

            for w in self.filter_widget.get_focus_chain():
                if w and w.isEnabled():
                    QWidget.setTabOrder(current, w)
                    current = w

            for w in self.settings_widget.get_focus_chain():
                if w and w.isEnabled():
                    QWidget.setTabOrder(current, w)
                    current = w
        except Exception:
            pass 