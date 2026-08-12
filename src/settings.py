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


class Settings:
    """Класс для управления настройками приложения"""

    def __init__(self, settings_file: Optional[str] = None):
        if settings_file is None:
            self._settings_file = os.path.join(USER_DATA_DIR, "settings.json")
        else:
            self._settings_file = settings_file

        self._settings: Dict[str, Any] = {}
        self._defaults: Dict[str, Any] = {
            "cache_chapters": True,
            "download_cover": True,
            "download_images": True,
            "compress_images": True,
            "add_translator": False,
            "group_by_volumes": True,
            "save_directory": "downloads",
            "selected_formats": ["EPUB"],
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
        """Получение значения настройки"""
        if key in self._settings:
            value = self._settings[key]
        elif default is not _MISSING:
            value = default
        else:
            value = self._defaults.get(key)

        if key == "save_directory":
            if not value:
                value = self._defaults.get(key)

            if not os.path.isabs(value):
                return os.path.abspath(os.path.join(APP_ROOT, value))
            else:
                return os.path.normpath(value)

        return value

    def set(self, key: str, value: Any) -> bool:
        """Установка значения настройки"""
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
        return self.save()

    def set_many(self, values: Dict[str, Any]) -> bool:
        """Пакетное обновление настроек — одна запись на диск."""
        for key, value in values.items():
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
        return self.save()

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

    @classmethod
    def from_settings(cls, s: "Settings", **overrides: Any) -> "DownloadOptions":
        """Создаёт снимок из настроек приложения с опциональными переопределениями."""
        values = {f.name: s.get(f.name) for f in _dc_fields(cls)}
        for key, val in overrides.items():
            if key in values:
                values[key] = val
        return cls(**values)


settings = Settings()