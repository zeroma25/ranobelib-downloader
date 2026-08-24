"""
Базовый класс для генераторов книг.
"""

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Dict, List, Optional, Tuple, TYPE_CHECKING

from ..api import OperationCancelledError
from ..branches import parse_volume_number
from ..events import EventSink, NULL_EVENT_SINK, ensure_operation_id

if TYPE_CHECKING:
    from ..settings import DownloadOptions


class BookCreator(ABC):
    """Базовый класс для генераторов книг."""

    format_name: ClassVar[str]
    """Короткое имя формата («EPUB», «FB2» и т. д.). Используется как ключ реестра."""

    extension: ClassVar[str]
    """Расширение файла без точки («epub», «fb2» и т. д.)."""

    description: ClassVar[str] = ""
    """Человекочитаемое описание формата для UI (подсказки, чекбоксы)."""

    def __init__(self, processor: Any) -> None:
        if not getattr(self, "format_name", None) or not getattr(self, "extension", None):
            raise TypeError(
                f"{type(self).__name__} должен определить атрибуты класса "
                f"'format_name' и 'extension'."
            )
        self.processor = processor
        self.parser = processor.parser
        self.event_sink: EventSink = getattr(processor, "event_sink", NULL_EVENT_SINK)
        self.operation_id: str = ensure_operation_id(getattr(processor, "operation_id", None))


    @abstractmethod
    def create(
        self,
        novel_info: Dict[str, Any],
        chapters_data: List[Dict[str, Any]],
        selected_branch_id: Optional[str] = None,
        save_dir: Optional[str] = None,
        *,
        prepared_chapters: Optional[List[Dict[str, Any]]] = None,
        total_volumes: Optional[int] = None,
    ) -> str:
        """Создать файл книги и вернуть путь к нему."""

    @property
    def options(self) -> "DownloadOptions":
        """Неизменяемый снимок настроек текущей операции загрузки."""
        return self.processor.options

    def _check_cancelled(self) -> None:
        """Прервать создание формата, если операция была отменена."""
        api = getattr(self.processor, "api", None)
        cancellation_event = getattr(api, "cancellation_event", None)
        if cancellation_event is not None and cancellation_event.is_set() is True:
            raise OperationCancelledError("Операция отменена")

    def _group_by_volume(
        self, chapters: List[Dict[str, Any]]
    ) -> List[Tuple[str, List[Dict[str, Any]]]]:
        """Сгруппировать главы по томам и вернуть отсортированный список пар (vol_num, chapters)."""
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for ch in chapters:
            grouped.setdefault(str(ch["volume"]), []).append(ch)
        return sorted(grouped.items(), key=lambda kv: parse_volume_number(kv[0]))

    def _decode_chapter_name(self, prep: Dict[str, Any]) -> str:
        """Декодировать имя главы из HTML-entities и обрезать пробелы."""
        return self.parser.decode_html_entities((prep.get("name") or "").strip())

    def _resolve_total_volumes(
        self, novel_info: Dict[str, Any], total_volumes: Optional[int]
    ) -> int:
        """Вернуть переданное сервисом значение или вычислить его для прямого вызова."""
        if total_volumes is not None:
            return total_volumes
        return self.processor.metadata_extractor.get_total_volume_count(novel_info)

    def _chapter_title(self, prep: Dict[str, Any], volume: str, total_volumes: int) -> str:
        """Сформировать заголовок главы (возвращает raw-строку без HTML-экранирования)."""
        name = self._decode_chapter_name(prep)
        return self.processor.chapter_formatter.format_chapter_title(
            name, prep["number"], volume, total_volumes
        )
