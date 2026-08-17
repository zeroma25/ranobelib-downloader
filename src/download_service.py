"""
Сервисный слой для загрузки глав новеллы и создания файлов книг.
"""

import copy
import os
import shutil
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Type

from .api import OperationCancelledError, RanobeLibAPI
from .cache import ChapterCache
from .creators import CREATORS, BookCreator
from .img import ImageHandler
from .parser import RanobeLibParser
from .processing import ContentProcessor
from .settings import DownloadOptions, settings


def _safe_call(func: Optional[Callable[..., Any]], *args: Any) -> None:
    """Безопасный вызов коллбэка с подавлением исключений интерфейса."""
    if func is not None:
        try:
            func(*args)
        except Exception:
            pass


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



@dataclass(frozen=True)
class DownloadResult:
    """Результат выполнения операции загрузки/создания."""

    created_files: Tuple[str, ...] = ()
    format_errors: Mapping[str, str] = field(default_factory=dict)
    cancelled: bool = False


class DownloadService:
    """Сервис для оркестрации загрузки глав и генерации книг."""

    def __init__(
        self,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        cache: ChapterCache,
        creators_registry: Optional[Mapping[str, Type[BookCreator]]] = None,
    ) -> None:
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.cache = cache
        self.creators_registry = CREATORS if creators_registry is None else creators_registry

    @staticmethod
    def cleanup_temp_folder(novel_id: Any, cache_dir: str) -> None:
        """Удаление временной папки сессии и очистка in-memory кэша."""
        temp_dir = os.path.join(cache_dir, f"temp_images_{novel_id}")
        if os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
            except OSError:
                pass
        ContentProcessor.clear_novel_cache(novel_id)

    def execute(
        self,
        request: DownloadRequest,
        on_status: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[str, int], None]] = None,
        on_chapter_progress: Optional[Callable[[int, int, Dict[str, Any], float, float], None]] = None,
        on_format_progress: Optional[Callable[[str, int, int], None]] = None,
    ) -> DownloadResult:
        """Выполнение сценария загрузки глав и создания книг."""
        novel_info_copy: Dict[str, Any] = copy.deepcopy(dict(request.novel_info))
        novel_id = novel_info_copy.get("id")
        temp_dir = self.cache.cache_dir

        created_files: List[str] = []
        format_errors: Dict[str, str] = {}

        try:
            if novel_id is not None:
                self.cleanup_temp_folder(novel_id, temp_dir)

            opts = request.options if request.options is not None else settings.snapshot()

            if not opts.cache_chapters and len(request.format_ids) == 1 and request.format_ids[0] == "TXT":
                opts = replace(opts, download_images=False, download_cover=False)

            processor = ContentProcessor(
                self.api,
                self.parser,
                self.image_handler,
                opts,
                self.cache,
            )

            all_chs = request.all_chapters if request.all_chapters is not None else request.chapters
            if novel_id is not None and all_chs is not None:
                processor.metadata_extractor.get_total_volume_count(
                    novel_info_copy,
                    list(all_chs),
                )

            source_folder = (
                os.path.join(temp_dir, f"cache_images_{novel_id}")
                if opts.cache_chapters
                else os.path.join(temp_dir, f"temp_images_{novel_id}")
            )

            if opts.cache_chapters and novel_id is not None:
                novel_name = novel_info_copy.get("rus_name") or novel_info_copy.get("name")
                if novel_name:
                    self.cache.save_novel_info(str(novel_id), str(novel_name))

            _, image_folder = processor.file_manager.prepare_dirs(novel_id)

            if request.cache_only:
                _safe_call(on_status, "🔄 Загрузка глав в кэш...")
            else:
                _safe_call(on_status, "🔄 Подготовка глав...")

            _safe_call(on_progress, "Подготовка глав...", 0)

            chapters_list = [dict(ch) for ch in request.chapters]
            processor.chapter_loader.prepare_chapters(
                novel_info_copy,
                chapters_list,
                request.branch_id,
                image_folder,
                on_chapter_progress=on_chapter_progress,
            )

            if request.cache_only:
                _safe_call(on_status, "✅ Главы успешно загружены в кэш")
                _safe_call(on_progress, "Главы успешно загружены в кэш", 100)
                return DownloadResult(created_files=(), format_errors={}, cancelled=False)

            cover_fn = processor.chapter_loader.download_cover(novel_info_copy, image_folder)
            if cover_fn:
                novel_info_copy["cover_filename"] = cover_fn

            override_folder = None
            if opts.compress_images and (opts.download_images or opts.download_cover):
                if opts.cache_chapters and novel_id is not None:
                    _safe_call(on_status, "Сжатие изображений...")
                    _safe_call(on_progress, "Сжатие изображений...", 50)
                    target_folder = os.path.join(temp_dir, f"temp_images_{novel_id}")
                    self.image_handler.compress_folder(source_folder, target_folder)
                    override_folder = target_folder

            if override_folder:
                processor.override_image_folder = override_folder

            total_formats = len(request.format_ids)
            for idx, fmt_id in enumerate(request.format_ids):
                creator_cls = self.creators_registry.get(fmt_id)
                if not creator_cls:
                    error_msg = f"Неизвестный формат: {fmt_id}"
                    format_errors[fmt_id] = error_msg
                    _safe_call(on_status, f"❌ {error_msg}")
                    _safe_call(on_format_progress, fmt_id, idx + 1, total_formats)
                    continue

                try:
                    creator = creator_cls(processor)
                    filename = creator.create(
                        novel_info_copy,
                        chapters_list,
                        request.branch_id,
                        save_dir=request.save_dir,
                    )
                    created_files.append(filename)
                    _safe_call(on_status, f"✅ {creator.format_name} успешно создан: {filename}")
                    _safe_call(on_format_progress, fmt_id, idx + 1, total_formats)
                except OperationCancelledError:
                    raise
                except Exception as exc:
                    format_errors[fmt_id] = str(exc)
                    fmt_name = getattr(creator_cls, "format_name", fmt_id)
                    _safe_call(on_status, f"❌ Ошибка при создании {fmt_name}: {exc}")
                    _safe_call(on_format_progress, fmt_id, idx + 1, total_formats)

            _safe_call(on_progress, "Операция завершена", 100)

            return DownloadResult(
                created_files=tuple(created_files),
                format_errors=format_errors,
                cancelled=False,
            )

        except OperationCancelledError:
            return DownloadResult(
                created_files=tuple(created_files),
                format_errors=format_errors,
                cancelled=True,
            )
        finally:
            if novel_id is not None:
                self.cleanup_temp_folder(novel_id, temp_dir)
