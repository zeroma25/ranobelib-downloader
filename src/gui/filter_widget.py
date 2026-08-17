"""
Виджет для отображения фильтров веток и команд переводчиков
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Set, Tuple

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..branches import branch_sort_key

TEAM_COLORS = [
    "#ff6b6b",
    "#739dff",
    "#51cf66",
    "#fcc419",
    "#cc5de8",
    "#22b8cf",
    "#f06595",
    "#a9e34b",
    "#ff922b",
    "#20c997",
    "#a78bfa",
    "#e8590c",
    "#66d9e8",
    "#ffd43b",
    "#da77f2",
    "#38d9a9",
]


@dataclass
class TeamWidgetItem:
    """Внутреннее UI-состояние одной группы-команды."""

    container: QWidget
    checkbox: QCheckBox
    prefix_label: QLabel
    name_label: QLabel
    original_stylesheet: str
    team_group: Tuple[str, ...]


@dataclass
class BranchWidgetItem:
    """Внутреннее UI-состояние одной ветки перевода и её команд."""

    branch_id: str
    checkbox: QCheckBox
    teams: List[TeamWidgetItem] = field(default_factory=list)


class TranslationFilterWidget(QWidget):
    """Виджет для отображения и выбора фильтров переводов"""

    filters_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._branch_items: Dict[str, BranchWidgetItem] = {}
        self.team_colors: Dict[str, str] = {}
        self._setup_ui()

    def _setup_ui(self):
        """Настройка интерфейса виджета"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        translations_title_label = QLabel("Переводчики")
        font = translations_title_label.font()
        font.setBold(True)
        translations_title_label.setFont(font)
        main_layout.addWidget(translations_title_label)

        translations_frame = QFrame()
        translations_frame.setObjectName("contentFrame")
        branches_layout = QVBoxLayout(translations_frame)
        branches_layout.setContentsMargins(5, 3, 3, 3)

        branches_scroll = QScrollArea()
        branches_scroll.setWidgetResizable(True)
        branches_content = QWidget()
        self.branches_layout = QVBoxLayout(branches_content)
        self.branches_layout.setContentsMargins(0, 0, 0, 5)
        self.branches_layout.setSpacing(3)
        branches_scroll.setWidget(branches_content)
        branches_layout.addWidget(branches_scroll)

        self.branches_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        main_layout.addWidget(translations_frame)

    def _clear_state(self):
        """Синхронно очищает layout и внутренние ссылки на Qt-виджеты."""
        self._clear_layout(self.branches_layout)
        self._branch_items.clear()
        self.team_colors = {}

    def clear(self):
        """Очищает фильтры."""
        self._clear_state()

    def update_filters(
        self,
        branches: Dict[str, Dict[str, Any]],
        team_groups_by_branch: Dict[str, List[Tuple[str, ...]]],
    ):
        """Обновление фильтров на основе данных о ветках и командах."""
        self._clear_state()

        sorted_branches = sorted(branches.items(), key=lambda item: branch_sort_key(item[0]))
        global_team_groups_ordered = []
        seen_global_keys = set()

        for branch_id, teams_list in team_groups_by_branch.items():
            for display_group in teams_list:
                key_group = tuple(sorted(display_group))
                if key_group not in seen_global_keys:
                    global_team_groups_ordered.append(display_group)
                    seen_global_keys.add(key_group)

        clusters = []
        for group_tuple in global_team_groups_ordered:
            current_set = set(group_tuple)
            if not current_set:
                continue

            to_remove = []
            for cluster in clusters:
                if cluster & current_set:
                    current_set |= cluster
                    to_remove.append(cluster)
            for r in to_remove:
                clusters.remove(r)
            clusters.append(current_set)

        for idx, cluster in enumerate(clusters):
            color = TEAM_COLORS[idx % len(TEAM_COLORS)]
            for team_name in cluster:
                self.team_colors[team_name] = color

        for branch_id, branch_info in sorted_branches:
            branch_checkbox = QCheckBox(branch_info["name"])
            branch_checkbox.setChecked(True)

            font = branch_checkbox.font()
            font.setUnderline(True)
            font.setBold(True)
            branch_checkbox.setFont(font)

            self.branches_layout.addWidget(branch_checkbox)

            branch_item = BranchWidgetItem(branch_id=branch_id, checkbox=branch_checkbox)
            self._branch_items[branch_id] = branch_item

            teams_in_branch = team_groups_by_branch.get(branch_id, [])
            teams_count = len(teams_in_branch)

            for i, group_tuple in enumerate(teams_in_branch):
                display_name = ", ".join(group_tuple)
                prefix = "└─ " if i == teams_count - 1 else "├─ "

                team_container = QWidget()
                team_layout = QHBoxLayout(team_container)
                team_layout.setContentsMargins(3, 0, 0, 0)
                team_layout.setSpacing(0)

                prefix_label = QLabel(prefix)
                team_checkbox = QCheckBox()
                team_name_label = QLabel(display_name)

                first_team = group_tuple[0]
                color = self.team_colors.get(first_team, "#e0e0e0")
                original_stylesheet = f"color: {color}; font-style: italic;"
                team_name_label.setStyleSheet(original_stylesheet)

                team_layout.addWidget(prefix_label)
                team_layout.addWidget(team_checkbox)
                team_layout.addWidget(team_name_label)
                team_layout.addStretch()

                team_checkbox.setChecked(True)
                team_checkbox.stateChanged.connect(self.filters_changed.emit)

                self.branches_layout.addWidget(team_container)

                branch_item.teams.append(
                    TeamWidgetItem(
                        container=team_container,
                        checkbox=team_checkbox,
                        prefix_label=prefix_label,
                        name_label=team_name_label,
                        original_stylesheet=original_stylesheet,
                        team_group=tuple(sorted(group_tuple)),
                    )
                )

            branch_checkbox.stateChanged.connect(
                lambda state, item=branch_item: self._on_branch_state_changed(state, item)
            )

    def get_selected_branch_ids(self) -> Set[str]:
        """Возвращает множество выбранных веток перевода"""
        return {
            branch_id
            for branch_id, item in self._branch_items.items()
            if item.checkbox.isChecked()
        }

    def get_selected_team_groups(self) -> Set[Tuple[str, ...]]:
        """Возвращает множество выбранных групп-команд (в виде кортежей)."""
        selected_groups = set()
        for item in self._branch_items.values():
            for team in item.teams:
                if team.checkbox.isChecked():
                    selected_groups.add(team.team_group)
        return selected_groups

    def get_team_colors(self) -> Dict[str, str]:
        """Возвращает словарь цветов для команд"""
        return self.team_colors

    def get_focus_chain(self) -> List[QWidget]:
        """Возвращает виджеты (в фокус-цепочке) в порядке их визуального расположения."""
        chain: List[QWidget] = []
        sorted_items = sorted(
            self._branch_items.values(), key=lambda item: branch_sort_key(item.branch_id)
        )
        for item in sorted_items:
            chain.append(item.checkbox)
            for team in item.teams:
                chain.append(team.checkbox)
        return chain

    def _on_branch_state_changed(self, state: int, branch_item: BranchWidgetItem):
        """Обрабатывает изменение состояния чекбокса ветки."""
        is_enabled = state == Qt.CheckState.Checked.value

        for team in branch_item.teams:
            team.container.setEnabled(is_enabled)

            if is_enabled:
                team.prefix_label.setStyleSheet("")
                team.name_label.setStyleSheet(team.original_stylesheet)
            else:
                disabled_style = "color: #888888;"
                team.prefix_label.setStyleSheet(disabled_style)
                team.name_label.setStyleSheet(f"{disabled_style} font-style: italic;")

        self.filters_changed.emit()

    def _clear_layout(self, layout):
        """Очищает все элементы из layout"""
        while layout.count():
            child = layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
