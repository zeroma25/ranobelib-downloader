"""
Модели данных и константы фильтра веток и команд переводчиков.
"""

from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

from PyQt6.QtWidgets import QLabel, QWidget

from ..theme import get_current_tokens

TOOLTIP_CHIPS_HELP = (
    "Ветки перевода\n"
    "• ЛКМ — включить/выключить ветку\n"
    "• Drag & Drop — перетаскивание для изменения приоритета ветки\n"
    "• Ctrl + ← / → — переместить выбранную ветку влево/вправо\n"
    "• Ctrl + ЛКМ — выбрать только эту ветку (solo-режим)\n"
    "• Меню чипа (▾) или ↓ — меню фильтрация переводчиков ветки"
)
TOOLTIP_RESET_ORDER = "Сбросить порядок веток по умолчанию"

TEAM_COLORS = [
    "#ff6b6b",
    "#739dff",
    "#51cf66",
    "#bc8d00",
    "#cc5de8",
    "#22b8cf",
    "#f06595",
    "#6da412",
    "#ff922b",
    "#20c997",
    "#a78bfa",
    "#e8590c",
    "#13a3b6",
    "#f44cc1",
    "#da77f2",
    "#18a87e",
]

CHIP_HEIGHT = 26
FILTER_BAR_HEIGHT = 30
FILTER_BUTTON_SIZE = 24
FILTER_BUTTON_ICON_SIZE = 18
FADE_BUTTON_WIDTH = 38
NAV_BUTTON_HIT_WIDTH = 20
NAV_BUTTON_ICON_SIZE = 18
SCROLL_STEP = 160
POPUP_DEBOUNCE_DELAY = 0.25
POPUP_MIN_WIDTH = 160
MIME_BRANCH_CHIP = "application/x-branch-chip-id"

GRID_MARKER_SIZE = 7.5
GRID_GAP = 2.0
GRID_PAD = 2.0
GRID_SINGLE_WIDTH = 12


def get_focus_outline_color() -> str:
    """Цвет рамки активного фокуса."""
    return get_current_tokens().accent


def get_row_hover_bg_color() -> str:
    """Цвет подложки строки при наведении курсора."""
    return get_current_tokens().row_hover_bg


def get_disabled_chip_text_color() -> str:
    """Цвет текста отключенного чипа."""
    return get_current_tokens().text_disabled


@dataclass
class TeamWidgetItem:
    """Внутреннее UI-состояние одной группы-команды."""

    name_label: QLabel
    original_stylesheet: str
    team_group: Tuple[str, ...]
    container: Optional[QWidget] = None
    is_checked: bool = True
    chip: Optional[Any] = None

    @property
    def is_menu_item(self) -> bool:
        """True, если элемент находится внутри выпадающего меню (строка), а не на панели чипов."""
        return self.container is not None

    def isChecked(self) -> bool:
        return self.is_checked

    def setChecked(self, checked: bool):
        if self.is_checked != checked:
            self.is_checked = checked
            if self.container and hasattr(self.container, "isChecked") and self.container.isChecked() != checked:
                self.container.setChecked(checked)
            else:
                if self.chip:
                    self.chip._on_team_checkbox_changed()


@dataclass
class BranchWidgetItem:
    """Внутреннее UI-состояние одной ветки перевода и её команд."""

    branch_id: str
    teams: List[TeamWidgetItem] = field(default_factory=list)
    chip_widget: Optional[Any] = None

    @property
    def is_checked(self) -> bool:
        return self.chip_widget.isChecked() if self.chip_widget else True

    def isChecked(self) -> bool:
        return self.is_checked

    def setChecked(self, checked: bool):
        if self.chip_widget:
            self.chip_widget.setChecked(checked)
