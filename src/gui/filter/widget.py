"""
Виджет TranslationFilterWidget для отображения и выбора фильтров веток и переводчиков.
"""

from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt6.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QToolButton,
    QWidget,
)

from ...branches import branch_sort_key
from ..branch_visual import BRANCH_SHAPES
from ..resources import (
    SVG_BRANCHES,
    SVG_RESET_ORDER,
    get_svg_icon,
)
from ..theme import get_theme_manager
from ..widgets import PANEL_BAR_HEIGHT
from .chip import BranchChipWidget
from .drag import ChipReorderController, ChipsContainerWidget
from .models import (
    FADE_BUTTON_WIDTH,
    FILTER_BAR_HEIGHT,
    FILTER_BUTTON_ICON_SIZE,
    FILTER_BUTTON_SIZE,
    NAV_BUTTON_HIT_WIDTH,
    SCROLL_STEP,
    TEAM_COLORS,
    TOOLTIP_CHIPS_HELP,
    TOOLTIP_RESET_ORDER,
    BranchWidgetItem,
)
from .scroll import FilterScrollArea, ScrollFadeNavButton, ScrollFadeSmokeOverlay


class TranslationFilterWidget(QFrame):
    """Виджет для отображения и выбора фильтров веток в виде горизонтальных чипов."""

    filters_changed = pyqtSignal()
    branch_order_changed = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("translationFilterBar")
        self._branch_items: Dict[str, BranchWidgetItem] = {}
        self.team_colors: Dict[str, str] = {}
        self._all_branch_ids: Set[str] = set()
        self._all_team_groups: Set[Tuple[str, ...]] = set()
        self._all_branch_team_groups: Set[Tuple[str, Tuple[str, ...]]] = set()
        self._default_branch_order: List[str] = []
        self._current_branch_order: List[str] = []
        self._branch_shapes: Dict[str, str] = {}
        self._setup_ui()
        try:
            get_theme_manager().theme_changed.connect(self._on_theme_changed)
        except Exception:
            pass

    def _on_theme_changed(self, user_mode: str, effective_theme: str, tokens: Any) -> None:
        """Реакция на смену темы оформления."""
        self.update_theme()

    def update_theme(self) -> None:
        """Обновление стилей чипов и элементов при смене темы без испускания бизнес-сигналов."""
        for branch_item in self._branch_items.values():
            if branch_item.chip_widget:
                branch_item.chip_widget._update_team_styles()
                if hasattr(branch_item.chip_widget, "grid_widget"):
                    branch_item.chip_widget.grid_widget.update()
        if hasattr(self, "reset_btn") and self.reset_btn:
            self._update_reset_button_state()
        if hasattr(self, "left_smoke") and self.left_smoke:
            self.left_smoke.update()
        if hasattr(self, "right_smoke") and self.right_smoke:
            self.right_smoke.update()
        if hasattr(self, "left_btn") and self.left_btn:
            self.left_btn.update()
        if hasattr(self, "right_btn") and self.right_btn:
            self.right_btn.update()
        self.update()

    def eventFilter(self, watched, event):
        if watched == getattr(self, "filter_scroll", None) and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
        ):
            self._reposition_nav_buttons()
        return super().eventFilter(watched, event)

    def _setup_ui(self):
        """Настройка интерфейса виджета."""
        self.setFixedHeight(PANEL_BAR_HEIGHT)
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(4)
        main_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.reset_btn = QToolButton(self)
        self.reset_btn.setObjectName("filterResetOrderBtn")
        self.reset_btn.setIcon(get_svg_icon(SVG_BRANCHES, disabled_opacity=0.75))
        self.reset_btn.setIconSize(QSize(FILTER_BUTTON_ICON_SIZE, FILTER_BUTTON_ICON_SIZE))
        self.reset_btn.setToolTip(TOOLTIP_CHIPS_HELP)
        self.reset_btn.setAccessibleName("Подсказка по управлению чипами")
        self.reset_btn.setFixedSize(FILTER_BUTTON_SIZE, FILTER_BUTTON_SIZE)
        self.reset_btn.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self.reset_btn.setCursor(Qt.CursorShape.ArrowCursor)
        self.reset_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.reset_btn.setVisible(False)
        self.reset_btn.setEnabled(False)
        self.reset_btn.clicked.connect(self.reset_branch_order)
        main_layout.addWidget(self.reset_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.filter_scroll = FilterScrollArea(self)
        self.filter_scroll.setObjectName("translationFilterScroll")
        self.filter_scroll.setFixedHeight(FILTER_BAR_HEIGHT)
        self.filter_scroll.setWidgetResizable(True)
        self.filter_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.filter_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.filter_scroll.installEventFilter(self)

        self.chips_container = ChipsContainerWidget(self)
        self.chips_layout = QHBoxLayout(self.chips_container)
        self.chips_layout.setContentsMargins(6, 2, 6, 2)
        self.chips_layout.setSpacing(6)
        self.chips_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.chips_layout.addStretch()

        self.filter_scroll.setWidget(self.chips_container)
        main_layout.addWidget(self.filter_scroll, 1, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.left_smoke = ScrollFadeSmokeOverlay("left", self)
        self.left_smoke.setVisible(False)

        self.left_btn = ScrollFadeNavButton("left", self)
        self.left_btn.clicked.connect(self._scroll_left)
        self.left_btn.setVisible(False)

        self.right_smoke = ScrollFadeSmokeOverlay("right", self)
        self.right_smoke.setVisible(False)

        self.right_btn = ScrollFadeNavButton("right", self)
        self.right_btn.clicked.connect(self._scroll_right)
        self.right_btn.setVisible(False)

        h_bar = self.filter_scroll.horizontalScrollBar()
        if h_bar:
            h_bar.rangeChanged.connect(self._update_nav_buttons)
            h_bar.valueChanged.connect(self._update_nav_buttons)

        self.setVisible(False)

    def _reposition_nav_buttons(self):
        """Позиционирует плавающие кнопки прокрутки и эффект дымки поверх filter_scroll."""
        if (
            not hasattr(self, "filter_scroll")
            or not hasattr(self, "left_btn")
            or not hasattr(self, "right_btn")
            or not hasattr(self, "left_smoke")
            or not hasattr(self, "right_smoke")
        ):
            return

        fs_geo = self.filter_scroll.geometry()
        if fs_geo.width() <= 0 or fs_geo.height() <= 0:
            return

        smoke_w = min(FADE_BUTTON_WIDTH, max(10, fs_geo.width() // 2))
        btn_w = min(NAV_BUTTON_HIT_WIDTH, smoke_w)
        h = fs_geo.height()
        y = fs_geo.y()
        left_x = fs_geo.x()
        right_smoke_x = fs_geo.x() + fs_geo.width() - smoke_w
        right_btn_x = fs_geo.x() + fs_geo.width() - btn_w

        self.left_smoke.setGeometry(left_x, y, smoke_w, h)
        self.right_smoke.setGeometry(right_smoke_x, y, smoke_w, h)

        self.left_btn.setGeometry(left_x, y, btn_w, h)
        self.right_btn.setGeometry(right_btn_x, y, btn_w, h)

        if self.left_smoke.isVisible():
            self.left_smoke.raise_()
        if self.left_btn.isVisible():
            self.left_btn.raise_()
        if self.right_smoke.isVisible():
            self.right_smoke.raise_()
        if self.right_btn.isVisible():
            self.right_btn.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reposition_nav_buttons()
        self._update_nav_buttons()

    def showEvent(self, event):
        super().showEvent(event)
        self._reposition_nav_buttons()
        self._update_nav_buttons()

    def _update_nav_buttons(self, *args):
        self._reposition_nav_buttons()
        h_bar = self.filter_scroll.horizontalScrollBar()
        if not h_bar or h_bar.maximum() <= 0:
            self.left_smoke.setVisible(False)
            self.left_btn.setVisible(False)
            self.right_smoke.setVisible(False)
            self.right_btn.setVisible(False)
            return

        can_scroll_left = h_bar.value() > 0
        can_scroll_right = h_bar.value() < h_bar.maximum()

        self.left_smoke.setVisible(can_scroll_left)
        self.left_btn.setVisible(can_scroll_left)
        self.right_smoke.setVisible(can_scroll_right)
        self.right_btn.setVisible(can_scroll_right)

        if can_scroll_left:
            self.left_smoke.raise_()
            self.left_btn.raise_()
        if can_scroll_right:
            self.right_smoke.raise_()
            self.right_btn.raise_()

    def _scroll_left(self):
        h_bar = self.filter_scroll.horizontalScrollBar()
        if h_bar:
            h_bar.setValue(max(0, h_bar.value() - SCROLL_STEP))

    def _scroll_right(self):
        h_bar = self.filter_scroll.horizontalScrollBar()
        if h_bar:
            h_bar.setValue(min(h_bar.maximum(), h_bar.value() + SCROLL_STEP))

    def _solo_branch(self, solo_branch_id: str):
        """Активирует только указанную ветку; если она уже единственная активная — включает все."""
        other_active = any(
            item.isChecked() for bid, item in self._branch_items.items() if bid != solo_branch_id
        )
        if other_active:
            for bid, item in self._branch_items.items():
                item.setChecked(bid == solo_branch_id)
        else:
            for item in self._branch_items.values():
                item.setChecked(True)

    def _clear_state(self):
        """Синхронно очищает layout и внутренние ссылки на Qt-виджеты."""
        if hasattr(self, "chips_container") and self.chips_container:
            self.chips_container.reset_drag_state()
        for item in self._branch_items.values():
            if item.chip_widget and item.chip_widget.popup:
                item.chip_widget.popup.close()
                item.chip_widget.popup.deleteLater()
                item.chip_widget.popup = None
        self._clear_layout(self.chips_layout)
        self.filter_scroll.horizontalScrollBar().setValue(0)
        self._branch_items.clear()
        self.team_colors = {}
        self._all_branch_ids = set()
        self._all_team_groups = set()
        self._all_branch_team_groups = set()
        self._default_branch_order = []
        self._current_branch_order = []
        if hasattr(self, "reset_btn"):
            self.reset_btn.setVisible(False)
            self.reset_btn.setEnabled(False)
            self.reset_btn.setIcon(get_svg_icon(SVG_BRANCHES, disabled_opacity=0.75))
            self.reset_btn.setToolTip(TOOLTIP_CHIPS_HELP)
            self.reset_btn.setAccessibleName("Подсказка по управлению чипами")
            self.reset_btn.setCursor(Qt.CursorShape.ArrowCursor)

    def clear(self):
        """Очищает фильтры и скрывает панель."""
        self._clear_state()
        self.setVisible(False)

    def update_filters(
        self,
        branches: Dict[str, Dict[str, Any]],
        team_groups_by_branch: Dict[str, List[Tuple[str, ...]]],
        branch_order: Optional[List[str]] = None,
        branch_shapes: Optional[Dict[str, str]] = None,
    ):
        """Обновление фильтров на основе данных о ветках и командах."""
        self._clear_state()

        if not branches:
            self.setVisible(False)
            return

        self._all_branch_ids = set(branches.keys())
        self._all_branch_team_groups = {
            (bid, tuple(sorted(g)))
            for bid, teams in team_groups_by_branch.items()
            for g in (teams or [("Неизвестный",)])
            if g
        }
        self._all_team_groups = {
            tuple(sorted(g))
            for teams in team_groups_by_branch.values()
            for g in (teams or [("Неизвестный",)])
            if g
        }
        self._branch_shapes = dict(branch_shapes or {})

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

        if branch_order:
            ordered_keys = [bid for bid in branch_order if bid in branches]
            remaining = [bid for bid in branches if bid not in ordered_keys]
            remaining.sort(key=branch_sort_key)
            effective_order = ordered_keys + remaining
        else:
            effective_order = [
                item[0]
                for item in sorted(branches.items(), key=lambda item: branch_sort_key(item[0]))
            ]

        self._default_branch_order = list(effective_order)
        self._current_branch_order = list(effective_order)

        total_teams = sum(len(teams) for teams in team_groups_by_branch.values())
        if len(branches) <= 1 and total_teams <= 1:
            self.setVisible(False)
            return

        self.setVisible(True)

        for idx, branch_id in enumerate(effective_order):
            branch_info = branches[branch_id]
            teams_in_branch = team_groups_by_branch.get(branch_id, [])
            if not teams_in_branch:
                teams_in_branch = [("Неизвестный",)]

            shape = self._branch_shapes.get(
                branch_id, BRANCH_SHAPES[idx % len(BRANCH_SHAPES)]
            )

            chip = BranchChipWidget(
                branch_id=branch_id,
                branch_info=branch_info,
                team_groups=teams_in_branch,
                team_colors=self.team_colors,
                shape=shape,
                parent=self.chips_container,
            )

            branch_item = BranchWidgetItem(
                branch_id=branch_id,
                teams=chip.teams,
                chip_widget=chip,
            )
            self._branch_items[branch_id] = branch_item

            chip.filters_changed.connect(self.filters_changed.emit)
            chip.solo_requested.connect(self._solo_branch)
            self.chips_layout.addWidget(chip, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.chips_layout.addStretch()
        self._update_reset_button_state()
        self._update_nav_buttons()

    def set_branch_shapes(self, branch_shapes: Dict[str, str]) -> None:
        """Обновляет формы для чипов веток."""
        self._branch_shapes = dict(branch_shapes)
        for chip in self.get_chips():
            if chip.branch_id in self._branch_shapes:
                chip.shape = self._branch_shapes[chip.branch_id]
                chip._update_team_styles()

    def get_chips(self) -> List[BranchChipWidget]:
        """Возвращает список чипов в текущем визуальном порядке в layout."""
        chips = []
        for i in range(self.chips_layout.count()):
            item = self.chips_layout.itemAt(i)
            if item and item.widget() and isinstance(item.widget(), BranchChipWidget):
                chips.append(item.widget())
        return chips

    def get_branch_order(self) -> List[str]:
        """Возвращает текущий список ID веток в порядке следования чипов слева направо."""
        chips = self.get_chips()
        if chips:
            return [c.branch_id for c in chips]
        return list(self._current_branch_order)

    def reorder_branches(self, new_order: List[str]):
        """Переставляет чипы в layout в соответствии с новым порядком new_order."""
        ChipReorderController.reorder_branches(self, new_order)

    def move_chip_relative(self, branch_id: str, delta: int) -> bool:
        """Смещает чип с branch_id на delta позиций (например, -1 влево, +1 вправо)."""
        return ChipReorderController.move_chip_relative(self, branch_id, delta)

    def reset_branch_order(self):
        """Сбрасывает порядок чипов к исходному по умолчанию."""
        ChipReorderController.reset_branch_order(self)

    def handle_chip_drop(self, branch_id: str, target_index: int):
        """Обработчик завершения перетаскивания чипа на позицию target_index."""
        ChipReorderController.handle_chip_drop(self, branch_id, target_index)

    def _update_reset_button_state(self):
        if hasattr(self, "reset_btn"):
            has_multiple = len(self._current_branch_order) > 1
            self.reset_btn.setVisible(has_multiple)
            is_modified = (
                bool(self._default_branch_order)
                and self._current_branch_order != self._default_branch_order
            )
            if is_modified:
                self.reset_btn.setIcon(get_svg_icon(SVG_RESET_ORDER))
                self.reset_btn.setToolTip(TOOLTIP_RESET_ORDER)
                self.reset_btn.setAccessibleName("Сбросить порядок веток по умолчанию")
                self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                self.reset_btn.setEnabled(True)
            else:
                self.reset_btn.setIcon(get_svg_icon(SVG_BRANCHES, disabled_opacity=0.75))
                self.reset_btn.setToolTip(TOOLTIP_CHIPS_HELP)
                self.reset_btn.setAccessibleName("Подсказка по управлению чипами")
                self.reset_btn.setCursor(Qt.CursorShape.ArrowCursor)
                self.reset_btn.setEnabled(False)

    def get_selected_branch_ids(self) -> Set[str]:
        """Возвращает множество выбранных веток перевода."""
        if not self._branch_items:
            return set(self._all_branch_ids)
        return {
            branch_id
            for branch_id, item in self._branch_items.items()
            if item.isChecked()
        }

    def get_selected_team_groups(self) -> Set[Tuple[str, ...]]:
        """Возвращает множество выбранных групп команд."""
        if not self._branch_items:
            return set(self._all_team_groups)
        selected = set()
        for _branch_id, item in self._branch_items.items():
            for team in item.teams:
                if team.isChecked():
                    selected.add(team.team_group)
        return selected

    def get_selected_branch_team_groups(self) -> Set[Tuple[str, Tuple[str, ...]]]:
        """Возвращает множество выбранных пар (branch_id, team_group)."""
        if not self._branch_items:
            return set(self._all_branch_team_groups)
        selected_groups = set()
        for branch_id, item in self._branch_items.items():
            if item.isChecked():
                for team in item.teams:
                    if team.isChecked():
                        selected_groups.add((branch_id, team.team_group))
        return selected_groups

    def get_team_colors(self) -> Dict[str, str]:
        """Возвращает словарь цветов для команд."""
        return self.team_colors

    def get_focus_chain(self) -> List[QWidget]:
        """Возвращает виджеты (в фокус-цепочке) в порядке их визуального расположения."""
        chain: List[QWidget] = []
        if hasattr(self, "reset_btn") and self.reset_btn.isVisible() and self.reset_btn.isEnabled():
            chain.append(self.reset_btn)
        if hasattr(self, "left_btn") and self.left_btn.isVisible() and self.left_btn.isEnabled():
            chain.append(self.left_btn)
        for chip in self.get_chips():
            chain.append(chip)
            if chip.menu_button:
                chain.append(chip.menu_button)
        if hasattr(self, "right_btn") and self.right_btn.isVisible() and self.right_btn.isEnabled():
            chain.append(self.right_btn)
        return chain

    def _clear_layout(self, layout):
        """Очищает все элементы из layout."""
        while layout.count():
            child = layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def is_branch_filter_active(self) -> bool:
        """Проверяет, отключены ли какие-либо ветки или команды перевода."""
        if not self._branch_items:
            return False
        return any(
            not item.isChecked() or any(not team.isChecked() for team in item.teams)
            for item in self._branch_items.values()
        )

    def select_all_branches_and_teams(self) -> None:
        """Включает все ветки и все команды перевода."""
        if not self._branch_items:
            return
        changed = False
        for item in self._branch_items.values():
            if not item.isChecked():
                item.setChecked(True)
                changed = True
            for team in item.teams:
                if not team.isChecked():
                    team.setChecked(True)
                    changed = True
        if changed:
            self.filters_changed.emit()
