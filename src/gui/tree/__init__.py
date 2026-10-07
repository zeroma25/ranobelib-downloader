"""
Пакет дерева глав: виджет, контроллер кэша, контекстное меню, выбор и статистика.
"""

from .cache_actions import (
    CacheSaveWorker,
    ChapterCacheController,
    DownloadDialog,
    _DownloadDialogStub,
    _pluralize_chapters_deletion,
)
from .context_menu import ChapterTreeContextMenuBuilder
from .selection import (
    cycle_chapter_checkbox,
    cycle_volume_checkbox,
    get_canonical_translation_key_for_chapter,
    sync_volume_check_state,
    toggle_translation,
)
from .stats import (
    calculate_tree_stats,
    flush_stats_updates,
    update_stats,
)
from .widget import ChapterTree

__all__ = [
    "ChapterTree",
    "ChapterCacheController",
    "CacheSaveWorker",
    "ChapterTreeContextMenuBuilder",
    "_DownloadDialogStub",
    "DownloadDialog",
    "_pluralize_chapters_deletion",
    "cycle_chapter_checkbox",
    "cycle_volume_checkbox",
    "get_canonical_translation_key_for_chapter",
    "sync_volume_check_state",
    "toggle_translation",
    "calculate_tree_stats",
    "flush_stats_updates",
    "update_stats",
]
