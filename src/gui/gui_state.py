"""
Хранилище геометрии окон и настроек интерфейса.
"""

import base64
import binascii
import copy
import json
import logging
import math
import os
import tempfile
from importlib import import_module
from typing import Any, Dict, Optional, TYPE_CHECKING

from PyQt6.QtCore import QByteArray, Qt

settings_module = import_module("..settings", __package__)

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QWidget

logger = logging.getLogger(__name__)


def encode_qt_state(value: QByteArray) -> str:
    return base64.b64encode(bytes(value)).decode("ascii")


def decode_qt_state(value: Any) -> Optional[QByteArray]:
    if not isinstance(value, str) or not value:
        return None
    try:
        return QByteArray(base64.b64decode(value, validate=True))
    except (ValueError, binascii.Error):
        return None


def _parse_finite_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Числовое значение в состоянии GUI должно быть конечным")
    return number


class GuiState:
    """Общее состояние в GUI-потоке, сохраняемое отдельно от параметров скачивания."""

    def __init__(self, state_file: Optional[str] = None):
        self.path = os.path.abspath(state_file or os.path.join(settings_module.USER_DATA_DIR, "gui_state.json"))
        self._state: Dict[str, Any] = {}
        self._dirty = False
        try:
            with open(self.path, "r", encoding="utf-8") as stream:
                loaded = json.load(stream, parse_float=_parse_finite_number, parse_constant=_parse_finite_number)
            if isinstance(loaded, dict):
                self._state = copy.deepcopy(loaded)
            else:
                logger.warning("Файл состояния GUI должен содержать объект JSON")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError):
            logger.warning("Не удалось прочитать состояние GUI", exc_info=True)

    def get_section(self, name: str) -> Dict[str, Any]:
        section = self._state.get(name)
        if not isinstance(section, dict):
            return {}
        try:
            return copy.deepcopy(section)
        except RecursionError:
            logger.warning("Секция состояния GUI слишком глубоко вложена: %s", name)
            return {}

    def update_section(self, name: str, values: Dict[str, Any]) -> None:
        section = self.get_section(name)
        section.update(values)
        if section != self._state.get(name):
            self._state[name] = copy.deepcopy(section)
            self._dirty = True

    def restore_geometry(self, widget: "QWidget", section: str) -> bool:
        geometry = decode_qt_state(self.get_section(section).get("geometry"))
        if geometry is None or not widget.restoreGeometry(geometry):
            return False
        widget.setWindowState(widget.windowState() & ~Qt.WindowState.WindowMinimized)
        return True

    def remember_geometry(self, widget: "QWidget", section: str) -> None:
        self.update_section(section, {"geometry": encode_qt_state(widget.saveGeometry())})

    def save(self) -> bool:
        """Заменяет файл только после успешной полной записи в UTF-8."""
        if not self._dirty:
            return True
        tmp_path = None
        try:
            directory = os.path.dirname(self.path)
            os.makedirs(directory, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(dir=directory, prefix="gui_state_", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(self._state, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_path, self.path)
            self._dirty = False
            return True
        except (OSError, TypeError, ValueError, RecursionError):
            logger.warning("Не удалось сохранить состояние GUI", exc_info=True)
            return False
        finally:
            if tmp_path is not None and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    logger.debug("Не удалось удалить временный файл состояния GUI", exc_info=True)


_gui_state: Optional[GuiState] = None


def get_gui_state() -> GuiState:
    """Все окна используют общий снимок состояния; импорт не затрагивает хранилище."""
    global _gui_state
    path = os.path.abspath(os.path.join(settings_module.USER_DATA_DIR, "gui_state.json"))
    if _gui_state is None or _gui_state.path != path:
        _gui_state = GuiState(path)
    return _gui_state
