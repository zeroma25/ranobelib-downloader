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


def normalize_chapter_download_threads(value: Any) -> int:
    """Ограничивает число потоков загрузки глав диапазоном 1-4."""
    if not isinstance(value, int) or isinstance(value, bool):
        return DEFAULT_CHAPTER_DOWNLOAD_THREADS
    return max(1, min(MAX_CHAPTER_DOWNLOAD_THREADS, value))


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
            "add_translator": False,
            "group_by_volumes": True,
            "split_by_volumes": False,
            "save_in_novel_folder": False,
            "save_directory": "downloads",
            "selected_formats": ["EPUB"],
            "theme_mode": DEFAULT_THEME_MODE,
            "show_branch_checkboxes": True,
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
                    if "theme_mode" in loaded and (
                        not isinstance(loaded["theme_mode"], str)
                        or loaded["theme_mode"] not in VALID_THEME_MODES
                    ):
                        self._settings["theme_mode"] = DEFAULT_THEME_MODE
                    if "show_branch_checkboxes" in loaded:
                        self._settings["show_branch_checkboxes"] = self._normalize_branch_checkboxes(
                            loaded["show_branch_checkboxes"]
                        )
                    if "chapter_download_threads" in loaded:
                        self._settings["chapter_download_threads"] = normalize_chapter_download_threads(
                            loaded["chapter_download_threads"]
                        )
        except Exception as e:
            print(f"⚠️ Ошибка при загрузке настроек: {e}")

    @staticmethod
    def _normalize_branch_checkboxes(value: Any) -> bool:
        """Нормализует значение видимости чекбоксов веток (строгий bool, fallback True)."""
        return value if isinstance(value, bool) else True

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

        if key == "show_branch_checkboxes":
            return self._normalize_branch_checkboxes(value)

        if key == "chapter_download_threads":
            return normalize_chapter_download_threads(value)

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

        if key == "show_branch_checkboxes":
            value = self._normalize_branch_checkboxes(value)

        if key == "chapter_download_threads":
            value = normalize_chapter_download_threads(value)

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

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "chapter_download_threads",
            normalize_chapter_download_threads(self.chapter_download_threads),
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
