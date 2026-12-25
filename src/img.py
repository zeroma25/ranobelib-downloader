"""
Модуль для работы с изображениями RanobeLIB
"""

import hashlib
import io
import os
import re
import secrets
import shutil
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple, TYPE_CHECKING
from urllib.parse import urlparse

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .api import OperationCancelledError, RanobeLibAPI, _RequestAuthChanged
from .cache import ChapterCache, resolve_safe_image_path
from .events import ContextEventSink, EventSink, ImageProgressEvent, ImageWarningEvent, ensure_operation_id
from .settings import LEGACY_IMAGE_JPEG_QUALITY, LEGACY_IMAGE_MAX_DIMENSION

if TYPE_CHECKING:
    from .settings import DownloadOptions


def draw_volume_badge(data: bytes, number: str) -> bytes:
    """Добавляет номер тома в правом верхнем углу копии обложки."""
    with Image.open(io.BytesIO(data)) as source:
        if getattr(source, "is_animated", False):
            return data
        fmt = source.format
        image = ImageOps.exif_transpose(source).convert("RGBA")

    width, height = image.size
    margin = max(1, round(min(width, height) * 0.03))
    size = max(1, round(min(width * 0.15, height * 0.4)))
    stroke = max(1, size // 35)
    font = ImageFont.load_default(size=size)
    left, _, right, _ = font.getbbox(number, stroke_width=stroke)
    _, top, _, bottom = font.getbbox("0123456789", stroke_width=stroke)
    badge = Image.new("RGBA", (right - left + 2 * margin, bottom - top + 2 * margin))
    scale = 4
    mask = Image.new("L", (badge.width * scale, badge.height * scale))
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, mask.width - 1, mask.height - 1), margin * scale, fill=204
    )
    badge.putalpha(mask.resize(badge.size, Image.Resampling.LANCZOS))
    draw = ImageDraw.Draw(badge)
    draw.text((margin - left, margin - top), number, font=font, fill="white", stroke_width=stroke)
    badge.thumbnail((max(1, width - 2 * margin), max(1, height - 2 * margin)), Image.Resampling.LANCZOS)
    image.alpha_composite(badge, (width - margin - badge.width, margin))

    output = io.BytesIO()
    if fmt == "JPEG":
        image.convert("RGB").save(output, fmt, quality=95)
    else:
        image.save(output, fmt)
    return output.getvalue()


def _sanitize_url(url: str) -> str:
    """Удаление query-параметров и чувствительных фрагментов из URL для логов."""
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    except Exception:
        return url[:80]


Image.MAX_IMAGE_PIXELS = 50_000_000

MAX_IMAGE_BYTES = 50 * 1024 * 1024
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 30
PARTIAL_HASH_BYTES = 64 * 1024
EARLY_ABORT_MIN_REMAINING_BYTES = 512 * 1024
MAX_IMAGE_DIMENSION = LEGACY_IMAGE_MAX_DIMENSION
MAX_COMPRESS_WORKERS = 4


@dataclass(frozen=True)
class ImageOptimizationResult:
    """Результат обработки одного изображения, включая сохранённый оригинал."""

    bytes_before: int
    bytes_after: int
    optimized: bool = False
    failed: bool = False
    renamed: Optional[tuple[str, str]] = None


@dataclass(frozen=True)
class ImageOptimizationSummary:
    """Статистика только использованных при экспорте изображений."""

    optimized: int = 0
    unchanged: int = 0
    failed: int = 0
    bytes_before: int = 0
    bytes_after: int = 0
    renamed: tuple[tuple[str, str], ...] = ()

    @property
    def total(self) -> int:
        return self.optimized + self.unchanged + self.failed

    @classmethod
    def from_results(cls, results: Sequence[ImageOptimizationResult]) -> "ImageOptimizationSummary":
        return cls(
            optimized=sum(result.optimized for result in results),
            unchanged=sum(not result.optimized and not result.failed for result in results),
            failed=sum(result.failed for result in results),
            bytes_before=sum(result.bytes_before for result in results),
            bytes_after=sum(result.bytes_after for result in results),
            renamed=tuple(result.renamed for result in results if result.renamed),
        )


@dataclass(frozen=True)
class CoverSource:
    """Явно выбранная обложка: URL либо локальный файл."""

    url: Optional[str] = None
    local_path: Optional[str] = None

    def __post_init__(self) -> None:
        if (self.url is None) == (self.local_path is None):
            raise ValueError("Нужно указать ровно один источник обложки: URL или локальный файл")
        source = self.url if self.url is not None else self.local_path
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Источник обложки должен быть непустой строкой")


def read_local_image(filepath: str) -> Tuple[bytes, str]:
    """Читает и проверяет локальное изображение без изменения исходного файла."""
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("Путь к изображению должен быть непустой строкой")
    try:
        with open(filepath, "rb") as file:
            content = file.read(MAX_IMAGE_BYTES + 1)
    except (OSError, ValueError) as exc:
        raise ValueError("Не удалось прочитать локальное изображение") from exc
    if len(content) > MAX_IMAGE_BYTES:
        raise ValueError("Изображение превысило лимит размера")

    format_map = {"JPEG": ".jpg", "PNG": ".png", "GIF": ".gif", "WEBP": ".webp", "BMP": ".bmp"}
    try:
        with Image.open(io.BytesIO(content)) as image:
            image_format = image.format
            ext = format_map.get(image_format)
            image.verify()
        if ext is not None:
            with Image.open(io.BytesIO(content)) as image:
                for frame in range(getattr(image, "n_frames", 1)):
                    image.seek(frame)
                    if Image.MAX_IMAGE_PIXELS is not None and image.width * image.height > Image.MAX_IMAGE_PIXELS:
                        raise Image.DecompressionBombError("Изображение превысило лимит пикселей")
                    image.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("Изображение слишком велико") from exc
    except Exception as exc:
        raise ValueError("Файл не является читаемым изображением или повреждён") from exc
    if ext is None:
        raise ValueError(f"Неподдерживаемый формат изображения: {image_format}")
    return content, ext


class ImageHandler:
    """Класс для обработки изображений"""

    def __init__(self, api: RanobeLibAPI, cache: ChapterCache):
        self.api = api
        self.options: Optional["DownloadOptions"] = None
        self.image_counters: dict[str, int] = {}
        self._state_lock = threading.RLock()
        self.hash_to_filename: dict[str, str] = {}
        self.size_to_filenames: dict[int, list[str]] = {}
        self.partial_hash_to_filename: dict[tuple[int, str], str] = {}
        self._partial_hash_scanned: set[tuple[str, int]] = set()
        self.url_cache: dict[tuple[str, str], str] = {}
        self.populated_folders: set[str] = set()
        self.persistent_cache = cache

    def _save_to_persistent_cache(self, folder: str, url: str, filename: str) -> None:
        """Сохраняет запись в персистентный кэш, если разрешено настройками."""
        if not (self.options and self.options.cache_chapters):
            return
            
        folder_basename = os.path.basename(os.path.normpath(folder))
        try:
            filepath = os.path.join(folder, filename)
            size = os.path.getsize(filepath)
            self.persistent_cache.save_image(folder_basename, url, filename, size)
        except OSError:
            pass

    def reset(self) -> None:
        """Сброс состояния обработчика для новой сессии скачивания."""
        with self._state_lock:
            self.image_counters.clear()
            self.hash_to_filename.clear()
            self.size_to_filenames.clear()
            self.partial_hash_to_filename.clear()
            self._partial_hash_scanned.clear()
            self.url_cache.clear()
            self.populated_folders.clear()

    def _init_counter(self, folder: str, prefix: str) -> None:
        """Инициализирует счётчик для префикса одним сканированием папки."""
        with self._state_lock:
            if prefix in self.image_counters:
                return
            pattern = re.compile(
                rf"^{re.escape(prefix)}_(\d+)\.(?:jpe?g|png|gif|webp|bmp|svg)$", re.IGNORECASE
            )
            max_n = 0
            try:
                with os.scandir(folder) as it:
                    for entry in it:
                        m = pattern.match(entry.name)
                        if m:
                            max_n = max(max_n, int(m.group(1)))
            except OSError:
                pass
            self.image_counters[prefix] = max_n + 1

    def populate_hash_cache(self, folder: str) -> None:
        """Заполняет кэш хэшей уже существующими файлами из папки для дедупликации между сессиями."""
        with self._state_lock:
            if folder in self.populated_folders:
                return

        if not os.path.exists(folder):
            return

        size_to_files: dict[int, list[str]] = {}
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    if entry.name.startswith("temp_") or not entry.is_file(follow_symlinks=False):
                        continue
                    try:
                        size = entry.stat(follow_symlinks=False).st_size
                        size_to_files.setdefault(size, []).append(entry.name)
                    except OSError:
                        pass
        except OSError:
            return

        computed_hashes: dict[str, str] = {}
        for size, filenames in size_to_files.items():
            if len(filenames) > 1:
                for filename in filenames:
                    filepath = os.path.join(folder, filename)
                    file_hash = self._get_file_hash(filepath)
                    if file_hash:
                        computed_hashes[file_hash] = filename

        with self._state_lock:
            if folder in self.populated_folders:
                return

            for size, filenames in size_to_files.items():
                existing = self.size_to_filenames.setdefault(size, [])
                for fn in filenames:
                    if fn not in existing:
                        existing.append(fn)

            for file_hash, filename in computed_hashes.items():
                self.hash_to_filename.setdefault(file_hash, filename)

            self.populated_folders.add(folder)

    def _ensure_partial_hashes_for_size(self, folder: str, size: int) -> None:
        """Лениво считает частичные хэши для уже существующих файлов заданного размера."""
        with self._state_lock:
            cache_key = (folder, size)
            if cache_key in self._partial_hash_scanned:
                return
            filenames = list(self.size_to_filenames.get(size, []))

        computed: list[tuple[str, str]] = []
        for filename in filenames:
            filepath = os.path.join(folder, filename)
            if not os.path.exists(filepath):
                continue
            partial_hash = self._get_partial_hash(filepath)
            if partial_hash:
                computed.append((partial_hash, filename))

        with self._state_lock:
            for partial_hash, filename in computed:
                self.partial_hash_to_filename.setdefault((size, partial_hash), filename)
            self._partial_hash_scanned.add(cache_key)

    def download_image(
        self,
        url: str,
        folder: str,
        filename: Optional[str] = None,
        deduplicate: bool = False,
        filename_prefix: str = "img",
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> Optional[str]:
        """Скачивание, обработка и сохранение изображения."""
        event = self.api.cancellation_event
        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)
            event_sink = ContextEventSink(
                event_sink,
                {
                    "resource_kind": "cover" if filename == "cover" or filename_prefix == "cover" else "image",
                    "url_sanitized": _sanitize_url(url), "filename": filename,
                },
            )

        cache_key = (folder, url)

        if deduplicate:
            with self._state_lock:
                cached_name = self.url_cache.get(cache_key)
            if cached_name and os.path.exists(os.path.join(folder, cached_name)):
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                return cached_name

            if self.options and self.options.cache_chapters:
                folder_basename = os.path.basename(os.path.normpath(folder))
                entry = self.persistent_cache.get_cached_image(folder_basename, url)
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                if entry:
                    candidate_path = os.path.join(folder, entry["filename"])
                    try:
                        on_disk_size = os.path.getsize(candidate_path)
                    except OSError:
                        on_disk_size = None
                    if on_disk_size is not None:
                        if on_disk_size == entry["size"]:
                            with self._state_lock:
                                self.url_cache[cache_key] = entry["filename"]
                            if event.is_set():
                                raise OperationCancelledError("Операция отменена")
                            return entry["filename"]
                        else:
                            try:
                                os.remove(candidate_path)
                            except OSError:
                                pass

        os.makedirs(folder, exist_ok=True)
        if deduplicate:
            self.populate_hash_cache(folder)

        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        try:
            content, _, early_match = self._fetch_image(
                url,
                partial_hash_cache=self.partial_hash_to_filename if deduplicate else None,
                folder=folder,
                event_sink=event_sink,
                operation_id=operation_id,
            )
        except (requests.exceptions.RequestException, ValueError) as e:
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            if event_sink:
                event_sink.emit(
                    ImageWarningEvent(
                        operation_id=operation_id,
                        reason=f"Ошибка при скачивании изображения {_sanitize_url(url)}: {e}",
                        url_sanitized=_sanitize_url(url),
                    )
                )
            return None

        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        if early_match:
            with self._state_lock:
                self.url_cache[cache_key] = early_match
            if deduplicate:
                self._save_to_persistent_cache(folder, url, early_match)
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            return early_match

        ext = self._validate_and_get_extension(content, url, event_sink=event_sink, operation_id=operation_id)
        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        if not ext:
            return None

        raw_partial_hash: Optional[str] = None
        raw_full_hash: Optional[str] = None

        if deduplicate:
            raw_partial_hash = hashlib.blake2b(
                content[:PARTIAL_HASH_BYTES], digest_size=16
            ).hexdigest()

            can_deduplicate_raw = ext.lower() not in (".webp", ".bmp")
            if can_deduplicate_raw:
                raw_full_hash = hashlib.blake2b(content, digest_size=16).hexdigest()
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                target_filename: Optional[str] = None
                with self._state_lock:
                    if raw_full_hash in self.hash_to_filename:
                        candidate_target = self.hash_to_filename[raw_full_hash]
                        if os.path.exists(os.path.join(folder, candidate_target)):
                            self.url_cache[cache_key] = candidate_target
                            target_filename = candidate_target
                        else:
                            del self.hash_to_filename[raw_full_hash]

                if target_filename:
                    self._save_to_persistent_cache(folder, url, target_filename)
                    if event.is_set():
                        raise OperationCancelledError("Операция отменена")
                    return target_filename

        temp_name = f"temp_{secrets.token_hex(8)}{ext}"
        temp_path = os.path.join(folder, temp_name)
        temp_paths = {temp_path}
        if ext.lower() in (".webp", ".bmp"):
            temp_paths.add(os.path.splitext(temp_path)[0] + ".jpg")
            temp_paths.add(os.path.splitext(temp_path)[0] + ".png")

        try:
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            with open(temp_path, "wb") as f:
                f.write(content)

            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            processed_path = self._convert_image(temp_path, event_sink=event_sink, operation_id=operation_id)
            content_is_current = (processed_path == temp_path)

            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            if deduplicate:
                if content_is_current:
                    processed_size = len(content)
                    if raw_full_hash is None:
                        raw_full_hash = hashlib.blake2b(content, digest_size=16).hexdigest()
                    file_hash = raw_full_hash
                    processed_partial_hash = raw_partial_hash
                else:
                    try:
                        processed_size = os.path.getsize(processed_path)
                    except OSError:
                        processed_size = -1

                    file_hash, processed_partial_hash = self._get_full_and_partial_hash(
                        processed_path, event_sink=event_sink, operation_id=operation_id
                    )

                if processed_size > 0:
                    with self._state_lock:
                        size_files = list(self.size_to_filenames.get(processed_size, []))
                        known_names = set(self.hash_to_filename.values())
                        unhashed_files = [fn for fn in size_files if fn not in known_names]

                    new_hashes = {}
                    for fn in unhashed_files:
                        if event.is_set():
                            raise OperationCancelledError("Операция отменена")
                        p = os.path.join(folder, fn)
                        if os.path.exists(p):
                            h = self._get_file_hash(p, event_sink=event_sink, operation_id=operation_id)
                            if h:
                                new_hashes[h] = fn

                    if new_hashes:
                        with self._state_lock:
                            for h, fn in new_hashes.items():
                                self.hash_to_filename.setdefault(h, fn)

            match_filename: Optional[str] = None
            final_name: Optional[str] = None

            with self._state_lock:
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                if deduplicate and file_hash and file_hash in self.hash_to_filename:
                    candidate_target = self.hash_to_filename[file_hash]
                    target_path = os.path.join(folder, candidate_target)
                    if os.path.exists(target_path):
                        self.url_cache[cache_key] = candidate_target
                        match_filename = candidate_target
                    else:
                        del self.hash_to_filename[file_hash]

                if match_filename is None:
                    if filename:
                        _, ext = os.path.splitext(processed_path)
                        final_name = f"{filename}{ext}"
                    else:
                        _, ext = os.path.splitext(processed_path)
                        self._init_counter(folder, filename_prefix)
                        counter = self.image_counters[filename_prefix]
                        self.image_counters[filename_prefix] = counter + 1
                        final_name = f"{filename_prefix}_{counter}{ext}"

                    final_path = os.path.join(folder, final_name)
                    if not os.path.exists(processed_path):
                        return None
                    if event.is_set():
                        raise OperationCancelledError("Операция отменена")
                    if processed_path != final_path:
                        try:
                            os.replace(processed_path, final_path)
                        except OSError as e:
                            if event.is_set():
                                raise OperationCancelledError("Операция отменена")
                            if event_sink:
                                event_sink.emit(
                                    ImageWarningEvent(
                                        operation_id=operation_id,
                                        reason=f"Не удалось заменить изображение {processed_path} -> {final_path}: {e}",
                                        filename=final_name,
                                    )
                                )
                            return None

                    temp_paths.discard(final_path)
                    if deduplicate:
                        self.url_cache[cache_key] = final_name
                        if file_hash:
                            self.hash_to_filename[file_hash] = final_name
                            if processed_size > 0:
                                if processed_size not in self.size_to_filenames:
                                    self.size_to_filenames[processed_size] = []
                                if final_name not in self.size_to_filenames[processed_size]:
                                    self.size_to_filenames[processed_size].append(final_name)

                        self.partial_hash_to_filename[(len(content), raw_partial_hash)] = final_name
                        if processed_size > 0 and processed_partial_hash:
                            self.partial_hash_to_filename[(processed_size, processed_partial_hash)] = final_name

            if match_filename:
                self._save_to_persistent_cache(folder, url, match_filename)
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                return match_filename

            if deduplicate:
                self._save_to_persistent_cache(folder, url, final_name)

            return final_name
        finally:
            for path in temp_paths:
                try:
                    os.remove(path)
                except OSError:
                    pass

    def import_local_image(
        self,
        filepath: str,
        folder: str,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> str:
        """Импортирует локальную обложку, обрабатывая только отдельную рабочую копию."""
        event = self.api.cancellation_event
        if event.is_set():
            raise OperationCancelledError("Операция отменена")
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)
            event_sink = ContextEventSink(event_sink, {"resource_kind": "cover"})

        final_path = None
        try:
            content, ext = read_local_image(filepath)
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            content_hash = hashlib.blake2b(content, digest_size=16).hexdigest()
            os.makedirs(folder, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="temp_", dir=folder) as temp_folder:
                temp_path = os.path.join(temp_folder, f"cover{ext}")
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                with open(temp_path, "wb") as file:
                    file.write(content)
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                processed_path = self._convert_image(temp_path, event_sink=event_sink, operation_id=operation_id)
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")

                _, ext = os.path.splitext(processed_path)
                fd, final_path = tempfile.mkstemp(prefix=f"cover_local_{content_hash}_", suffix=ext, dir=folder)
                os.close(fd)
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                os.replace(processed_path, final_path)
                filename = os.path.basename(final_path)
                final_path = None
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            return filename
        except (OSError, ValueError):
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            raise
        finally:
            if final_path is not None:
                try:
                    os.remove(final_path)
                except OSError:
                    pass

    def _fetch_image(
        self,
        url: str,
        partial_hash_cache: Optional[dict[tuple[int, str], str]] = None,
        folder: Optional[str] = None,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> Tuple[bytes, Optional[str], Optional[str]]:
        """Скачивание содержимого изображения и его Content-Type с повторными попытками."""
        event = self.api.cancellation_event
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        def fetch():
            if event.is_set():
                raise OperationCancelledError("Операция отменена")
            full_url = self.api.site_url.rstrip("/") + url if url.startswith("/") else url

            try:
                site_netloc = urlparse(self.api.site_url).netloc
                api_netloc = urlparse(self.api.api_url).netloc
                target_netloc = urlparse(full_url).netloc
                
                is_trusted_host = bool(
                    site_netloc and target_netloc and
                    (target_netloc == site_netloc or target_netloc == "cdnlibs.org" or target_netloc.endswith(".cdnlibs.org"))
                )
                is_api_host = bool(api_netloc and target_netloc and target_netloc == api_netloc)
            except ValueError:
                is_trusted_host = False
                is_api_host = False

            req_id = None
            limiter = None
            wait_kwargs = {"event_sink": event_sink, "operation_id": operation_id} if event_sink is not None else {}
            if is_trusted_host and not is_api_host:
                limiter = self.api.image_limiter
                req_id = limiter.acquire(event, **wait_kwargs)

            if event.is_set():
                if limiter is not None and req_id is not None:
                    limiter.release(req_id)
                raise OperationCancelledError

            response = None
            try:
                if is_api_host:
                    while True:
                        reservation = self.api._acquire_request_budget(event, None, False, full_url, **wait_kwargs)
                        limiter, req_id = reservation.limiter, reservation.req_id
                        try:
                            with self.api._request_session(reservation, event) as session:
                                response = session.get(reservation.url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), stream=True)
                            break
                        except _RequestAuthChanged:
                            continue
                else:
                    if limiter is not None:
                        limiter.commit(req_id)
                    response = self.api.session.get(
                        full_url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), stream=True
                    )
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                if req_id is not None and limiter is not None:
                    limiter.observe(response, req_id)
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                response.raise_for_status()

                declared = response.headers.get("Content-Length")
                declared_size = int(declared) if declared and declared.isdigit() else None
                if declared_size and declared_size > MAX_IMAGE_BYTES:
                    raise ValueError(f"Изображение слишком велико: {declared_size // 1024} КБ")

                if partial_hash_cache is not None and declared_size is not None and folder is not None:
                    self._ensure_partial_hashes_for_size(folder, declared_size)

                content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()

                def check_prefix_match(prefix: bytes) -> Optional[str]:
                    if not partial_hash_cache or declared_size is None or folder is None:
                        return None
                    prefix_hash = hashlib.blake2b(prefix, digest_size=16).hexdigest()
                    with self._state_lock:
                        candidate = partial_hash_cache.get((declared_size, prefix_hash))
                    if candidate and os.path.exists(os.path.join(folder, candidate)):
                        return candidate
                    return None

                buf = bytearray()
                match_result: Optional[str] = None
                checked_prefix = partial_hash_cache is None or declared_size is None
                chunks = response.iter_content(8 * 1024)
                while True:
                    if event.is_set():
                        raise OperationCancelledError("Операция отменена")
                    try:
                        chunk = next(chunks)
                    except StopIteration:
                        break
                    if event.is_set():
                        raise OperationCancelledError("Операция отменена")
                    buf.extend(chunk)

                    if not checked_prefix and len(buf) >= PARTIAL_HASH_BYTES:
                        checked_prefix = True
                        match_result = check_prefix_match(bytes(buf[:PARTIAL_HASH_BYTES]))

                        if match_result and declared_size is not None:
                            remaining = declared_size - len(buf)
                            if remaining >= EARLY_ABORT_MIN_REMAINING_BYTES:
                                if event.is_set():
                                    raise OperationCancelledError("Операция отменена")
                                return bytes(buf), content_type, match_result

                    if len(buf) > MAX_IMAGE_BYTES:
                        raise ValueError("Изображение превысило лимит размера")

                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                if not checked_prefix:
                    match_result = check_prefix_match(bytes(buf))

                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                return bytes(buf), content_type, match_result
            except requests.exceptions.RequestException as exc:
                if event.is_set():
                    raise OperationCancelledError("Операция отменена")
                exc._api_rate_limiters = (limiter if limiter is not None else self.api.backpressure,)
                raise
            finally:
                if response is not None:
                    response.close()

        if event_sink is not None or operation_id is not None:
            return self.api._retry_request(fetch, event_sink=event_sink, operation_id=operation_id)
        return self.api._retry_request(fetch)

    def _validate_and_get_extension(
        self,
        content: bytes,
        url: str,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> Optional[str]:
        """Валидирует скачанные данные и определяет расширение на основе содержимого."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        try:
            with Image.open(io.BytesIO(content)) as img:
                img.verify()
                
                format_map = {
                    "JPEG": ".jpg",
                    "PNG": ".png",
                    "GIF": ".gif",
                    "WEBP": ".webp",
                    "BMP": ".bmp",
                }
                ext = format_map.get(img.format)
                if ext is None:
                    if event_sink:
                        event_sink.emit(
                            ImageWarningEvent(
                                operation_id=operation_id,
                                reason=f"Неподдерживаемый формат изображения: {img.format} ({_sanitize_url(url)})",
                                url_sanitized=_sanitize_url(url),
                            )
                        )
                return ext
        except Exception:
            try:
                import xml.etree.ElementTree as ET
                root = ET.fromstring(content)
                tag = root.tag.lower()
                if tag == "svg" or tag == "{http://www.w3.org/2000/svg}svg":
                    return ".svg"
            except Exception:
                pass
                
            if event_sink:
                event_sink.emit(
                    ImageWarningEvent(
                        operation_id=operation_id,
                        reason=f"Файл по ссылке {_sanitize_url(url)} не является валидным изображением",
                        url_sanitized=_sanitize_url(url),
                    )
                )
            return None

    def _convert_image(
        self,
        filepath: str,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> str:
        """Подготовка webp/bmp для экспорта без потери прозрачности и анимации."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        filename, ext = os.path.splitext(os.path.basename(filepath))
        if ext.lower() in [".webp", ".bmp"]:
            try:
                with Image.open(filepath) as img:
                    if getattr(img, "is_animated", False):
                        return filepath
                    normalized = ImageOps.exif_transpose(img)
                    transparent = "A" in normalized.getbands() or "transparency" in normalized.info
                    image_format = "PNG" if transparent else "JPEG"
                    suffix = ".png" if transparent else ".jpg"
                    converted = normalized.convert("RGBA" if transparent else "RGB")
                    new_filepath = os.path.join(os.path.dirname(filepath), f"{filename}{suffix}")
                    save_kwargs = {"optimize": True}
                    if image_format == "JPEG":
                        save_kwargs["quality"] = 90
                    if converted.info.get("icc_profile"):
                        save_kwargs["icc_profile"] = converted.info["icc_profile"]
                    converted.save(new_filepath, format=image_format, **save_kwargs)
                if os.path.exists(filepath):
                    os.remove(filepath)
                filepath = new_filepath
            except Exception as e:
                if event_sink:
                    event_sink.emit(
                        ImageWarningEvent(
                            operation_id=operation_id,
                            reason=f"Не удалось подготовить формат изображения {filepath}: {e}",
                            filename=os.path.basename(filepath),
                        )
                    )

        return filepath

    def _compress_image(
        self,
        src_path: str,
        dst_path: str,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
        *,
        options: Optional["DownloadOptions"] = None,
    ) -> ImageOptimizationResult:
        """Ограничивает разрешение и оптимизирует кодирование экспортной копии."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
            raise OperationCancelledError("Оптимизация изображений отменена")

        in_place = os.path.normcase(os.path.abspath(src_path)) == os.path.normcase(os.path.abspath(dst_path))
        tmp_path = f"{dst_path}.{uuid.uuid4().hex[:8]}.tmp"
        bytes_before = os.path.getsize(src_path)
        optimized = False
        failed = False
        publish_tmp = False
        jpeg_path = None
        image_options = options if options is not None else self.options
        max_dimension = image_options.image_max_dimension if image_options else MAX_IMAGE_DIMENSION
        jpeg_quality = image_options.image_jpeg_quality if image_options else LEGACY_IMAGE_JPEG_QUALITY

        try:
            enabled = image_options is None or image_options.compress_images
            if enabled and os.path.splitext(src_path)[1].lower() != ".svg":
                with Image.open(src_path) as img:
                    if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
                        raise OperationCancelledError("Оптимизация изображений отменена")
                    if not getattr(img, "is_animated", False):
                        img_format = img.format or "JPEG"
                        image = ImageOps.exif_transpose(img)
                        convert_png = (
                            img_format == "PNG" and image_options is not None
                            and image_options.image_convert_png_to_jpeg is True
                            and image.mode in ("1", "L", "LA", "P", "RGB", "RGBA")
                            and "transparency" not in image.info
                            and ("A" not in image.getbands() or image.getextrema()[-1][0] == 255)
                        )
                        width, height = image.size
                        resized = max(width, height) > max_dimension
                        if resized:
                            ratio = min(max_dimension / width, max_dimension / height)
                            new_size = (max(1, int(width * ratio)), max(1, int(height * ratio)))
                            image = image.resize(new_size, getattr(Image, "Resampling", Image).LANCZOS)

                        if resized or img_format in ("JPEG", "PNG"):
                            if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
                                raise OperationCancelledError("Оптимизация изображений отменена")
                            save_kwargs = {}
                            if img_format == "JPEG":
                                save_kwargs.update(quality=jpeg_quality, optimize=True)
                            elif img_format == "PNG":
                                save_kwargs["optimize"] = True
                            elif img_format == "WEBP":
                                save_kwargs["quality"] = 90
                            if img_format in ("JPEG", "PNG", "WEBP") and image.info.get("icc_profile"):
                                save_kwargs["icc_profile"] = image.info["icc_profile"]
                            image.save(tmp_path, format=img_format, **save_kwargs)

                            if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
                                raise OperationCancelledError("Оптимизация изображений отменена")
                            encoded_size = os.path.getsize(tmp_path)
                            publish_tmp = resized or encoded_size < bytes_before
                            if convert_png:
                                png_size = encoded_size if publish_tmp else bytes_before
                                with tempfile.NamedTemporaryFile(
                                    dir=os.path.dirname(dst_path), prefix="img_", suffix=".jpg", delete=False,
                                ) as jpeg:
                                    jpeg_path = jpeg.name
                                    mode = "L" if image.mode in ("1", "L", "LA") else "RGB"
                                    image.convert(mode).save(jpeg, format="JPEG", quality=jpeg_quality, **save_kwargs)
                                if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
                                    raise OperationCancelledError("Оптимизация изображений отменена")
                                jpeg_size = os.path.getsize(jpeg_path)
                                if jpeg_size * 10 <= png_size * 9:
                                    renamed = (os.path.basename(src_path), os.path.basename(jpeg_path))
                                    jpeg_path = None
                                    return ImageOptimizationResult(bytes_before, jpeg_size, optimized=True, renamed=renamed)

            if publish_tmp:
                if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
                    raise OperationCancelledError("Оптимизация изображений отменена")
                os.replace(tmp_path, dst_path)
                optimized = True

        except OperationCancelledError:
            raise
        except Exception as e:
            failed = True
            if event_sink:
                event_sink.emit(
                    ImageWarningEvent(
                        operation_id=operation_id,
                        reason=f"Не удалось оптимизировать изображение {src_path}: {e}",
                        filename=os.path.basename(src_path),
                    )
                )
        finally:
            for path in (tmp_path, jpeg_path):
                if path:
                    try:
                        os.remove(path)
                    except OSError:
                        pass

        if not optimized and not in_place:
            if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
                raise OperationCancelledError("Оптимизация изображений отменена")
            shutil.copy2(src_path, dst_path)
        return ImageOptimizationResult(bytes_before, os.path.getsize(dst_path), optimized, failed)

    def compress_folder(
        self,
        source_folder: str,
        target_folder: str,
        filenames: Optional[Sequence[str]] = None,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
        *,
        options: Optional["DownloadOptions"] = None,
    ) -> ImageOptimizationSummary:
        """Оптимизирует выбранные ресурсы параллельно и возвращает фактическую статистику."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
            raise OperationCancelledError("Оптимизация изображений отменена")

        if not os.path.exists(source_folder):
            return ImageOptimizationSummary()

        os.makedirs(target_folder, exist_ok=True)

        if filenames is None:
            candidates = os.listdir(source_folder)
        else:
            candidates = list(dict.fromkeys(filenames))

        target_items: list[tuple[str, str, str]] = []
        for f in candidates:
            safe_src = resolve_safe_image_path(source_folder, f, must_exist=True)
            safe_dst = resolve_safe_image_path(target_folder, f, must_exist=False)
            if safe_src is not None and safe_dst is not None:
                target_items.append((safe_src.name, str(safe_src), str(safe_dst)))

        if not target_items:
            return ImageOptimizationSummary()

        if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
            raise OperationCancelledError("Оптимизация изображений отменена")

        total = len(target_items)
        if event_sink is not None:
            event_sink.emit(
                ImageProgressEvent(
                    operation_id=operation_id,
                    current=0,
                    total=total,
                )
            )

        workers = min(MAX_COMPRESS_WORKERS, (os.cpu_count() or 1))
        results: list[ImageOptimizationResult] = []
        image_options = options if options is not None else self.options

        if workers <= 1 or total < 2:
            for idx, (filename, src_path, dst_path) in enumerate(target_items, start=1):
                if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
                    raise OperationCancelledError("Оптимизация изображений отменена")
                results.append(self._compress_image(
                    src_path, dst_path, event_sink=event_sink, operation_id=operation_id, options=image_options,
                ))
                if event_sink is not None:
                    event_sink.emit(
                        ImageProgressEvent(
                            operation_id=operation_id,
                            current=idx,
                            total=total,
                            filename=filename,
                        )
                    )
            return ImageOptimizationSummary.from_results(results)

        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="compress")
        try:
            future_to_filename = {
                pool.submit(
                    self._compress_image,
                    src_path,
                    dst_path,
                    event_sink=event_sink,
                    operation_id=operation_id,
                    options=image_options,
                ): filename
                for filename, src_path, dst_path in target_items
            }

            completed_count = 0
            for future in as_completed(future_to_filename):
                if self.api and getattr(self.api, "cancellation_event", None) and self.api.cancellation_event.is_set():
                    raise OperationCancelledError("Оптимизация изображений отменена")
                results.append(future.result())
                completed_count += 1
                if event_sink is not None:
                    fname = future_to_filename[future]
                    event_sink.emit(
                        ImageProgressEvent(
                            operation_id=operation_id,
                            current=completed_count,
                            total=total,
                            filename=fname,
                        )
                    )
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        return ImageOptimizationSummary.from_results(results)

    def _get_file_hash(
        self,
        filepath: str,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> Optional[str]:
        """Вычисление BLAKE2b-хэша содержимого файла."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        try:
            hash_obj = hashlib.blake2b(digest_size=16)
            with open(filepath, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    hash_obj.update(chunk)
            return hash_obj.hexdigest()
        except OSError as e:
            if event_sink:
                event_sink.emit(
                    ImageWarningEvent(
                        operation_id=operation_id,
                        reason=f"Не удалось вычислить хэш изображения {filepath}: {e}",
                        filename=os.path.basename(filepath),
                    )
                )
            return None

    def _get_partial_hash(
        self,
        filepath: str,
        max_bytes: int = PARTIAL_HASH_BYTES,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> Optional[str]:
        """Вычисление BLAKE2b-хэша первых max_bytes байт файла (для быстрого раннего сравнения)."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        try:
            hash_obj = hashlib.blake2b(digest_size=16)
            with open(filepath, "rb") as f:
                hash_obj.update(f.read(max_bytes))
            return hash_obj.hexdigest()
        except OSError as e:
            if event_sink:
                event_sink.emit(
                    ImageWarningEvent(
                        operation_id=operation_id,
                        reason=f"Не удалось вычислить частичный хэш изображения {filepath}: {e}",
                        filename=os.path.basename(filepath),
                    )
                )
            return None

    def _get_full_and_partial_hash(
        self,
        filepath: str,
        max_bytes: int = PARTIAL_HASH_BYTES,
        event_sink: Optional[EventSink] = None,
        operation_id: Optional[str] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Считает полный хэш и хэш первых max_bytes байт за один проход по файлу."""
        if event_sink is not None:
            operation_id = ensure_operation_id(operation_id)

        try:
            full_hash = hashlib.blake2b(digest_size=16)
            partial_hash = hashlib.blake2b(digest_size=16)
            read_so_far = 0
            with open(filepath, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    full_hash.update(chunk)
                    if read_so_far < max_bytes:
                        partial_hash.update(chunk[: max_bytes - read_so_far])
                    read_so_far += len(chunk)
            if read_so_far == 0:
                return None, None
            return full_hash.hexdigest(), partial_hash.hexdigest()
        except OSError as e:
            if event_sink:
                event_sink.emit(
                    ImageWarningEvent(
                        operation_id=operation_id,
                        reason=f"Не удалось вычислить хэши изображения {filepath}: {e}",
                        filename=os.path.basename(filepath),
                    )
                )
            return None, None
