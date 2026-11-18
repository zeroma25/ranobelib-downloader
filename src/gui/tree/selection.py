"""
Логика управления состоянием выбора (чекбоксов) томов и глав в дереве.
"""

from typing import Any, Dict, Optional, Tuple

from PyQt6.QtCore import QSignalBlocker, Qt
from PyQt6.QtWidgets import QTreeWidgetItem

from ...branches import extract_branch_id, get_default_branch_chapters
from ..delegate import BRANCH_ID_ROLE, TRANSLATION_KEY_ROLE
from .covers import is_cover_item


def sync_volume_check_state(vol_item: Optional[QTreeWidgetItem]) -> None:
    """Синхронизирует состояние чекбокса тома на основе состояний его глав."""
    if vol_item is None or is_cover_item(vol_item) or vol_item.childCount() == 0:
        return
    ch_states = [vol_item.child(j).checkState(0) for j in range(vol_item.childCount()) if vol_item.child(j)]
    if not ch_states:
        return
    if all(s == Qt.CheckState.Checked for s in ch_states):
        vol_item.setCheckState(0, Qt.CheckState.Checked)
    elif all(s == Qt.CheckState.Unchecked for s in ch_states):
        vol_item.setCheckState(0, Qt.CheckState.Unchecked)
    else:
        vol_item.setCheckState(0, Qt.CheckState.PartiallyChecked)


def cycle_volume_checkbox(tree: Any, vol_item: QTreeWidgetItem) -> bool:
    """
    Циклирует состояние чекбокса тома:
    Ничего -> Перевод по умолчанию в каждой главе -> Все переводы тома -> Ничего.
    """
    if vol_item is None or is_cover_item(vol_item) or vol_item.childCount() == 0:
        return False

    current_state = vol_item.checkState(0)
    with QSignalBlocker(tree):
        if current_state == Qt.CheckState.Unchecked:
            for j in range(vol_item.childCount()):
                ch_item = vol_item.child(j)
                if ch_item is None:
                    continue
                if ch_item.childCount() == 0:
                    t_key = ch_item.data(0, TRANSLATION_KEY_ROLE)
                    ch_item.setCheckState(0, Qt.CheckState.Checked)
                    if t_key:
                        tree.chapters_state[t_key] = Qt.CheckState.Checked
                else:
                    canonical_key = get_canonical_translation_key_for_chapter(tree, ch_item)
                    for k in range(ch_item.childCount()):
                        child = ch_item.child(k)
                        if child is None:
                            continue
                        t_key = child.data(0, TRANSLATION_KEY_ROLE)
                        st = Qt.CheckState.Checked if t_key == canonical_key else Qt.CheckState.Unchecked
                        child.setCheckState(0, st)
                        if t_key:
                            tree.chapters_state[t_key] = st
                    ch_item.setCheckState(0, Qt.CheckState.PartiallyChecked)
                tree._sync_marker_states_for_row(ch_item)
        elif current_state == Qt.CheckState.PartiallyChecked:
            for j in range(vol_item.childCount()):
                ch_item = vol_item.child(j)
                if ch_item is None:
                    continue
                if ch_item.childCount() == 0:
                    t_key = ch_item.data(0, TRANSLATION_KEY_ROLE)
                    ch_item.setCheckState(0, Qt.CheckState.Checked)
                    if t_key:
                        tree.chapters_state[t_key] = Qt.CheckState.Checked
                else:
                    for k in range(ch_item.childCount()):
                        child = ch_item.child(k)
                        if child is None:
                            continue
                        t_key = child.data(0, TRANSLATION_KEY_ROLE)
                        child.setCheckState(0, Qt.CheckState.Checked)
                        if t_key:
                            tree.chapters_state[t_key] = Qt.CheckState.Checked
                    ch_item.setCheckState(0, Qt.CheckState.Checked)
                tree._sync_marker_states_for_row(ch_item)
        else:
            for j in range(vol_item.childCount()):
                ch_item = vol_item.child(j)
                if ch_item is None:
                    continue
                if ch_item.childCount() == 0:
                    t_key = ch_item.data(0, TRANSLATION_KEY_ROLE)
                    ch_item.setCheckState(0, Qt.CheckState.Unchecked)
                    if t_key:
                        tree.chapters_state[t_key] = Qt.CheckState.Unchecked
                else:
                    for k in range(ch_item.childCount()):
                        child = ch_item.child(k)
                        if child is None:
                            continue
                        t_key = child.data(0, TRANSLATION_KEY_ROLE)
                        child.setCheckState(0, Qt.CheckState.Unchecked)
                        if t_key:
                            tree.chapters_state[t_key] = Qt.CheckState.Unchecked
                    ch_item.setCheckState(0, Qt.CheckState.Unchecked)
                tree._sync_marker_states_for_row(ch_item)

        sync_volume_check_state(vol_item)

    tree._stats_update_timer.start(75)
    if viewport := tree.viewport():
        viewport.update()
    return True


def cycle_chapter_checkbox(tree: Any, item: QTreeWidgetItem) -> bool:
    """Циклирует состояние чекбокса главы: Ничего -> Перевод по умолчанию -> Все -> Ничего."""
    if item is None or is_cover_item(item) or item.parent() is None:
        return False

    if item.childCount() == 0:
        t_key = item.data(0, TRANSLATION_KEY_ROLE)
        new_st = Qt.CheckState.Unchecked if item.checkState(0) == Qt.CheckState.Checked else Qt.CheckState.Checked
        with QSignalBlocker(tree):
            item.setCheckState(0, new_st)
            if t_key:
                tree.chapters_state[t_key] = new_st
            tree._sync_marker_states_for_row(item)
            if item.parent():
                tree._sync_marker_states_for_row(item.parent())
                sync_volume_check_state(item.parent())
        tree._stats_update_timer.start(75)
        if viewport := tree.viewport():
            viewport.update()
        return True

    current_state = item.checkState(0)
    children = [item.child(i) for i in range(item.childCount()) if item.child(i) is not None]
    if not children:
        return False

    with QSignalBlocker(tree):
        if current_state == Qt.CheckState.Unchecked:
            canonical_key = get_canonical_translation_key_for_chapter(tree, item)
            for child in children:
                t_key = child.data(0, TRANSLATION_KEY_ROLE)
                state = Qt.CheckState.Checked if t_key == canonical_key else Qt.CheckState.Unchecked
                child.setCheckState(0, state)
                if t_key:
                    tree.chapters_state[t_key] = state
            item.setCheckState(0, Qt.CheckState.PartiallyChecked)
        elif current_state == Qt.CheckState.PartiallyChecked:
            for child in children:
                t_key = child.data(0, TRANSLATION_KEY_ROLE)
                child.setCheckState(0, Qt.CheckState.Checked)
                if t_key:
                    tree.chapters_state[t_key] = Qt.CheckState.Checked
            item.setCheckState(0, Qt.CheckState.Checked)
        else:
            for child in children:
                t_key = child.data(0, TRANSLATION_KEY_ROLE)
                child.setCheckState(0, Qt.CheckState.Unchecked)
                if t_key:
                    tree.chapters_state[t_key] = Qt.CheckState.Unchecked
            item.setCheckState(0, Qt.CheckState.Unchecked)

        tree._sync_marker_states_for_row(item)
        if item.parent():
            sync_volume_check_state(item.parent())

    tree._stats_update_timer.start(75)
    if viewport := tree.viewport():
        viewport.update()
    return True


def get_canonical_translation_key_for_chapter(
    tree: Any, item: QTreeWidgetItem
) -> Optional[Tuple[str, str, str]]:
    """Находит канонический ключ перевода для узла главы."""
    children = [item.child(i) for i in range(item.childCount()) if item.child(i) is not None]
    if not children:
        return None

    available_bids: Dict[str, Tuple[str, str, str]] = {}
    chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
    for child in children:
        bid = str(child.data(0, BRANCH_ID_ROLE) or child.data(1, Qt.ItemDataRole.UserRole) or "")
        t_key = child.data(0, TRANSLATION_KEY_ROLE)
        if bid and t_key:
            available_bids[bid] = t_key

    if not available_bids:
        return children[0].data(0, TRANSLATION_KEY_ROLE)

    priority_order = tree._last_branch_priority_order or [s.branch_id for s in tree._ordered_branch_specs]

    for p_bid in priority_order:
        p_str = str(p_bid)
        if p_str in available_bids:
            return available_bids[p_str]

    if chapter_data:
        vol = str(chapter_data.get("volume", "0"))
        num = str(chapter_data.get("number", "0"))
        ch_key = (vol, num)
        allowed = {ch_key: set(available_bids.keys())}
        defaults = get_default_branch_chapters(
            [chapter_data],
            allowed_branch_ids=allowed,
            branch_priority_order=priority_order,
        )
        if defaults and isinstance(defaults[0], dict) and "branch" in defaults[0]:
            target_bid = extract_branch_id(defaults[0]["branch"])
            if target_bid in available_bids:
                return available_bids[target_bid]

    return children[0].data(0, TRANSLATION_KEY_ROLE)


def toggle_translation(tree: Any, trans_key: Tuple[str, str, str]) -> None:
    """Точечно инвертирует выбор конкретного перевода."""
    leaf = tree._leaf_by_translation_key.get(trans_key)
    if leaf is None:
        return

    old_state = leaf.checkState(0)
    new_state = Qt.CheckState.Unchecked if old_state == Qt.CheckState.Checked else Qt.CheckState.Checked

    with QSignalBlocker(tree):
        leaf.setCheckState(0, new_state)
        tree.chapters_state[trans_key] = new_state

        parent = leaf.parent()
        if parent is not None and parent.childCount() > 0:
            child_states = [parent.child(i).checkState(0) for i in range(parent.childCount()) if parent.child(i)]
            all_checked = all(s == Qt.CheckState.Checked for s in child_states)
            all_unchecked = all(s == Qt.CheckState.Unchecked for s in child_states)
            if all_checked:
                parent.setCheckState(0, Qt.CheckState.Checked)
            elif all_unchecked:
                parent.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                parent.setCheckState(0, Qt.CheckState.PartiallyChecked)
            if parent.parent():
                sync_volume_check_state(parent.parent())
        elif parent is not None and parent.parent() is None:
            sync_volume_check_state(parent)

    for row in tree._compact_rows_by_translation_key.get(trans_key, ()):
        tree._sync_marker_states_for_row(row)

    tree._stats_update_timer.start(75)
    if viewport := tree.viewport():
        viewport.update()
