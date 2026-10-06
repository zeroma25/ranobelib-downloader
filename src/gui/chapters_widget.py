"""
Модуль обратной совместимости (re-export shim) для ChaptersWidget.
Основная реализация перенесена в пакет src.gui.chapters.
"""

from .chapters import (
    BRANCH_PRIORITY_FALLBACK,
    ChapterRangePopup,
    ChapterSearchLineEdit,
    ChaptersWidget,
    EmptyStateOverlay,
    PrecomputedChapter,
    PrecomputedTranslation,
    build_indexed_volumes,
    compute_range_ordered_pairs,
    merge_duplicate_chapters,
)
from .theme import get_current_tokens

__all__ = [
    "BRANCH_PRIORITY_FALLBACK",
    "ChapterRangePopup",
    "ChapterSearchLineEdit",
    "ChaptersWidget",
    "EmptyStateOverlay",
    "PrecomputedChapter",
    "PrecomputedTranslation",
    "build_indexed_volumes",
    "compute_range_ordered_pairs",
    "get_current_tokens",
    "merge_duplicate_chapters",
]