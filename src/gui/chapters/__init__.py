"""
Пакет компонентов отображения, фильтрации и выбора глав новеллы.
"""

from .empty_state import EmptyStateOverlay
from .model import (
    BRANCH_PRIORITY_FALLBACK,
    PrecomputedChapter,
    PrecomputedTranslation,
    build_indexed_volumes,
    compute_range_ordered_pairs,
    merge_duplicate_chapters,
)
from .range_popup import ChapterRangePopup, ChapterSearchLineEdit
from .start_page import ChaptersStartPage
from .widget import ChaptersWidget

__all__ = [
    "BRANCH_PRIORITY_FALLBACK",
    "ChapterRangePopup",
    "ChapterSearchLineEdit",
    "ChaptersStartPage",
    "ChaptersWidget",
    "EmptyStateOverlay",
    "PrecomputedChapter",
    "PrecomputedTranslation",
    "build_indexed_volumes",
    "compute_range_ordered_pairs",
    "merge_duplicate_chapters",
]
