"""
Модули для создания книг в различных форматах.
"""

from typing import Dict, Type

from .base import BookCreator
from .epub import EpubCreator
from .fb2 import Fb2Creator
from .html import HtmlCreator
from .txt import TxtCreator

CREATORS: Dict[str, Type[BookCreator]] = {
    cls.format_name: cls
    for cls in (EpubCreator, Fb2Creator, HtmlCreator, TxtCreator)
}

__all__ = [
    "BookCreator",
    "CREATORS",
    "EpubCreator",
    "Fb2Creator",
    "HtmlCreator",
    "TxtCreator",
]
