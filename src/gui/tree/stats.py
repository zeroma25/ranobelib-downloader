"""
Логика подсчета и агрегации статистики выбранных глав и томов.
"""

from typing import Any, Tuple
from PyQt6.QtCore import Qt

from ..delegate import TRANSLATION_KEY_ROLE
from .covers import is_cover_item


def calculate_tree_stats(tree: Any) -> Tuple[int, int, int]:
    """Вычисляет статистику глав: (всего глав, всего переводов, отмечено переводов)."""
    total_chapters = 0
    total_translations = 0
    selected_translations = 0

    for i in range(tree.topLevelItemCount()):
        vol_item = tree.topLevelItem(i)
        if vol_item is None or is_cover_item(vol_item):
            continue

        for j in range(vol_item.childCount()):
            ch_item = vol_item.child(j)
            if ch_item is None:
                continue

            total_chapters += 1
            if ch_item.childCount() == 0:
                if ch_item.data(0, TRANSLATION_KEY_ROLE) is not None:
                    total_translations += 1
                    if ch_item.checkState(0) == Qt.CheckState.Checked:
                        selected_translations += 1
            else:
                for k in range(ch_item.childCount()):
                    child = ch_item.child(k)
                    if child is None:
                        continue

                    total_translations += 1
                    if child.checkState(0) == Qt.CheckState.Checked:
                        selected_translations += 1

    return total_chapters, total_translations, selected_translations


def update_stats(tree: Any) -> None:
    """Обновляет статистику глав и испускает сигнал stats_changed."""
    tree._stats_update_timer.stop()
    total_chapters, total_translations, selected_translations = calculate_tree_stats(tree)
    tree.stats_changed.emit(total_chapters, total_translations, selected_translations)

    if viewport := tree.viewport():
        viewport.update()


def flush_stats_updates(tree: Any) -> None:
    """Принудительно завершает отложенное обновление статистики глав."""
    if tree._stats_update_timer.isActive():
        update_stats(tree)
