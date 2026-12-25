"""
Модуль для работы с ветками переводов и командами переводчиков
"""
import re
from collections import defaultdict
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple


DEFAULT_TEAM_NAME: str = "Неизвестный"


def normalize_team_name(name: Any, default: Optional[str] = None) -> Optional[str]:
    """Нормализует имя команды переводчиков: преобразует в строку, обрезает пробелы."""
    if name is not None:
        text = str(name).strip()
        if text:
            return text
    return default


def extract_team_names(
    branch: Any,
    default: Optional[str] = DEFAULT_TEAM_NAME,
) -> Tuple[str, ...]:
    """Извлекает нормализованный кортеж названий команд переводчиков из объекта ветки."""
    raw_names: List[str] = []

    if isinstance(branch, (dict, Mapping)):
        teams = branch.get("teams")
        if isinstance(teams, (list, tuple)):
            for team in teams:
                if isinstance(team, (dict, Mapping)):
                    clean_name = normalize_team_name(team.get("name"))
                    if clean_name:
                        raw_names.append(clean_name)

        if not raw_names:
            team_info = branch.get("team")
            if isinstance(team_info, (dict, Mapping)):
                clean_name = normalize_team_name(team_info.get("name"))
                if clean_name:
                    raw_names.append(clean_name)

    unique_names = tuple(dict.fromkeys(raw_names))
    if unique_names:
        return unique_names

    return (default,) if default is not None else ()


def format_team_names(
    branch: Any,
    default: Optional[str] = DEFAULT_TEAM_NAME,
    separator: str = ", ",
) -> str:
    """Формирует строку названий команд переводчиков через разделитель."""
    names = extract_team_names(branch, default=default)
    return separator.join(names)


def extract_branch_id(branch: Any) -> str:
    """Извлекает ID ветки из объекта ветки."""
    if isinstance(branch, dict):
        branch_id_val = branch.get("branch_id")
        return str(branch_id_val if branch_id_val is not None else "0")
    if branch is not None:
        return str(branch)
    return "0"


def find_branch(
    chapter: Optional[Mapping[str, Any]], branch_id: Optional[Any]
) -> Optional[Mapping[str, Any]]:
    """Поиск объекта ветки по ID внутри списка branches главы."""
    if not isinstance(chapter, (dict, Mapping)):
        return None
    if branch_id is None or branch_id == "default":
        target_id = "0"
    else:
        target_id = extract_branch_id(branch_id)

    for branch in chapter.get("branches", []) or []:
        if isinstance(branch, (dict, Mapping)) and extract_branch_id(branch) == target_id:
            return branch
        elif not isinstance(branch, (dict, Mapping)) and str(branch) == target_id:
            return {"branch_id": target_id}
    return None


def normalize_chapter_selections(
    selections: Sequence[Mapping[str, Any]],
    default_branch_id: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Приведение элементов выборки к каноническому виду [{'chapter': ..., 'branch': ...}]."""
    normalized: List[Dict[str, Any]] = []
    for item in selections:
        if not isinstance(item, (dict, Mapping)):
            continue

        if "chapter" in item and "branch" in item:
            ch = item["chapter"]
            if not isinstance(ch, (dict, Mapping)):
                continue
            br = item["branch"]
            if br is not None and not isinstance(br, (dict, Mapping)):
                br = {"branch_id": extract_branch_id(br)}
            normalized.append({"chapter": ch, "branch": br})
            continue

        chapter_info = item.get("chapter", item)
        if not isinstance(chapter_info, (dict, Mapping)):
            continue

        branch_ids = item.get("branch_ids")
        if isinstance(branch_ids, str):
            branch_id = branch_ids
        elif isinstance(branch_ids, (list, tuple, Sequence)) and len(branch_ids) > 0:
            branch_id = branch_ids[0]
        else:
            branch_id = default_branch_id

        branch_info = find_branch(chapter_info, branch_id)
        if branch_info is None:
            if branch_id is not None and branch_id != "default":
                branch_id_str = extract_branch_id(branch_id)
                branch_info = {"branch_id": branch_id_str} if branch_id_str != "0" else None
            else:
                branch_info = None

        normalized.append({"chapter": chapter_info, "branch": branch_info})
    return normalized


def branch_sort_key(branch_id: str) -> Tuple[int, int, str]:
    """Ключ сортировки для ID веток. Числовые — по возрастанию, нечисловые — после них, лексикографически."""
    text = str(branch_id)
    try:
        number = int(text)
        return (0, number, text)
    except (TypeError, ValueError):
        return (1, 0, text)


def get_formatted_branches_with_teams(
    novel_info: Dict[str, Any], chapters_data: List[Dict[str, Any]]
) -> Dict[str, Dict[str, Any]]:
    """Формирование агрегированных данных по веткам переводов, командам и числу глав."""
    base_branches = _get_base_branches_from_novel_info(novel_info)
    chapter_counts = _get_chapter_counts_by_branch(chapters_data)
    teams_by_branch = _get_teams_by_branch(chapters_data)

    formatted_branches = {}
    all_branch_ids = set(base_branches.keys()) | set(chapter_counts.keys())

    for branch_id in sorted(all_branch_ids, key=branch_sort_key):
        if chapter_counts.get(branch_id, 0) == 0:
            continue

        branch_info = base_branches.get(branch_id, {"id": branch_id, "teams": [], "active_teams": []})
        all_team_names = teams_by_branch.get(branch_id, set())

        formatted_branches[branch_id] = {
            "id": branch_id,
            "name": _format_branch_name(branch_id, branch_info),
            "chapter_count": chapter_counts.get(branch_id, 0),
            "team_names": sorted(list(all_team_names)),
        }

    return formatted_branches


def format_chapter_count(count: int, *, accusative: bool = False) -> str:
    """Форматирует число глав в именительном или винительном падеже."""
    rem100 = count % 100
    rem10 = count % 10
    if 11 <= rem100 <= 19:
        word = "глав"
    elif rem10 == 1:
        word = "главу" if accusative else "глава"
    elif 2 <= rem10 <= 4:
        word = "главы"
    else:
        word = "глав"
    return f"{count} {word}"


def get_branch_info_for_display(branch_info: Dict[str, Any]) -> str:
    """Формирование строки для отображения информации о ветке перевода."""
    branch_name = branch_info["name"]
    chapter_count = branch_info["chapter_count"]
    team_names = branch_info["team_names"]

    result = branch_name

    if team_names:
        name_parts = {part.strip() for part in branch_name.split(",")}
        if set(team_names) - name_parts:
            result += f" [{', '.join(team_names)}]"

    result += f" ({format_chapter_count(chapter_count)})"
    return result


def get_unique_chapters_count(chapters_data: List[Dict[str, Any]]) -> int:
    """Подсчет количества уникальных глав (по номеру и тому)."""
    return len({(c.get("volume", "0"), c.get("number", "0")) for c in chapters_data})


def get_default_branch_chapters(
    chapters_data: Sequence[Mapping[str, Any]],
    allowed_branch_ids: Optional[Mapping[Tuple[str, str], Set[str]]] = None,
    branch_priority_order: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Выбирает набор глав по умолчанию, по одному переводу на главу с учетом опционального порядка приоритета веток."""
    sorted_chapters_list = sorted(
        chapters_data,
        key=lambda x: (
            parse_volume_number(x.get("volume", "0")),
            parse_chapter_number(x.get("number", "0")),
            x.get("index", 0),
        ),
    )

    chapter_branch_map = defaultdict(dict)
    unique_chapter_keys = []
    seen_keys = set()

    for chapter in sorted_chapters_list:
        key = (str(chapter.get("volume", "0")), str(chapter.get("number", "0")))
        if key not in seen_keys:
            unique_chapter_keys.append(key)
            seen_keys.add(key)

        for branch in chapter.get("branches", []) or []:
            branch_id_str = extract_branch_id(branch)

            if allowed_branch_ids is not None:
                allowed_for_chapter = allowed_branch_ids.get(key)
                if allowed_for_chapter is None or branch_id_str not in allowed_for_chapter:
                    continue

            if branch_id_str not in chapter_branch_map[key]:
                chapter_branch_map[key][branch_id_str] = {
                    "chapter": chapter,
                    "branch": branch,
                }

    selected_chapter_keys = set()
    final_list = []

    if branch_priority_order:
        ranked = list(dict.fromkeys(str(b) for b in branch_priority_order))
        known = set(ranked)
        all_bids = {bid for m in chapter_branch_map.values() for bid in m}
        ordered_bids = ranked + sorted(all_bids - known, key=branch_sort_key)

        for bid in ordered_bids:
            if len(selected_chapter_keys) == len(unique_chapter_keys):
                break
            for key in unique_chapter_keys:
                if key in selected_chapter_keys:
                    continue
                entry = chapter_branch_map.get(key, {}).get(bid)
                if entry is not None:
                    final_list.append(entry)
                    selected_chapter_keys.add(key)
    else:
        while len(selected_chapter_keys) < len(unique_chapter_keys):
            first_unselected_key = None
            prioritized_branch_id = None

            for key in unique_chapter_keys:
                if key not in selected_chapter_keys:
                    available_branches = chapter_branch_map.get(key, {})
                    if available_branches:
                        first_unselected_key = key
                        prioritized_branch_id = next(iter(available_branches))
                        break

            if not first_unselected_key or not prioritized_branch_id:
                break

            for key in unique_chapter_keys:
                if key not in selected_chapter_keys:
                    available_branches = chapter_branch_map.get(key, {})
                    if prioritized_branch_id in available_branches:
                        final_list.append(available_branches[prioritized_branch_id])
                        selected_chapter_keys.add(key)

    final_list.sort(
        key=lambda x: (
            parse_volume_number(x["chapter"].get("volume", "0")),
            parse_chapter_number(x["chapter"].get("number", "0")),
            x["chapter"].get("index", 0),
        )
    )

    return final_list


def compute_natural_branch_order(
    chapters_data: Optional[Sequence[Mapping[str, Any]]],
    branches: Mapping[str, Mapping[str, Any]],
) -> List[str]:
    """Вычисляет естественный порядок веток: сначала те, которые покрывают новеллу с начала, затем остальные."""
    if not branches:
        return []
    if not chapters_data:
        return sorted(branches.keys(), key=branch_sort_key)

    default_chapters = get_default_branch_chapters(chapters_data)
    ordered_used = []
    seen = set()

    for item in default_chapters:
        if isinstance(item, dict) and "branch" in item and item["branch"] is not None:
            bid = extract_branch_id(item["branch"])
            if bid in branches and bid not in seen:
                ordered_used.append(bid)
                seen.add(bid)

    remaining = [bid for bid in branches.keys() if bid not in seen]
    remaining.sort(
        key=lambda bid: (-int(branches[bid].get("chapter_count") or 0), branch_sort_key(bid))
    )

    return ordered_used + remaining


def _get_base_branches_from_novel_info(novel_info: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Извлечение базовой информации о ветках и командах из данных о новелле."""
    branches = {}
    for team in novel_info.get("teams", []) or []:
        if not isinstance(team, (dict, Mapping)):
            continue
        details = team.get("details", {}) or {}
        branch_id_raw = details.get("branch_id")
        branch_id = str(branch_id_raw if branch_id_raw is not None else "0")

        if branch_id not in branches:
            branches[branch_id] = {"id": branch_id, "teams": [], "active_teams": []}

        clean_name = normalize_team_name(team.get("name"), default=DEFAULT_TEAM_NAME)
        team_info = {
            "id": team.get("id", 0),
            "name": clean_name,
            "is_active": bool(details.get("is_active", False)),
        }
        branches[branch_id]["teams"].append(team_info)
        if team_info["is_active"]:
            branches[branch_id]["active_teams"].append(team_info)

    if "0" not in branches:
        branches["0"] = {"id": "0", "teams": [], "active_teams": []}
    return branches


def _get_chapter_counts_by_branch(chapters_data: List[Dict[str, Any]]) -> Dict[str, int]:
    """Подсчет количества глав для каждой ветки."""
    counts = defaultdict(int)
    for chapter in chapters_data:
        for branch in chapter.get("branches", []) or []:
            branch_id = extract_branch_id(branch)
            counts[branch_id] += 1
    return counts


def _get_teams_by_branch(chapters_data: List[Dict[str, Any]]) -> Dict[str, Set[str]]:
    """Извлечение команд переводчиков из данных о главах и сопоставление их с ветками."""
    teams = defaultdict(set)
    for chapter in chapters_data:
        for branch in chapter.get("branches", []) or []:
            if not isinstance(branch, (dict, Mapping)):
                continue

            branch_id = extract_branch_id(branch)
            teams[branch_id].update(extract_team_names(branch, default=DEFAULT_TEAM_NAME))
    return teams


def _format_branch_name(branch_id: str, branch_info: Dict[str, Any]) -> str:
    """Формирование основного отображаемого имени для ветки."""
    active_teams = branch_info.get("active_teams") or []
    if active_teams:
        active_names = [
            normalized
            for team in active_teams
            if isinstance(team, (dict, Mapping))
            and (normalized := normalize_team_name(team.get("name"))) is not None
        ]
        if active_names:
            return ", ".join(dict.fromkeys(active_names))

    teams = branch_info.get("teams") or []
    if teams:
        valid_teams = [
            (branch_sort_key(team.get("id") if team.get("id") is not None else 0), normalized)
            for team in teams
            if isinstance(team, (dict, Mapping))
            and (normalized := normalize_team_name(team.get("name"))) is not None
        ]
        if valid_teams:
            min_id_team = min(valid_teams, key=lambda t: t[0])
            return min_id_team[1]

    return DEFAULT_TEAM_NAME


def parse_chapter_number(number_str: str) -> tuple:
    """Преобразование строки номера главы в кортеж для натуральной сортировки."""
    parts = re.split(r"[.\-_]", str(number_str))
    result = []
    for part in parts:
        try:
            result.append((0, int(part)))
        except ValueError:
            result.append((1, part))
    return tuple(result)


def parse_volume_number(volume_str: Any) -> tuple:
    """Ключ натуральной сортировки тома: числа раньше нечисловых значений."""
    try:
        return (0, int(str(volume_str)))
    except (TypeError, ValueError):
        return (1, str(volume_str))


def normalize_volume_key(value: Any) -> str:
    """Канонический номер тома: преобразование в строку, strip пробелов, замена пустой строки или 'None' на '0'."""
    if value is None:
        return "0"
    val_str = str(value).strip()
    if val_str == "" or val_str.lower() == "none":
        return "0"
    return val_str


def canonical_volume_keys(chapters: Sequence[Mapping[str, Any]]) -> set[str]:
    """Канонические номера томов среди глав."""
    keys = set()
    for item in chapters:
        if not isinstance(item, (dict, Mapping)):
            continue
        ch = item.get("chapter", item) if isinstance(item.get("chapter"), (dict, Mapping)) else item
        raw_vol = ch.get("volume", "0") if isinstance(ch, (dict, Mapping)) else "0"
        if raw_vol is None:
            raw_vol = "0"
        keys.add(normalize_volume_key(raw_vol))
    return keys


def count_canonical_volumes(chapters: Sequence[Mapping[str, Any]]) -> int:
    return max(len(canonical_volume_keys(chapters)), 1)
