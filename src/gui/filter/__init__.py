"""
Пакет фильтрации веток и переводчиков: виджет, чипы, меню, скролл и модели данных.
"""

from ..branch_visual import (
    get_disabled_popup_text_color,
    get_disabled_team_badge_stylesheet,
    get_team_badge_stylesheet,
)
from .chip import (
    BranchChipWidget,
    ChipMenuButton,
    QuickMenuButton,
    TeamRowWidget,
)
from .drag import (
    ChipReorderController,
    ChipsContainerWidget,
)
from .models import (
    CHIP_HEIGHT,
    FADE_BUTTON_WIDTH,
    FILTER_BAR_HEIGHT,
    FILTER_BUTTON_ICON_SIZE,
    FILTER_BUTTON_SIZE,
    GRID_GAP,
    GRID_MARKER_SIZE,
    GRID_PAD,
    GRID_SINGLE_WIDTH,
    MIME_BRANCH_CHIP,
    NAV_BUTTON_HIT_WIDTH,
    NAV_BUTTON_ICON_SIZE,
    POPUP_DEBOUNCE_DELAY,
    POPUP_MIN_WIDTH,
    SCROLL_STEP,
    TEAM_COLORS,
    TOOLTIP_CHIPS_HELP,
    TOOLTIP_RESET_ORDER,
    BranchWidgetItem,
    TeamWidgetItem,
    get_disabled_chip_text_color,
    get_focus_outline_color,
    get_row_hover_bg_color,
)
from .popup import (
    BranchTeamsPopup,
    TeamGridWidget,
)
from .scroll import (
    FilterScrollArea,
    ScrollFadeNavButton,
    ScrollFadeSmokeOverlay,
)
from .widget import TranslationFilterWidget

__all__ = [
    "TranslationFilterWidget",
    "BranchChipWidget",
    "BranchWidgetItem",
    "ChipMenuButton",
    "QuickMenuButton",
    "TeamRowWidget",
    "TeamWidgetItem",
    "BranchTeamsPopup",
    "TeamGridWidget",
    "FilterScrollArea",
    "ScrollFadeSmokeOverlay",
    "ScrollFadeNavButton",
    "ChipReorderController",
    "ChipsContainerWidget",
    "CHIP_HEIGHT",
    "FILTER_BAR_HEIGHT",
    "FILTER_BUTTON_SIZE",
    "FILTER_BUTTON_ICON_SIZE",
    "FADE_BUTTON_WIDTH",
    "NAV_BUTTON_HIT_WIDTH",
    "NAV_BUTTON_ICON_SIZE",
    "SCROLL_STEP",
    "POPUP_DEBOUNCE_DELAY",
    "POPUP_MIN_WIDTH",
    "MIME_BRANCH_CHIP",
    "GRID_MARKER_SIZE",
    "GRID_GAP",
    "GRID_PAD",
    "GRID_SINGLE_WIDTH",
    "TEAM_COLORS",
    "TOOLTIP_CHIPS_HELP",
    "TOOLTIP_RESET_ORDER",
    "get_focus_outline_color",
    "get_row_hover_bg_color",
    "get_disabled_chip_text_color",
    "get_disabled_popup_text_color",
    "get_team_badge_stylesheet",
    "get_disabled_team_badge_stylesheet",
]
