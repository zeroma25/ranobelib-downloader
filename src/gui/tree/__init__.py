"""
Пакет дерева глав: виджет, контроллер кэша, контекстное меню, выбор и статистика.
"""

from .cache_actions import (
    CacheSaveWorker,
    ChapterCacheController,
    _pluralize_chapters_deletion,
)
from .context_menu import ChapterTreeContextMenuBuilder
from .selection import (
    cycle_chapter_checkbox,
    cycle_volume_checkbox,
    sync_volume_check_state,
    toggle_translation,
)
from .stats import (
    flush_stats_updates,
    update_stats,
)
from .widget import ChapterTree

__all__ = [
    "ChapterTree",
    "ChapterCacheController",
    "CacheSaveWorker",
    "ChapterTreeContextMenuBuilder",
    "_pluralize_chapters_deletion",
    "cycle_chapter_checkbox",
    "cycle_volume_checkbox",
    "sync_volume_check_state",
    "toggle_translation",
    "flush_stats_updates",
    "update_stats",
]
