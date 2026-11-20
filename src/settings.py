"""
Модуль для управления настройками приложения
"""

import json
import os
import tempfile
from dataclasses import dataclass, fields as _dc_fields
from typing import Any, Dict, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    pass

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_DATA_DIR = os.path.join(APP_ROOT, "data")
os.makedirs(USER_DATA_DIR, exist_ok=True)

_MISSING = object()


@dataclass(frozen=True)
class SaveDirectoryResult:
    """Неизменяемый результат подготовки каталога сохранения."""

    ok: bool
    path: Optional[str] = None
    error: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.ok, bool):
            raise ValueError("Поле ok должно быть типа bool.")
        if self.ok:
            if not isinstance(self.path, str) or not self.path.strip():
                raise ValueError("При ok=True обязателен непустой path.")
            if self.error is not None:
                raise ValueError("При ok=True error должен отсутствовать (None).")
        else:
            if not isinstance(self.error, str) or not self.error.strip():
                raise ValueError("При ok=False обязателен непустой error.")
            if self.path is not None:
                raise ValueError("При ok=False path должен отсутствовать (None).")


def prepare_save_directory(path: str) -> "SaveDirectoryResult":
    """Проверяет и создаёт каталог для сохранения."""
    stripped = path.strip() if path else ""
    if not stripped:
        return SaveDirectoryResult(ok=False, error="Путь не может быть пустым.")

    expanded = os.path.expanduser(stripped)
    if not os.path.isabs(expanded):
        expanded = os.path.join(APP_ROOT, expanded)
    normalized = os.path.normpath(expanded)

    if os.path.exists(normalized) and not os.path.isdir(normalized):
        return SaveDirectoryResult(
            ok=False,
            error=f"'{normalized}' является файлом, а не каталогом.",
        )

    try:
        os.makedirs(normalized, exist_ok=True)
    except OSError as exc:
        return SaveDirectoryResult(
            ok=False,
            error=f"Не удалось создать каталог: {exc}",
        )

    if not os.path.isdir(normalized):
        return SaveDirectoryResult(
            ok=False,
            error=f"Каталог не был создан: '{normalized}'.",
        )

    return SaveDirectoryResult(ok=True, path=normalized)


VALID_THEME_MODES = {"system", "light", "dark"}
DEFAULT_THEME_MODE = "system"
DEFAULT_CHAPTER_DOWNLOAD_THREADS = 1
MAX_CHAPTER_DOWNLOAD_THREADS = 4
DEFAULT_IMAGE_MAX_DIMENSION = 1200
DEFAULT_IMAGE_JPEG_QUALITY = 85
LEGACY_IMAGE_MAX_DIMENSION = 800
LEGACY_IMAGE_JPEG_QUALITY = 90
IMAGE_DIMENSION_LIMIT = 10000
MIN_IMAGE_JPEG_QUALITY = 1
MAX_IMAGE_JPEG_QUALITY = 95

IMAGE_OPTIMIZATION_MODES = {
    "off": ("Без оптимизации", None, None),
    "high": ("Высокое качество", 1600, 90),
    "balanced": ("Баланс", 1200, 85),
    "compact": ("Компактный размер", 800, 75),
    "custom": ("Свои параметры…", None, None),
}


def normalize_chapter_download_threads(value: Any) -> int:
    """Ограничивает число потоков загрузки глав диапазоном 1-4."""
    if not isinstance(value, int) or isinstance(value, bool):
        return DEFAULT_CHAPTER_DOWNLOAD_THREADS
    return max(1, min(MAX_CHAPTER_DOWNLOAD_THREADS, value))


def normalize_image_max_dimension(value: Any) -> int:
    """Нормализует максимальную сторону изображения в пикселях."""
    if not isinstance(value, int) or isinstance(value, bool):
        return DEFAULT_IMAGE_MAX_DIMENSION
    return max(1, min(IMAGE_DIMENSION_LIMIT, value))


def normalize_image_jpeg_quality(value: Any) -> int:
    """Нормализует качество JPEG, не являющееся процентом экономии."""
    if not isinstance(value, int) or isinstance(value, bool):
        return DEFAULT_IMAGE_JPEG_QUALITY
    return max(MIN_IMAGE_JPEG_QUALITY, min(MAX_IMAGE_JPEG_QUALITY, value))


def get_image_optimization_mode(enabled: bool, max_dimension: int, jpeg_quality: int) -> str:
    """Определяет режим по эффективным параметрам без дублирования настроек."""
    if not enabled:
        return "off"
    for mode, (_, dimension, quality) in IMAGE_OPTIMIZATION_MODES.items():
        if dimension == max_dimension and quality == jpeg_quality:
            return mode
    return "custom"


def image_optimization_updates(mode: str, max_dimension: int, jpeg_quality: int) -> Dict[str, Any]:
    """Готовит одинаковые изменения режима для CLI и GUI."""
    _, dimension, quality = IMAGE_OPTIMIZATION_MODES[mode]
    return {
        "compress_images": mode != "off",
        "image_max_dimension": normalize_image_max_dimension(
            max_dimension if dimension is None else dimension
        ),
        "image_jpeg_quality": normalize_image_jpeg_quality(
            jpeg_quality if quality is None else quality
        ),
    }


def format_image_optimization_parameters(enabled: bool, max_dimension: int, jpeg_quality: int) -> str:
    """Краткое описание параметров оптимизации для обоих интерфейсов."""
    if not enabled:
        return "Без уменьшения и дополнительного перекодирования"
    return f"До {max_dimension} px по большей стороне, качество JPEG {jpeg_quality}"


class Settings:
    """Класс для управления настройками приложения"""

    def __init__(self, settings_file: Optional[str] = None):
        if settings_file is None:
            self._settings_file = os.path.join(USER_DATA_DIR, "settings.json")
        else:
            self._settings_file = settings_file

        self._settings: Dict[str, Any] = {}
        self._defaults: Dict[str, Any] = {
            "chapter_download_threads": DEFAULT_CHAPTER_DOWNLOAD_THREADS,
            "cache_chapters": True,
            "download_cover": True,
            "download_images": True,
            "compress_images": True,
            "image_max_dimension": DEFAULT_IMAGE_MAX_DIMENSION,
            "image_jpeg_quality": DEFAULT_IMAGE_JPEG_QUALITY,
            "add_translator": False,
            "group_by_volumes": True,
            "split_by_volumes": False,
            "save_in_novel_folder": False,
            "save_directory": "downloads",
            "selected_formats": ["EPUB"],
            "theme_mode": DEFAULT_THEME_MODE,
            "recent_novels": [],
        }
        self.load()

    def load(self) -> None:
        """Загрузка настроек из файла"""
        self._settings = dict(self._defaults)
        try:
            if os.path.exists(self._settings_file):
                with open(self._settings_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self._settings.update(loaded)
                    self._settings["image_max_dimension"] = normalize_image_max_dimension(
                        loaded.get("image_max_dimension", LEGACY_IMAGE_MAX_DIMENSION)
                    )
                    self._settings["image_jpeg_quality"] = normalize_image_jpeg_quality(
                        loaded.get("image_jpeg_quality", LEGACY_IMAGE_JPEG_QUALITY)
                    )
                    if "theme_mode" in loaded and (
                        not isinstance(loaded["theme_mode"], str)
                        or loaded["theme_mode"] not in VALID_THEME_MODES
                    ):
                        self._settings["theme_mode"] = DEFAULT_THEME_MODE
                    if "chapter_download_threads" in loaded:
                        self._settings["chapter_download_threads"] = normalize_chapter_download_threads(
                            loaded["chapter_download_threads"]
                        )
        except Exception as e:
            print(f"⚠️ Ошибка при загрузке настроек: {e}")

    def save(self) -> bool:
        """Сохранение настроек в файл (атомарно)"""
        try:
            fd, tmp_path = tempfile.mkstemp(dir=USER_DATA_DIR, prefix="settings_", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._settings, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self._settings_file)
            return True
        except Exception as e:
            print(f"⚠️ Ошибка при сохранении настроек: {e}")
            try:
                if 'tmp_path' in locals() and os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            return False

    def get(self, key: str, default: Any = _MISSING) -> Any:
        """Получение значения настройки с нормализацией и fallback."""
        if key not in self._settings and default is not _MISSING:
            return default

        value = self._settings.get(key, self._defaults.get(key))

        if key == "theme_mode":
            if not isinstance(value, str) or value not in VALID_THEME_MODES:
                value = DEFAULT_THEME_MODE
            return value

        if key == "chapter_download_threads":
            return normalize_chapter_download_threads(value)

        if key == "image_max_dimension":
            return normalize_image_max_dimension(value)

        if key == "image_jpeg_quality":
            return normalize_image_jpeg_quality(value)

        if key == "save_directory":
            if not value:
                value = self._defaults["save_directory"]
            expanded = os.path.expanduser(str(value).strip())
            if not os.path.isabs(expanded):
                expanded = os.path.join(APP_ROOT, expanded)
            return os.path.normpath(expanded)

        return value

    def set(self, key: str, value: Any) -> bool:
        """Установка значения настройки с немедленным сохранением в файл"""
        return self.set_many({key: value})

    def update(self, key: str, value: Any) -> None:
        """Обновление настройки только в памяти (без записи на диск)."""
        if key == "theme_mode" and (not isinstance(value, str) or value not in VALID_THEME_MODES):
            value = DEFAULT_THEME_MODE

        if key == "chapter_download_threads":
            value = normalize_chapter_download_threads(value)

        if key == "image_max_dimension":
            value = normalize_image_max_dimension(value)

        if key == "image_jpeg_quality":
            value = normalize_image_jpeg_quality(value)

        if key == "save_directory" and value:
            norm_value = os.path.normpath(value)
            try:
                rel_path = os.path.relpath(norm_value, APP_ROOT)
                if not rel_path.startswith("..") and not os.path.splitdrive(rel_path)[0]:
                    value = rel_path
                else:
                    value = norm_value
            except ValueError:
                value = norm_value

        self._settings[key] = value

    def set_many(self, values: Dict[str, Any]) -> bool:
        """Пакетное обновление настроек — одна атомарная запись на диск."""
        snapshot = dict(self._settings)
        self.update_many(values)
        if self.save():
            return True
        self._settings = snapshot
        return False

    def update_many(self, values: Dict[str, Any]) -> None:
        """Пакетное обновление настроек в памяти без записи на диск."""
        for key, value in values.items():
            self.update(key, value)

    def get_all(self) -> Dict[str, Any]:
        """Получение всех настроек в виде словаря с разрешенными путями"""
        settings_copy = self._settings.copy()
        if "save_directory" in settings_copy:
            settings_copy["save_directory"] = self.get("save_directory")
        for key in ("image_max_dimension", "image_jpeg_quality"):
            settings_copy[key] = self.get(key)
        return settings_copy

    def snapshot(self, **overrides: Any) -> "DownloadOptions":
        """Создаёт неизменяемый снимок настроек для одной операции загрузки."""
        return DownloadOptions.from_settings(self, **overrides)


@dataclass(frozen=True)
class DownloadOptions:
    """Неизменяемый снимок настроек для одной операции загрузки."""
    cache_chapters: bool
    download_cover: bool
    download_images: bool
    compress_images: bool
    add_translator: bool
    group_by_volumes: bool
    split_by_volumes: bool
    save_in_novel_folder: bool
    chapter_download_threads: int = DEFAULT_CHAPTER_DOWNLOAD_THREADS
    image_max_dimension: int = LEGACY_IMAGE_MAX_DIMENSION
    image_jpeg_quality: int = LEGACY_IMAGE_JPEG_QUALITY

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "chapter_download_threads",
            normalize_chapter_download_threads(self.chapter_download_threads),
        )
        object.__setattr__(
            self, "image_max_dimension", normalize_image_max_dimension(self.image_max_dimension),
        )
        object.__setattr__(
            self, "image_jpeg_quality", normalize_image_jpeg_quality(self.image_jpeg_quality),
        )

    @classmethod
    def from_settings(cls, s: "Settings", **overrides: Any) -> "DownloadOptions":
        """Создаёт снимок из настроек приложения с опциональными переопределениями."""
        values = {f.name: s.get(f.name) for f in _dc_fields(cls)}
        for key, val in overrides.items():
            if key in values:
                values[key] = val
        return cls(**values)


settings = Settings()
