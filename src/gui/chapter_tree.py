"""
Shim-модуль обратной совместимости для дерева глав.
Основная реализация перенесена в пакет src.gui.tree.
"""

from .chapter_delegate import (
    BRANCH_ID_ROLE,
    BRANCH_SHAPE_ROLE,
    CHAPTER_KEY_ROLE,
    MARKER_DESCRIPTORS_ROLE,
    MARKER_STATES_ROLE,
    TEAM_COLOR_ROLE,
    TEAM_NAME_ROLE,
    TRANSLATION_KEY_ROLE,
)
from .tree import (
    CacheSaveWorker,
    ChapterCacheController,
    ChapterTree,
    ChapterTreeContextMenuBuilder,
    DownloadDialog,
    _DownloadDialogStub,
    _pluralize_chapters_deletion,
)
from .utils import ask_confirmation

__all__ = [
    "ChapterTree",
    "ChapterCacheController",
    "CacheSaveWorker",
    "ChapterTreeContextMenuBuilder",
    "_DownloadDialogStub",
    "DownloadDialog",
    "_pluralize_chapters_deletion",
    "ask_confirmation",
    "CHAPTER_KEY_ROLE",
    "TRANSLATION_KEY_ROLE",
    "MARKER_DESCRIPTORS_ROLE",
    "MARKER_STATES_ROLE",
    "BRANCH_ID_ROLE",
    "BRANCH_SHAPE_ROLE",
    "TEAM_COLOR_ROLE",
    "TEAM_NAME_ROLE",
]
