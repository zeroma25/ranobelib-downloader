"""
Сервисный слой для работы с метаданными новелл и вспомогательные функции.
"""

import html as html_lib
import re
from typing import Any, Mapping, Optional


def clean_novel_title(raw_title: Optional[str]) -> str:
    """Очистка названия новеллы: декодирование HTML-сущностей и удаление суффикса (Новелла)/(Novel)."""
    if not raw_title:
        return ""
    text = str(raw_title)
    for _ in range(5):
        unescaped = html_lib.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    return re.sub(r"\s*\((?:Новелла|Novel)\)\s*$", "", text, flags=re.IGNORECASE).strip()


def format_novel_title(
    novel_info: Mapping[str, Any],
    *,
    combine_rus_eng: bool = False,
) -> str:
    """Форматирование названия новеллы для отображения."""
    if not isinstance(novel_info, (dict, Mapping)):
        return "Без названия"

    rus = clean_novel_title(novel_info.get("rus_name"))
    eng = clean_novel_title(novel_info.get("eng_name"))

    if combine_rus_eng and rus and eng and rus.lower() != eng.lower():
        return f"{rus} / {eng}"

    return rus or eng or clean_novel_title(novel_info.get("name")) or "Без названия"

