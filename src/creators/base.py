"""
Базовый класс для генераторов книг.
"""

from abc import ABC, abstractmethod
from collections import Counter
from typing import Any, ClassVar, Dict, Iterator, List, Optional, Tuple, TYPE_CHECKING
from urllib.parse import quote

from ..api import OperationCancelledError
from ..branches import count_canonical_volumes, normalize_volume_key, parse_volume_number
from ..events import EventSink, NULL_EVENT_SINK, StatusEvent, ensure_operation_id
from ..novel_service import format_novel_title

if TYPE_CHECKING:
    from ..settings import DownloadOptions


ChapterGroup = List[Tuple[int, Dict[str, Any]]]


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

    @staticmethod
    def _volume_label(key: Optional[str], multi: bool) -> Optional[str]:
        """Формирует текстовую метку тома для имени файла."""
        if not multi or key is None:
            return None
        if key == "0":
            return "Без тома"
        return f"Том {key}"

    @staticmethod
    def _document_id(novel_info: Dict[str, Any], volume_key: Optional[str]) -> str:
        """Формирует уникальный технический идентификатор документа/тома."""
        novel_id = novel_info.get("id")
        if volume_key is None:
            return f"ranobelib-{novel_id}"
        return f"ranobelib-{novel_id}-volume-{quote(str(volume_key), safe='')}"

    def create(
        self,
        novel_info: Dict[str, Any],
        chapters_data: List[Dict[str, Any]],
        selected_branch_id: Optional[str] = None,
        save_dir: Optional[str] = None,
        *,
        prepared_chapters: Optional[List[Dict[str, Any]]] = None,
        total_volumes: Optional[int] = None,
    ) -> Iterator[str]:
        """Шаблонный метод создания книг в указанном формате."""
        self._check_cancelled()

        target_save_dir = save_dir
        if self.options.save_in_novel_folder:
            novel_title = format_novel_title(novel_info)
            target_save_dir = self.processor.file_manager.prepare_novel_directory(
                novel_title, save_dir=save_dir
            )

        _, image_folder = self.processor.file_manager.prepare_dirs(novel_info.get("id"))

        if prepared_chapters is None:
            prepared_chapters = self.processor.chapter_loader.prepare_chapters(
                novel_info,
                chapters_data,
                selected_branch_id,
                image_folder,
                event_sink=self.event_sink,
            )

        self._check_cancelled()

        if not self.options.split_by_volumes:
            resolved_total_volumes = self._resolve_total_volumes(novel_info, total_volumes)
            self.event_sink.emit(
                StatusEvent(
                    operation_id=self.operation_id,
                    code="format.creating",
                    message=f"📦 Создание {self.format_name}...",
                    context={"format": self.format_name},
                )
            )
            single_path = self._create_single(
                novel_info,
                save_dir=target_save_dir,
                prepared_chapters=prepared_chapters or [],
                total_volumes=resolved_total_volumes,
                image_folder=image_folder,
                volume_key=None,
                volume_label=None,
            )
            yield single_path
            return

        if not prepared_chapters:
            raise ValueError("Нет подготовленных глав для разделения по томам")

        if total_volumes is not None:
            resolved_total_volumes = total_volumes
        else:
            resolved_total_volumes = count_canonical_volumes(chapters_data)

        groups_map: Dict[str, List[Dict[str, Any]]] = {}
        for prep in prepared_chapters:
            groups_map.setdefault(self._chapter_volume(prep), []).append(prep)

        sorted_groups = sorted(
            groups_map.items(), key=lambda kv: parse_volume_number(kv[0])
        )

        resolved_total_volumes = max(resolved_total_volumes, len(sorted_groups))
        multi = len(sorted_groups) > 1 or resolved_total_volumes > 1

        self.event_sink.emit(
            StatusEvent(
                operation_id=self.operation_id,
                code="format.creating",
                message=f"📦 Создание {self.format_name}...",
                context={"format": self.format_name},
            )
        )

        for vol_key, group_chapters in sorted_groups:
            self._check_cancelled()
            label = self._volume_label(vol_key, multi)
            single_path = self._create_single(
                novel_info,
                save_dir=target_save_dir,
                prepared_chapters=group_chapters,
                total_volumes=resolved_total_volumes,
                image_folder=image_folder,
                volume_key=vol_key,
                volume_label=label,
            )
            yield single_path

    @abstractmethod
    def _create_single(
        self,
        novel_info: Dict[str, Any],
        save_dir: Optional[str] = None,
        *,
        prepared_chapters: List[Dict[str, Any]],
        total_volumes: int,
        image_folder: str,
        volume_key: Optional[str],
        volume_label: Optional[str],
    ) -> str:
        """Создать один файл книги и вернуть путь к нему."""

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

    @staticmethod
    def _chapter_volume(prep: Dict[str, Any]) -> str:
        """Канонический том для группировки и отображения в книге."""
        canonical = prep.get("canonical_volume")
        return str(canonical) if canonical is not None else normalize_volume_key(prep.get("volume"))

    def _group_chapter_translations(
        self, chapters: List[Dict[str, Any]]
    ) -> List[Tuple[str, List[ChapterGroup]]]:
        """Группирует тома и разные ветки главы, сохраняя исходные индексы вариантов."""
        volumes: Dict[str, ChapterGroup] = {}
        for index, prep in enumerate(chapters, start=1):
            self._check_cancelled()
            volumes.setdefault(self._chapter_volume(prep), []).append((index, prep))

        result: List[Tuple[str, List[ChapterGroup]]] = []
        for volume, indexed_chapters in sorted(volumes.items(), key=lambda kv: parse_volume_number(kv[0])):
            candidates: Dict[str, Dict[str, Tuple[int, Dict[str, Any]]]] = {}
            for index, prep in indexed_chapters:
                branch_id = prep.get("branch_id")
                if branch_id is not None:
                    candidates.setdefault(str(prep["number"]), {}).setdefault(str(branch_id), (index, prep))

            groups_by_index: Dict[int, ChapterGroup] = {}
            for branches in candidates.values():
                group = list(branches.values())
                if len(group) > 1:
                    for index, _ in group:
                        groups_by_index[index] = group

            chapter_groups: List[ChapterGroup] = []
            for index, prep in indexed_chapters:
                group = groups_by_index.get(index)
                if group is None:
                    chapter_groups.append([(index, prep)])
                elif index == group[0][0]:
                    chapter_groups.append(group)
            result.append((volume, chapter_groups))
        return result

    def _chapter_group_title(self, group: ChapterGroup, volume: str, total_volumes: int) -> str:
        """Заголовок главы с числом выбранных веток; одиночный перевод без счетчика."""
        count = len(group)
        title = self._chapter_title(group[0][1], volume, total_volumes, include_name=count == 1)
        if count == 1:
            return title
        if 11 <= count % 100 <= 14:
            word = "переводов"
        elif count % 10 == 1:
            word = "перевод"
        elif count % 10 in (2, 3, 4):
            word = "перевода"
        else:
            word = "переводов"
        return f"{title} ({count} {word})"

    def _translation_labels(self, group: ChapterGroup) -> List[str]:
        """Подписи переводов; одинаковые и неизвестные команды различаются по ветке."""
        teams = [
            ", ".join(self.parser.decode_html_entities(name) for name in prep.get("team_names", ()))
            for _, prep in group
        ]
        counts = Counter(team.casefold() for team in teams)
        return [
            (team or "Неизвестный")
            + (f", ветка {prep['branch_id']}" if not team or counts[team.casefold()] > 1 else "")
            for (_, prep), team in zip(group, teams)
        ]

    def _translation_titles(self, group: ChapterGroup, volume: str, total_volumes: int) -> List[str]:
        """Один заголовок варианта: его название и команда, без отдельных подзаголовков."""
        titles = []
        for (_, prep), label in zip(group, self._translation_labels(group)):
            name = self._decode_chapter_name(prep).strip()
            if not name:
                name = self._chapter_title(prep, volume, total_volumes, include_name=False)
            titles.append(f"{name} ({label})")
        return titles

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

    def _chapter_title(
        self, prep: Dict[str, Any], volume: str, total_volumes: int, *, include_name: bool = True
    ) -> str:
        """Сформировать заголовок главы (возвращает raw-строку без HTML-экранирования)."""
        name = self._decode_chapter_name(prep) if include_name else ""
        return self.processor.chapter_formatter.format_chapter_title(
            name, prep["number"], volume, total_volumes
        )
