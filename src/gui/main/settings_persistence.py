"""
Управление сохранением и восстановлением геометрии и настроек главного окна.
"""

from typing import TYPE_CHECKING, Any

from ..gui_state import GuiState, decode_qt_state, encode_qt_state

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
    def load_settings(window: "MainWindow", gui_state: GuiState) -> None:
        """Загрузка геометрии и сохраненных состояний компонентов окна."""
        gui_state.restore_geometry(window, "main_window")
        main_state = gui_state.get_section("main_window")
        toolbar_state = decode_qt_state(main_state.get("state"))
        if toolbar_state is not None:
            window.restoreState(toolbar_state)

        chapters_widget = _safe_get(window, "chapters_widget")
        if chapters_widget:
            if hasattr(chapters_widget, "settings_widget"):
                chapters_widget.settings_widget._load_settings()
            chapters_widget.splitter.restore_panel_state(main_state)

    @staticmethod
    def save_settings(window: "MainWindow", gui_state: GuiState) -> None:
        """Сохранение геометрии, состояния тулбаров и правой панели."""
        gui_state.remember_geometry(window, "main_window")
        values = {"state": encode_qt_state(window.saveState())}

        chapters_widget = _safe_get(window, "chapters_widget")
        if chapters_widget and hasattr(chapters_widget, "splitter"):
            values.update(chapters_widget.splitter.panel_state())
        gui_state.update_section("main_window", values)
        gui_state.save()

    @staticmethod
    def apply_toolbar_layout_margins(window: "MainWindow") -> None:
        """Гарантирует нулевые отступы макета главного тулбара для точного выравнивания по сетке."""
        main_toolbar = _safe_get(window, "main_toolbar")
        if main_toolbar and main_toolbar.layout():
            main_toolbar.layout().setContentsMargins(0, 0, 0, 0)
            main_toolbar.layout().setSpacing(0)
        if hasattr(window, "_sync_layers_order"):
            window._sync_layers_order()
