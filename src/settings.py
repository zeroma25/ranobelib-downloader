"""
Модуль для управления настройками приложения
"""

import json
import os
from dataclasses import dataclass, fields as _dc_fields
from typing import Any, Dict, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    pass

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_DATA_DIR = os.path.join(APP_ROOT, "data")
os.makedirs(USER_DATA_DIR, exist_ok=True)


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
        try:
            if os.path.exists(self._settings_file):
                with open(self._settings_file, "r", encoding="utf-8") as f:
                    self._settings = json.load(f)
            else:
                self._settings = self._defaults.copy()
        except Exception as e:
            print(f"⚠️ Ошибка при загрузке настроек: {e}")
            self._settings = self._defaults.copy()

    def save(self) -> None:
        """Сохранение настроек в файл"""
        try:
            with open(self._settings_file, "w", encoding="utf-8") as f:
                json.dump(self._settings, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"⚠️ Ошибка при сохранении настроек: {e}")

    def get(self, key: str, default: Any = None) -> Any:
        """Получение значения настройки"""
        value = self._settings.get(key, default if default is not None else self._defaults.get(key))

        if key == "save_directory":
            if not value:
                value = self._defaults.get(key)

            if not os.path.isabs(value):
                return os.path.abspath(os.path.join(APP_ROOT, value))
            else:
                return os.path.normpath(value)

        return value

    def set(self, key: str, value: Any) -> None:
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
        self.save()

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
    cache_chapters: bool = True
    download_cover: bool = True
    download_images: bool = True
    compress_images: bool = True
    add_translator: bool = False
    group_by_volumes: bool = True

    @classmethod
    def from_settings(cls, s: Settings, **overrides: Any) -> "DownloadOptions":
        """Создаёт снимок из настроек приложения с опциональными переопределениями."""
        values = {f.name: s.get(f.name, f.default) for f in _dc_fields(cls)}
        for key, val in overrides.items():
            if key in values:
                values[key] = val
        return cls(**values)


settings = Settings()