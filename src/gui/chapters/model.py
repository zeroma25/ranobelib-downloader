"""
Модели данных и чистые функции предварительного расчета для отображения глав новеллы.
"""

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from ...branches import (
    branch_sort_key,
    compute_natural_branch_order,
    extract_branch_id,
    extract_team_names,
    get_default_branch_chapters,
    get_formatted_branches_with_teams,
    parse_chapter_number,
    parse_volume_number,
)
from ...novel_service import get_chapter_norm_key

logger = logging.getLogger(__name__)

BRANCH_PRIORITY_FALLBACK: int = 999_999


@dataclass
class PrecomputedTranslation:
    """Предвычисленная информация об одном переводе главы."""

    branch_id: str
    teams: List[str]
    team_group: Tuple[str, ...]
    priority: int


@dataclass
class PrecomputedChapter:
    """Предвычисленная информация о главе новеллы."""

    chapter_dict: Dict[str, Any]
    volume: str
    number: str
    translations: List[PrecomputedTranslation]
    search_text: str
    order_index: int = 0


@dataclass
class PreparedChapters:
    """Предварительно подготовленные данные для отображения глав в виджетах Qt."""

    chapters: List[Dict[str, Any]]
    branches: Dict[str, Dict[str, Any]]
    branch_order: List[str]
    team_groups: Dict[str, List[Tuple[str, ...]]]
    range_pairs: List[Tuple[str, str]]
    range_index: Dict[Tuple[str, str], int]
    indexed_volumes: Dict[str, List[PrecomputedChapter]]
    initial_states: Dict[Tuple[str, str, str], bool]
    cached_chapters: Optional[Set[Tuple[str, str, str]]] = None


def merge_duplicate_chapters(
    chapters_data: Optional[List[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """
    Объединяет дублирующиеся записи глав (по ключу тома и номера),
    собирая уникальные ветки перевода в одну запись главы.
    """
    merged_chapters: List[Dict[str, Any]] = []
    chapter_by_vol_num: Dict[Tuple[str, str], Dict[str, Any]] = {}

    for raw_ch in chapters_data or []:
        key = get_chapter_norm_key(raw_ch)
        vol_str, num_str = key
        if key not in chapter_by_vol_num:
            ch_copy = dict(raw_ch)
            ch_copy["branches"] = list(raw_ch.get("branches", []) or [])
            chapter_by_vol_num[key] = ch_copy
            merged_chapters.append(ch_copy)
        else:
            existing_entry = chapter_by_vol_num[key]
            if raw_ch.get("name") and raw_ch.get("name") != existing_entry.get("name"):
                logger.debug(
                    "Разные названия у дубликатов главы (том %s, номер %s): '%s' vs '%s'",
                    vol_str,
                    num_str,
                    existing_entry.get("name"),
                    raw_ch.get("name"),
                )
            existing_bids = {
                extract_branch_id(b)
                for b in existing_entry["branches"]
                if isinstance(b, (dict, Mapping))
            }
            for b in raw_ch.get("branches", []) or []:
                if isinstance(b, (dict, Mapping)):
                    bid = extract_branch_id(b)
                    if bid in existing_bids:
                        existing_b = next(
                            (x for x in existing_entry["branches"] if extract_branch_id(x) == bid),
                            None,
                        )
                        if existing_b != b:
                            logger.warning(
                                "Конфликт дубликатов для главы том %s, номер %s, ветка %s: "
                                "существующая ветка отличается от новой. Использована первая запись.",
                                vol_str,
                                num_str,
                                bid,
                            )
                    else:
                        existing_bids.add(bid)
                        existing_entry["branches"].append(b)

    return merged_chapters


def compute_range_ordered_pairs(
    chapters_data: Optional[List[Dict[str, Any]]],
) -> List[Tuple[str, str]]:
    """
    Формирует упорядоченный список уникальных пар (том, номер главы)
    по возрастанию номера тома и главы для фильтрации диапазона.
    """
    unique_pairs = {
        (str(ch.get("volume", "0")), str(ch.get("number", "0")))
        for ch in (chapters_data or [])
    }
    return sorted(
        unique_pairs,
        key=lambda p: (parse_volume_number(p[0]), parse_chapter_number(p[1])),
    )


def build_indexed_volumes(
    chapters_data: Optional[List[Dict[str, Any]]],
    branch_priority: Dict[str, int],
    range_pair_index: Optional[Dict[Tuple[str, str], int]] = None,
) -> Dict[str, List[PrecomputedChapter]]:
    """
    Строит словарь сгруппированных по томам предвычисленных глав новеллы
    с отсортированными по приоритету переводами и поисковым индексом.
    """
    if range_pair_index is None:
        pairs = compute_range_ordered_pairs(chapters_data)
        range_pair_index = {pair: idx for idx, pair in enumerate(pairs)}

    indexed_volumes: Dict[str, List[PrecomputedChapter]] = {}

    for chapter in chapters_data or []:
        vol_str = str(chapter.get("volume", "0"))
        num_str = str(chapter.get("number", "0"))
        ch_name = str(chapter.get("name", "") or "").strip()

        search_text = f"{num_str} глава {num_str} {ch_name}".casefold()
        order_idx = range_pair_index.get((vol_str, num_str), 0)

        precomputed_translations: List[PrecomputedTranslation] = []
        for branch in chapter.get("branches", []) or []:
            if not isinstance(branch, (dict, Mapping)):
                continue
            branch_id = extract_branch_id(branch)
            display_group = extract_team_names(branch)
            current_group_tuple = tuple(sorted(display_group))
            teams = list(display_group)

            priority = branch_priority.get(str(branch_id), BRANCH_PRIORITY_FALLBACK)

            precomputed_translations.append(
                PrecomputedTranslation(
                    branch_id=str(branch_id),
                    teams=teams,
                    team_group=current_group_tuple,
                    priority=priority,
                )
            )

        precomputed_translations.sort(
            key=lambda t: (t.priority, branch_sort_key(t.branch_id))
        )

        if vol_str not in indexed_volumes:
            indexed_volumes[vol_str] = []

        indexed_volumes[vol_str].append(
            PrecomputedChapter(
                chapter_dict=chapter,
                volume=vol_str,
                number=num_str,
                translations=precomputed_translations,
                search_text=search_text,
                order_index=order_idx,
            )
        )

    return indexed_volumes


def prepare_chapters(
    novel_info: Optional[Dict[str, Any]], chapters_data: Optional[List[Dict[str, Any]]]
) -> PreparedChapters:
    """Рассчитывает индексы, порядок веток и первоначальный выбор глав без обращения к Qt."""
    chapters = merge_duplicate_chapters(chapters_data)
    branches = get_formatted_branches_with_teams(novel_info or {}, chapters)
    branch_order = compute_natural_branch_order(chapters, branches)
    team_groups: Dict[str, List[Tuple[str, ...]]] = {bid: [] for bid in branches}
    seen_groups: Dict[str, Set[Tuple[str, ...]]] = {bid: set() for bid in branches}
    for chapter in chapters:
        for branch in chapter.get("branches", []) or []:
            if not isinstance(branch, (dict, Mapping)):
                continue
            bid = extract_branch_id(branch)
            group = extract_team_names(branch)
            key = tuple(sorted(group))
            if key not in seen_groups.setdefault(bid, set()):
                team_groups.setdefault(bid, []).append(group)
                seen_groups[bid].add(key)

    range_pairs = compute_range_ordered_pairs(chapters)
    range_index = {pair: idx for idx, pair in enumerate(range_pairs)}
    priority = {bid: idx for idx, bid in enumerate(branch_order)}
    indexed_volumes = build_indexed_volumes(chapters, priority, range_index)
    allowed = {
        (chapter.volume, chapter.number): {t.branch_id for t in chapter.translations}
        for volume in indexed_volumes.values()
        for chapter in volume
    }
    selected = {
        (
            str(item["chapter"].get("volume", "0")),
            str(item["chapter"].get("number", "0")),
            extract_branch_id(item["branch"]),
        )
        for item in get_default_branch_chapters(
            chapters, allowed_branch_ids=allowed, branch_priority_order=branch_order
        )
    }
    initial_states = {
        (vol, num, bid): (vol, num, bid) in selected
        for (vol, num), bids in allowed.items()
        for bid in bids
    }
    return PreparedChapters(
        chapters, branches, branch_order, team_groups, range_pairs, range_index,
        indexed_volumes, initial_states,
    )
