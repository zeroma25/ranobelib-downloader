"""
Управление сохранением и восстановлением геометрии и настроек главного окна.
"""

from typing import TYPE_CHECKING, Any
from PyQt6.QtCore import QSettings

if TYPE_CHECKING:
    from .window import MainWindow


def _safe_get(obj: Any, attr: str, default: Any = None) -> Any:
    """Безопасное получение атрибута из объекта без падения на QObject RuntimeError."""
    if obj is None:
        return default
    obj_dict = getattr(obj, "__dict__", None)
    if isinstance(obj_dict, dict) and attr in obj_dict:
        return obj_dict[attr]
    try:
        return getattr(obj, attr, default)
    except RuntimeError:
        return default


class SettingsPersistence:
    """Контроллер загрузки и сохранения геометрии, состояния тулбаров и сплиттеров."""

    @staticmethod
    def load_settings(window: "MainWindow", settings: QSettings) -> None:
        """Загрузка геометрии и сохраненных состояний компонентов окна."""
        if settings.contains("geometry"):
            window.restoreGeometry(settings.value("geometry"))
        if settings.contains("state"):
            window.restoreState(settings.value("state"))

        url_input = _safe_get(window, "url_input")
        if settings.contains("last_url") and url_input:
            url_input.setText(settings.value("last_url"))

        chapters_widget = _safe_get(window, "chapters_widget")
        if chapters_widget:
            if hasattr(chapters_widget, "settings_widget"):
                chapters_widget.settings_widget._load_settings()
            if hasattr(chapters_widget, "splitter") and settings.contains("splitter_state"):
                splitter_state = settings.value("splitter_state")
                if splitter_state:
                    chapters_widget.splitter.restoreState(splitter_state)
                    sizes = chapters_widget.splitter.sizes()
                    if len(sizes) >= 2 and sizes[1] < 200:
                        chapters_widget.splitter.setSizes([625, 260])

    @staticmethod
    def save_settings(window: "MainWindow", settings: QSettings) -> None:
        """Сохранение геометрии, состояния и последнего введенного URL."""
        settings.setValue("geometry", window.saveGeometry())
        settings.setValue("state", window.saveState())
        url_input = _safe_get(window, "url_input")
        if url_input:
            settings.setValue("last_url", url_input.text())

        chapters_widget = _safe_get(window, "chapters_widget")
        if chapters_widget and hasattr(chapters_widget, "splitter"):
            settings.setValue("splitter_state", chapters_widget.splitter.saveState())

    @staticmethod
    def apply_toolbar_layout_margins(window: "MainWindow") -> None:
        """Гарантирует нулевые отступы макета главного тулбара для точного выравнивания по сетке."""
        main_toolbar = _safe_get(window, "main_toolbar")
        if main_toolbar and main_toolbar.layout():
            main_toolbar.layout().setContentsMargins(0, 0, 0, 0)
            main_toolbar.layout().setSpacing(0)
        if hasattr(window, "_sync_layers_order"):
            window._sync_layers_order()
