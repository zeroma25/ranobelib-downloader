"""
Сервисный слой для загрузки глав новеллы и создания файлов книг.
"""

import copy
import logging
import os
import shutil
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Type, Union

from .api import OperationCancelledError, RanobeLibAPI
from .cache import ChapterCache
from .branches import canonical_volume_keys
from .creators import CREATORS, BookCreator
from .events import (
    CallbackEventSink,
    CompositeEventSink,
    EventSink,
    EventLevel,
    FormatFailedEvent,
    FormatProgressEvent,
    ImageWarningEvent,
    MessageEvent,
    NULL_EVENT_SINK,
    OverallProgressEvent,
    SafeEventSink,
    StageEvent,
    StatusEvent,
)
from .img import CoverSource, ImageHandler, ImageOptimizationSummary
from .novel_service import get_novel_display_name
from .parser import RanobeLibParser
from .processing import ContentProcessor, extract_referenced_image_filenames, rename_export_images
from .settings import DownloadOptions, settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DownloadRequest:
    """Запрос на загрузку новеллы и создание книг."""

    novel_info: Mapping[str, Any]
    chapters: Sequence[Mapping[str, Any]]
    branch_id: Optional[str]
    format_ids: Tuple[str, ...] = ()
    options: Optional[DownloadOptions] = None
    save_dir: Optional[str] = None
    cache_only: bool = False
    all_chapters: Optional[Sequence[Mapping[str, Any]]] = None
    cover_source: Optional[CoverSource] = None

    def __post_init__(self) -> None:
        if self.cache_only and self.format_ids:
            raise ValueError("В режиме cache_only кортеж format_ids должен быть пустым.")
        if not self.cache_only and not self.format_ids:
            raise ValueError("Если cache_only=False, должен быть указан хотя бы один формат.")

        unique_formats = tuple(dict.fromkeys(self.format_ids))
        if unique_formats != self.format_ids:
            object.__setattr__(self, "format_ids", unique_formats)

    @classmethod
    def for_formats(
        cls,
        *,
        novel_info: Mapping[str, Any],
        chapters: Sequence[Mapping[str, Any]],
        format_ids: Sequence[str],
        options: DownloadOptions,
        branch_id: Optional[str] = None,
        save_dir: Optional[str] = None,
        all_chapters: Optional[Sequence[Mapping[str, Any]]] = None,
        cover_source: Optional[CoverSource] = None,
    ) -> "DownloadRequest":
        """Создание запроса на генерацию файлов в указанных форматах."""
        if isinstance(format_ids, (str, bytes)):
            raise TypeError(
                f"Параметр format_ids должен быть последовательностью строк, а не отдельной строкой ({type(format_ids).__name__})"
            )
        if not isinstance(options, DownloadOptions):
            raise TypeError(
                f"Параметр options должен быть экземпляром DownloadOptions, получен {type(options).__name__}"
            )
        return cls(
            novel_info=novel_info,
            chapters=chapters,
            branch_id=str(branch_id) if branch_id is not None else None,
            format_ids=tuple(format_ids),
            options=options,
            save_dir=save_dir,
            cache_only=False,
            all_chapters=all_chapters,
            cover_source=cover_source,
        )

    @classmethod
    def for_cache(
        cls,
        *,
        novel_info: Mapping[str, Any],
        chapters: Sequence[Mapping[str, Any]],
        options: DownloadOptions,
        branch_id: Optional[str] = None,
        save_dir: Optional[str] = None,
        all_chapters: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> "DownloadRequest":
        """Создание запроса исключительно для сохранения глав в кэш."""
        if not isinstance(options, DownloadOptions):
            raise TypeError(
                f"Параметр options должен быть экземпляром DownloadOptions, получен {type(options).__name__}"
            )
        if not options.cache_chapters:
            raise ValueError("В режиме только кэша опция cache_chapters должна быть включена (cache_chapters=True).")
        return cls(
            novel_info=novel_info,
            chapters=chapters,
            branch_id=str(branch_id) if branch_id is not None else None,
            format_ids=(),
            options=options,
            save_dir=save_dir,
            cache_only=True,
            all_chapters=all_chapters,
        )

    @property
    def requires_image_compression(self) -> bool:
        """Проверяет, требуется ли этап оптимизации изображений для данного запроса."""
        novel_id = self.novel_info.get("id") if isinstance(self.novel_info, Mapping) else None
        return should_compress_images(
            options=self.options,
            format_ids=self.format_ids,
            novel_id=novel_id,
            cache_only=self.cache_only,
        )


def should_compress_images(
    options: Union[DownloadOptions, Mapping[str, Any], None],
    format_ids: Sequence[str] = (),
    novel_id: Any = None,
    cache_only: bool = False,
) -> bool:
    """Определение необходимости этапа оптимизации изображений на основе настроек и параметров запроса."""
    if cache_only or novel_id is None or (format_ids and all(fmt == "TXT" for fmt in format_ids)):
        return False

    if isinstance(options, DownloadOptions):
        opts = options
    elif isinstance(options, Mapping):
        opts = settings.snapshot(**dict(options))
    else:
        opts = settings.snapshot()

    if not opts.compress_images:
        return False

    return bool(opts.download_images or opts.download_cover)


@dataclass(frozen=True)
class DownloadResult:
    """Результат выполнения операции загрузки/создания."""

    created_files: Tuple[str, ...] = ()
    format_errors: Mapping[str, str] = field(default_factory=dict)
    cancelled: bool = False
    completed_formats: Tuple[str, ...] = ()


class DownloadService:
    """Сервис для оркестрации загрузки глав и генерации книг."""

    def __init__(
        self,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        cache: ChapterCache,
        creators_registry: Optional[Mapping[str, Type[BookCreator]]] = None,
        *,
        processor_factory: Optional[Callable[..., ContentProcessor]] = None,
    ) -> None:
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.cache = cache
        self.creators_registry = CREATORS if creators_registry is None else creators_registry
        self.processor_factory = processor_factory if processor_factory is not None else ContentProcessor.build

    @staticmethod
    @contextmanager
    def _stage(
        sink: EventSink, operation_id: str, key: str, context: Optional[Mapping[str, Any]] = None,
    ) -> Iterator[None]:
        started_at = time.monotonic()
        state, error = "completed", ""
        sink.emit(StageEvent(operation_id, key, "started", context=context or {}))
        try:
            yield
        except OperationCancelledError as exc:
            state, error = "cancelled", str(exc)
            raise
        except Exception as exc:
            state, error = "failed", str(exc)
            raise
        finally:
            sink.emit(
                StageEvent(
                    operation_id, key, state, elapsed=max(0.0, time.monotonic() - started_at),
                    context={**(context or {}), "error": error},
                )
            )

    @staticmethod
    def cleanup_temp_folder(novel_id: Any, cache_or_dir: Union[ChapterCache, str]) -> None:
        """Удаление временной папки сессии и очистка in-memory кэша."""
        if isinstance(cache_or_dir, ChapterCache):
            cache_or_dir.cleanup_temp_images(novel_id)
        elif isinstance(cache_or_dir, str):
            try:
                temp_dir = ChapterCache.resolve_image_dir(cache_or_dir, novel_id, is_cached=False)
                if os.path.exists(temp_dir):
                    shutil.rmtree(temp_dir, ignore_errors=True)
            except (ValueError, OSError):
                pass
        ContentProcessor.clear_novel_cache(novel_id)

    @staticmethod
    def _remove_operation_temp_dir(path: str) -> None:
        """Удаление уникальной временной папки операции; отсутствие каталога — не ошибка."""
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Не удалось удалить временную папку операции %s: %s", path, exc)

    @staticmethod
    def _report_image_optimization(
        sink: EventSink, operation_id: str, summary: ImageOptimizationSummary,
    ) -> None:
        if summary.total == 0:
            return
        saved_bytes = summary.bytes_before - summary.bytes_after
        percentage = abs(saved_bytes) * 100 / summary.bytes_before if summary.bytes_before else 0.0
        change = "Экономия" if saved_bytes >= 0 else "Увеличение"
        largest_size = max(summary.bytes_before, summary.bytes_after)
        unit, divisor = ("МБ", 1024 * 1024) if largest_size >= 1024 * 1024 else (
            ("КБ", 1024) if largest_size >= 1024 else ("Б", 1)
        )
        sizes = f"{summary.bytes_before / divisor:.2f} → {summary.bytes_after / divisor:.2f} {unit}".replace(".", ",")
        percentage_text = f"{percentage:.1f}".replace(".", ",")
        message = (
            f"Оптимизировано: {summary.optimized} · "
            f"без изменений: {summary.unchanged} · ошибок оптимизации: {summary.failed}.\n"
            f"Размер изображений: {sizes}. {change}: {percentage_text}%."
        )
        sink.emit(MessageEvent(
            operation_id=operation_id, code="images.optimization_summary", message=message,
            context={
                "optimized": summary.optimized, "unchanged": summary.unchanged, "failed": summary.failed,
                "bytes_before": summary.bytes_before, "bytes_after": summary.bytes_after,
            },
        ))

    def execute(
        self,
        request: DownloadRequest,
        on_status: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[str, int], None]] = None,
        on_chapter_progress: Optional[Callable[[int, int, Dict[str, Any], float, float], None]] = None,
        on_format_progress: Optional[Callable[[str, int, int], None]] = None,
        event_sink: Optional[EventSink] = None,
        on_image_progress: Optional[Callable[[int, int], None]] = None,
    ) -> DownloadResult:
        """Выполнение сценария загрузки глав и создания книг."""
        novel_info_copy: Dict[str, Any] = copy.deepcopy(dict(request.novel_info))
        novel_id = novel_info_copy.get("id")
        operation_uuid = uuid.uuid4().hex
        operation_id = f"op_{novel_id or '0'}_{operation_uuid[:8]}"
        operation_temp_dir = ChapterCache.resolve_image_dir(
            self.cache.cache_dir, operation_uuid, is_cached=False
        )

        sinks: List[EventSink] = []
        if event_sink is not None:
            sinks.append(event_sink)
        if any((on_status, on_progress, on_chapter_progress, on_format_progress, on_image_progress)):
            sinks.append(
                CallbackEventSink(
                    on_status=on_status,
                    on_progress=on_progress,
                    on_chapter_progress=on_chapter_progress,
                    on_format_progress=on_format_progress,
                    on_image_progress=on_image_progress,
                )
            )

        if not sinks:
            sink: EventSink = NULL_EVENT_SINK
        elif len(sinks) == 1:
            sink = SafeEventSink(sinks[0])
        else:
            sink = SafeEventSink(CompositeEventSink(sinks))

        created_files: List[str] = []
        completed_formats: List[str] = []
        format_errors: Dict[str, str] = {}

        try:
            with self._stage(sink, operation_id, "prepare"):
                if novel_id is not None:
                    ContentProcessor.clear_novel_cache(novel_id)

                opts = request.options if request.options is not None else settings.snapshot()
                if not opts.cache_chapters and len(request.format_ids) == 1 and request.format_ids[0] == "TXT":
                    opts = replace(opts, download_images=False, download_cover=False)

                processor = self.processor_factory(
                    api=self.api, parser=self.parser, image_handler=self.image_handler,
                    options=opts, cache=self.cache, event_sink=sink, operation_id=operation_id,
                )
                if not opts.cache_chapters:
                    processor.override_image_folder = operation_temp_dir
                if opts.cache_chapters and novel_id is not None:
                    novel_name = get_novel_display_name(novel_info_copy, fallback_id=novel_id)
                    self.cache.save_novel_info(str(novel_id), str(novel_name))
                _, image_folder = processor.file_manager.prepare_dirs(novel_id)
                source_folder = image_folder

                if not request.cache_only:
                    try:
                        source = request.cover_source
                        if source is None:
                            cover_fn = processor.chapter_loader.download_cover(novel_info_copy, image_folder)
                        elif not opts.download_cover:
                            cover_fn = None
                        elif source.local_path is not None:
                            cover_fn = self.image_handler.import_local_image(
                                filepath=source.local_path, folder=image_folder,
                                event_sink=sink, operation_id=operation_id,
                            )
                        else:
                            cover_fn = self.image_handler.download_image(
                                url=source.url, folder=image_folder, filename_prefix="cover",
                                deduplicate=True, event_sink=sink, operation_id=operation_id,
                            )
                        if cover_fn:
                            novel_info_copy["cover_filename"] = cover_fn
                    except OperationCancelledError:
                        raise
                    except Exception as exc:
                        logger.warning("Ошибка при загрузке обложки новеллы %s: %s", novel_id, exc, exc_info=True)
                        sink.emit(
                            ImageWarningEvent(
                                operation_id=operation_id, reason=f"Не удалось загрузить обложку: {exc}",
                            )
                        )

            if request.cache_only:
                sink.emit(StatusEvent(operation_id=operation_id, code="cache.preparing", message="🔄 Загрузка глав в кэш..."))
            else:
                sink.emit(StatusEvent(operation_id=operation_id, code="chapters.preparing", message="🔄 Подготовка глав..."))

            sink.emit(OverallProgressEvent(operation_id=operation_id, percentage=0))

            chapters_list = [dict(ch) for ch in request.chapters]
            prepared_chapters = processor.chapter_loader.prepare_chapters(
                novel_info_copy,
                chapters_list,
                request.branch_id,
                image_folder,
                event_sink=sink,
                fail_fast=not request.cache_only,
            )

            if self.api.cancellation_event.is_set() is True:
                raise OperationCancelledError("Операция отменена")

            if request.cache_only:
                sink.emit(StatusEvent(operation_id=operation_id, code="cache.completed", message="✅ Главы успешно сохранены в кэш"))
                sink.emit(OverallProgressEvent(operation_id=operation_id, percentage=100))
                return DownloadResult(
                    created_files=(),
                    format_errors={},
                    cancelled=False,
                    completed_formats=(),
                )

            all_chs = request.all_chapters if request.all_chapters is not None else request.chapters
            split_kwargs = {}
            if opts.split_by_volumes:
                volume_keys = canonical_volume_keys(all_chs)
                split_kwargs["volume_keys"] = volume_keys
                total_volumes = max(len(volume_keys), 1)
            else:
                total_volumes = processor.metadata_extractor.get_total_volume_count(
                    novel_info_copy,
                    list(all_chs),
                )
            if request.all_chapters is None:
                sink.emit(
                    MessageEvent(
                        operation_id=operation_id,
                        code="volumes.from_selection",
                        level=EventLevel.WARNING,
                        message="Количество томов посчитано по выбранным главам",
                    )
                )

            override_folder = None
            if should_compress_images(opts, request.format_ids, novel_id, request.cache_only):
                target_folder = operation_temp_dir
                cover_fn = novel_info_copy.get("cover_filename")
                needed_files = extract_referenced_image_filenames(prepared_chapters, cover_fn)
                if not needed_files:
                    sink.emit(StageEvent(operation_id, "images", "skipped"))
                    sink.emit(StatusEvent(operation_id=operation_id, code="images.skipped", message="Оптимизация изображений пропущена"))
                    sink.emit(OverallProgressEvent(operation_id=operation_id, percentage=50))
                else:
                    with self._stage(sink, operation_id, "images"):
                        sink.emit(StatusEvent(operation_id=operation_id, code="images.compressing", message="Оптимизация изображений..."))
                        sink.emit(OverallProgressEvent(operation_id=operation_id, percentage=50))
                        summary = self.image_handler.compress_folder(
                            source_folder, target_folder, filenames=list(needed_files),
                            event_sink=sink, operation_id=operation_id, options=opts,
                        )
                        if summary.total:
                            if summary.renamed:
                                renamed = dict(summary.renamed)
                                if cover_fn in renamed:
                                    novel_info_copy["cover_filename"] = renamed[cover_fn]
                                for chapter in prepared_chapters:
                                    if self.api.cancellation_event.is_set():
                                        raise OperationCancelledError("Операция отменена")
                                    chapter["html"] = rename_export_images(chapter["html"], renamed)
                            self._report_image_optimization(sink, operation_id, summary)
                            sink.emit(StatusEvent(operation_id=operation_id, code="images.compressed", message="Оптимизация изображений завершена"))
                            override_folder = target_folder
                        else:
                            sink.emit(MessageEvent(
                                operation_id=operation_id, code="images.unavailable", level=EventLevel.WARNING,
                                message="Нет доступных файлов для оптимизации изображений.",
                                context={"requested_files": len(needed_files)},
                            ))

            if override_folder:
                processor.override_image_folder = override_folder

            total_formats = len(request.format_ids)
            for idx, fmt_id in enumerate(request.format_ids):
                if self.api.cancellation_event.is_set() is True:
                    raise OperationCancelledError("Операция отменена")

                creator_cls = self.creators_registry.get(fmt_id)
                format_files: List[str] = []
                try:
                    with self._stage(
                        sink, operation_id, f"format:{fmt_id}", {"format": str(fmt_id), "paths": format_files},
                    ):
                        if not creator_cls:
                            raise ValueError(f"Неизвестный формат: {fmt_id}")
                        creator = creator_cls(processor)
                        gen = creator.create(
                            novel_info_copy, chapters_list, request.branch_id, save_dir=request.save_dir,
                            prepared_chapters=prepared_chapters, total_volumes=total_volumes,
                            **split_kwargs,
                        )
                        if isinstance(gen, (str, bytes)) or not hasattr(gen, "__iter__"):
                            raise TypeError(
                                f"creator.create() вернул {type(gen).__name__} вместо итератора путей"
                            )
                        for filename in gen:
                            created_files.append(filename)
                            format_files.append(filename)
                            sink.emit(
                                StatusEvent(
                                    operation_id=operation_id, code="file.created",
                                    context={"format": str(fmt_id), "filename": filename},
                                )
                            )
                            if self.api.cancellation_event.is_set() is True:
                                raise OperationCancelledError("Операция отменена")
                        if not format_files:
                            raise RuntimeError(f"Формат {fmt_id} не создал ни одного файла")

                        completed_formats.append(fmt_id)
                        created_format_name = getattr(creator, "format_name", None)
                        if not isinstance(created_format_name, str):
                            created_format_name = str(fmt_id)
                        sink.emit(
                            StatusEvent(
                                operation_id=operation_id, code="format.created",
                                message=f"✅ {created_format_name} успешно создан",
                                context={
                                    "filename": format_files[0], "format": created_format_name,
                                    "format_id": str(fmt_id), "paths": tuple(format_files),
                                },
                            )
                        )
                        sink.emit(
                            FormatProgressEvent(
                                operation_id=operation_id, format_name=str(fmt_id),
                                current=idx + 1, total=total_formats,
                            )
                        )
                except OperationCancelledError:
                    raise
                except Exception as exc:
                    format_errors[fmt_id] = str(exc)
                    fmt_name = getattr(creator_cls, "format_name", None)
                    if not isinstance(fmt_name, str):
                        fmt_name = str(fmt_id)
                    sink.emit(
                        FormatFailedEvent(
                            operation_id=operation_id,
                            format_name=fmt_name,
                            error=str(exc),
                            context={"paths": tuple(format_files), "format_id": str(fmt_id)},
                        )
                    )
                    sink.emit(
                        FormatProgressEvent(
                            operation_id=operation_id,
                            format_name=str(fmt_id),
                            current=idx + 1,
                            total=total_formats,
                        )
                    )

            if self.api.cancellation_event.is_set() is True:
                raise OperationCancelledError("Операция отменена")

            sink.emit(OverallProgressEvent(operation_id=operation_id, percentage=100))

            return DownloadResult(
                created_files=tuple(created_files),
                format_errors=format_errors,
                cancelled=False,
                completed_formats=tuple(completed_formats),
            )

        except OperationCancelledError:
            return DownloadResult(
                created_files=tuple(created_files),
                format_errors=format_errors,
                cancelled=True,
                completed_formats=tuple(completed_formats),
            )
        finally:
            self._remove_operation_temp_dir(operation_temp_dir)
            if novel_id is not None:
                ContentProcessor.clear_novel_cache(novel_id)

    def execute_cache_only(
        self,
        *,
        novel_info: Mapping[str, Any],
        chapters: Sequence[Mapping[str, Any]],
        options: Optional[Union[DownloadOptions, Mapping[str, Any]]] = None,
        branch_id: Optional[Union[str, int]] = None,
        save_dir: Optional[str] = None,
        all_chapters: Optional[Sequence[Mapping[str, Any]]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[str, int], None]] = None,
        on_chapter_progress: Optional[Callable[[int, int, Dict[str, Any], float, float], None]] = None,
        event_sink: Optional[EventSink] = None,
        on_image_progress: Optional[Callable[[int, int], None]] = None,
    ) -> DownloadResult:
        """Headless-выполнение сохранения глав новеллы в локальный кэш без создания файлов книг."""
        from .branches import normalize_chapter_selections

        if options is None:
            opts = settings.snapshot(cache_chapters=True)
        elif isinstance(options, DownloadOptions):
            opts = options if options.cache_chapters else replace(options, cache_chapters=True)
        elif isinstance(options, Mapping):
            opts_dict = dict(options)
            opts_dict["cache_chapters"] = True
            opts = settings.snapshot(**opts_dict)
        else:
            raise TypeError(
                f"Параметр options должен быть DownloadOptions или Mapping, получен {type(options).__name__}"
            )

        branch_id_str = str(branch_id) if branch_id is not None else None
        norm_chapters = normalize_chapter_selections(chapters, default_branch_id=branch_id_str)

        request = DownloadRequest.for_cache(
            novel_info=novel_info,
            chapters=norm_chapters,
            options=opts,
            branch_id=branch_id_str,
            save_dir=save_dir,
            all_chapters=all_chapters,
        )

        return self.execute(
            request=request,
            on_status=on_status,
            on_progress=on_progress,
            on_chapter_progress=on_chapter_progress,
            event_sink=event_sink,
            on_image_progress=on_image_progress,
        )
