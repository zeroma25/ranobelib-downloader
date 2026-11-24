"""
Единый модуль управления темами приложения.
"""

import logging
import os
import re
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Dict, List, Optional, Union

from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPalette
from PyQt6.QtWidgets import QApplication, QPushButton, QToolButton, QWidget

from .gui_state import get_gui_state

logger = logging.getLogger(__name__)


class ThemeMode(str, Enum):
    """Режимы темы оформления, выбираемые пользователем."""
    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


VALID_THEME_MODES = {mode.value for mode in ThemeMode}
DEFAULT_THEME_MODE = ThemeMode.SYSTEM.value


@dataclass(frozen=True)
class ThemeTokens:
    """Неизменяемый набор семантических дизайн-токенов."""
    mode: str

    # Поверхности (Surface Hierarchy)
    surface_canvas: str   # Корневой холст MainWindow, статус-бар, скроллбары
    surface_content: str  # Листы контента: тулбар, инфо-бар, фильтры, дерево, панели, карточки
    surface_control: str  # Вторичные кнопки и контролы (QPushButton, QToolButton)
    surface_inset: str    # Углубленные поля ввода (QLineEdit, QComboBox, чекбоксы)
    surface_float: str    # Всплывающие слои: меню, дропдауны, попапы, оверлеи (+ тень)
    surface_alt: str      # Чередующиеся строки деревьев и списков
    surface_hover: str    # Фон элементов при наведении
    surface_pressed: str  # Фон элементов при нажатии
    surface_disabled: str # Фон недоступных элементов

    # Текст и контраст
    text_primary: str     # Основной текст
    text_secondary: str   # Вторичный текст
    text_muted: str       # Приглушенный / вспомогательный текст
    text_disabled: str    # Текст отключенных элементов
    text_bright: str      # Яркий текст предупреждений / акцентов
    text_inverse: str     # Инверсный текст (на темном / цветном фоне)

    # Границы
    border_subtle: str    # Тонкие разделители и границы листов
    border_card: str      # Границы карточек и блоков
    border_control: str   # Границы кнопок и полей ввода
    border_hover: str     # Границы при наведении
    border_focus: str     # Границы активного фокуса
    border_disabled: str  # Границы отключенных элементов

    # Акцентные цвета
    accent: str           # Основной фирменный цвет действий
    accent_hover: str     # Акцент при наведении
    accent_pressed: str   # Акцент при нажатии

    # Выделение
    selection: str        # Фон выделения в списках и таблицах
    selection_text: str   # Текст выделенных элементов

    # Семантические статусы
    success: str          # Успех (текст и маркеры)
    success_hover: str    # Успех при наведении
    on_success: str       # Контрастный текст на фоне кнопки успеха
    btn_success_bg: str   # Фон кнопки успеха
    btn_success_hover: str# Фон кнопки успеха при наведении
    success_bg: str       # Фон карточки успеха
    success_border: str   # Рамка карточки успеха
    warning: str          # Предупреждение
    warning_bg: str       # Фон карточки предупреждения/отмены
    warning_border: str   # Рамка карточки предупреждения/отмены
    error: str            # Ошибка (текст и маркеры)
    error_hover: str      # Ошибка при наведении
    on_error: str         # Контрастный текст на фоне кнопки ошибки
    btn_error_bg: str     # Фон кнопки ошибки
    btn_error_hover: str  # Фон кнопки ошибки при наведении
    error_bg: str         # Фон карточки ошибки
    error_border: str     # Рамка карточки ошибки
    danger_hover_bg: str  # Фон опасных действий при наведении (очистка кэша)
    danger_pressed_bg: str# Фон опасных действий при нажатии

    # Всплывающие подсказки и меню
    tooltip_bg: str       # Фон тултипов
    tooltip_text: str     # Текст тултипов
    tooltip_border: str   # Рамка тултипов
    menu_border: str      # Рамка меню
    menu_item_hover: str  # Фон пункта меню при наведении

    # Компоненты чипов и фильтров
    chip_bg: str
    chip_border: str
    chip_hover_bg: str
    chip_active_bg: str
    chip_active_border: str
    chip_active_hover_bg: str
    branch_chip_active_bg: str   # Фон включенного чипа ветки перевода
    branch_chip_inactive_bg: str # Фон отключенного чипа ветки перевода
    chip_btn_active_hover: str   # Фон кнопки меню чипа при наведении (активный чип)
    chip_btn_inactive_hover: str # Фон кнопки меню чипа при наведении (неактивный чип)
    drawer_chip_bg: str          # Фон чипов жанров и тегов
    drawer_chip_border: str      # Рамка чипов жанров и тегов
    drawer_age_chip_bg: str      # Фон чипа возрастного ограничения

    # Верхняя панель заголовка (шапка)
    header_bg: str        # Фон панели инструментов
    header_btn_hover: str # Фон подложки кнопок шапки при наведении

    # Кастомный скроллбар
    scrollbar_handle: str         # Ползунок и стрелки в состоянии покоя
    scrollbar_handle_pressed: str # Ползунок и стрелки при нажатии
    scrollbar_track_bg: str       # Фон трека в развернутом виде

    @property
    def is_dark(self) -> bool:
        """Возвращает True, если набор токенов относится к тёмной теме."""
        return self.mode == "dark"

    def to_dict(self) -> Dict[str, str]:
        """Возвращает словарь всех токенов."""
        return asdict(self)


DARK_TOKENS = ThemeTokens(
    mode="dark",
    # Поверхности
    surface_canvas="#0a0a0a",
    surface_content="#1c1c1c",
    surface_control="#252528",
    surface_inset="#121214",
    surface_float="#303032",
    surface_alt="#202022",
    surface_hover="#414145",
    surface_pressed="#28292d",
    surface_disabled="#282828",
    # Текст
    text_primary="#bfbfbf",
    text_secondary="#a5a5a5",
    text_muted="#888888",
    text_disabled="#707070",
    text_bright="#ff4d4f",
    text_inverse="#ffffff",
    # Границы
    border_subtle="#28292c",
    border_card="#333438",
    border_control="#424348",
    border_hover="#5a5b62",
    border_focus="#1565c0",
    border_disabled="#28292c",
    # Акцент
    accent="#1565c0",
    accent_hover="#165eb0",
    accent_pressed="#1757a0",
    # Выделение
    selection="#314d68",
    selection_text="#ffffff",
    # Статусы
    success="#66bb6a",
    success_hover="#78c37c",
    on_success="#ffffff",
    btn_success_bg="#4baf50",
    btn_success_hover="#4aa14e",
    success_bg="#1d3b29",
    success_border="#327845",
    warning="#fcc419",
    warning_bg="#3d301b",
    warning_border="#876629",
    error="#de7072",
    error_hover="#fca5a5",
    on_error="#ffffff",
    btn_error_bg="#de7072",
    btn_error_hover="#d96668",
    error_bg="#401f24",
    error_border="#9e383f",
    danger_hover_bg="rgba(239, 83, 80, 0.18)",
    danger_pressed_bg="rgba(239, 83, 80, 0.35)",
    # Тултипы и меню
    tooltip_bg="#222225",
    tooltip_text="#e0e0e0",
    tooltip_border="#424348",
    menu_border="#38393e",
    menu_item_hover="#37373a",
    # Чипы и фильтры
    chip_bg="#252528",
    chip_border="#424348",
    chip_hover_bg="#333438",
    chip_active_bg="#122842",
    chip_active_border="#2062aa",
    chip_active_hover_bg="#152e4d",
    branch_chip_active_bg="#252527",
    branch_chip_inactive_bg="#202021",
    chip_btn_active_hover="#333336",
    chip_btn_inactive_hover="#272729",
    drawer_chip_bg="#242425",
    drawer_chip_border="#414143",
    drawer_age_chip_bg="#2b2323",
    # Шапка
    header_bg="#252527",
    header_btn_hover="#444445",
    # Кастомный скроллбар
    scrollbar_handle="#959595",
    scrollbar_handle_pressed="#787878",
    scrollbar_track_bg="#171717",
)


LIGHT_TOKENS = ThemeTokens(
    mode="light",
    # Поверхности
    surface_canvas="#f2f2f3",
    surface_content="#ffffff",
    surface_control="#f4f5f7",
    surface_inset="#ffffff",
    surface_float="#ffffff",
    surface_alt="#f7f8fa",
    surface_hover="#eeeef0",
    surface_pressed="#d8dce2",
    surface_disabled="#efefef",
    # Текст
    text_primary="#212529",
    text_secondary="#4b4f56",
    text_muted="#65676b",
    text_disabled="#90949c",
    text_bright="#d32f2f",
    text_inverse="#ffffff",
    # Границы
    border_subtle="#e1e4e8",
    border_card="#d6dae0",
    border_control="#ccd0d5",
    border_hover="#bec3c9",
    border_focus="#2196f3",
    border_disabled="#dde0e5",
    # Акцент
    accent="#2196f3",
    accent_hover="#37a0f4",
    accent_pressed="#4dabf5",
    # Выделение
    selection="#dbe7f6",
    selection_text="#1c1e21",
    # Статусы
    success="#1e6b24",
    success_hover="#16511b",
    on_success="#ffffff",
    btn_success_bg="#3cce7b",
    btn_success_hover="#4fd388",
    success_bg="#daf2df",
    success_border="#6ec283",
    warning="#e67e22",
    warning_bg="#fdebc4",
    warning_border="#e8b251",
    error="#f44336",
    error_hover="#8e1616",
    on_error="#ffffff",
    btn_error_bg="#f44336",
    btn_error_hover="#f5574c",
    error_bg="#fddcdc",
    error_border="#e87b7b",
    danger_hover_bg="rgba(211, 47, 47, 0.12)",
    danger_pressed_bg="rgba(211, 47, 47, 0.25)",
    # Тултипы и меню
    tooltip_bg="#ffffff",
    tooltip_text="#1c1e21",
    tooltip_border="#cbd0d8",
    menu_border="#d2d6dd",
    menu_item_hover="#f8f8f8",
    # Чипы и фильтры
    chip_bg="#f4f5f7",
    chip_border="#d6dae0",
    chip_hover_bg="#e8ebf0",
    chip_active_bg="#dcebff",
    chip_active_border="#70a5e8",
    chip_active_hover_bg="#cae1fc",
    branch_chip_active_bg="#ffffff",
    branch_chip_inactive_bg="#ffffff",
    chip_btn_active_hover="#ebebeb",
    chip_btn_inactive_hover="#f5f5f5",
    drawer_chip_bg="#f9f9f9",
    drawer_chip_border="#e5e5e5",
    drawer_age_chip_bg="#fef0ef",
    # Шапка
    header_bg="#e0f2ff",
    header_btn_hover="#bae0fd",
    # Кастомный скроллбар
    scrollbar_handle="#858585",
    scrollbar_handle_pressed="#6b6b6b",
    scrollbar_track_bg="#f0f0f0",
)


def build_palette(tokens: ThemeTokens) -> QPalette:
    """Построение QPalette для стилей Qt Fusion на основе токенов."""
    palette = QPalette()

    window_color = QColor(tokens.surface_canvas)
    text_color = QColor(tokens.text_primary)
    disabled_color = QColor(tokens.text_disabled)
    highlight_color = QColor(tokens.selection)
    highlight_text_color = QColor(tokens.selection_text)
    base_color = QColor(tokens.surface_inset)
    alt_base_color = QColor(tokens.surface_alt)
    button_color = QColor(tokens.surface_control)
    tooltip_bg = QColor(tokens.tooltip_bg)
    tooltip_text = QColor(tokens.tooltip_text)
    link_color = QColor(tokens.accent)

    palette.setColor(QPalette.ColorRole.Window, window_color)
    palette.setColor(QPalette.ColorRole.WindowText, text_color)
    palette.setColor(QPalette.ColorRole.Base, base_color)
    palette.setColor(QPalette.ColorRole.AlternateBase, alt_base_color)
    palette.setColor(QPalette.ColorRole.ToolTipBase, tooltip_bg)
    palette.setColor(QPalette.ColorRole.ToolTipText, tooltip_text)
    palette.setColor(QPalette.ColorRole.Text, text_color)
    palette.setColor(QPalette.ColorRole.Button, button_color)
    palette.setColor(QPalette.ColorRole.ButtonText, text_color)
    palette.setColor(QPalette.ColorRole.BrightText, QColor(tokens.text_bright))
    palette.setColor(QPalette.ColorRole.Link, link_color)
    palette.setColor(QPalette.ColorRole.Highlight, highlight_color)
    palette.setColor(QPalette.ColorRole.HighlightedText, highlight_text_color)

    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_color)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_color)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_color)

    return palette


_ORIGINAL_SYSTEM_PALETTE: Optional[QPalette] = None


def _capture_initial_palette(app: Optional[QGuiApplication] = None) -> None:
    """Сохраняет исходную палитру ОС до применения кастомных тем приложения."""
    global _ORIGINAL_SYSTEM_PALETTE
    if _ORIGINAL_SYSTEM_PALETTE is None:
        if app is None:
            app = QGuiApplication.instance()
        if app is not None:
            try:
                pal = app.palette()
                if pal is not None:
                    _ORIGINAL_SYSTEM_PALETTE = QPalette(pal)
            except Exception:
                pass


def detect_system_color_scheme() -> str:
    """Определяет системную цветовую схему ('dark' или 'light')."""
    app = QGuiApplication.instance()
    if app is not None:
        try:
            hints = app.styleHints()
            if hints is not None and hasattr(hints, "colorScheme"):
                scheme = hints.colorScheme()
                if scheme == Qt.ColorScheme.Dark:
                    return "dark"
                elif scheme == Qt.ColorScheme.Light:
                    return "light"
        except Exception:
            pass

    if _ORIGINAL_SYSTEM_PALETTE is not None:
        try:
            win_color = _ORIGINAL_SYSTEM_PALETTE.color(QPalette.ColorRole.Window)
            if win_color.isValid():
                return "dark" if win_color.lightness() < 128 else "light"
        except Exception:
            pass
    elif app is not None:
        try:
            _capture_initial_palette(app)
            if _ORIGINAL_SYSTEM_PALETTE is not None:
                win_color = _ORIGINAL_SYSTEM_PALETTE.color(QPalette.ColorRole.Window)
                if win_color.isValid():
                    return "dark" if win_color.lightness() < 128 else "light"
        except Exception:
            pass

    return "dark"


_QSS_TEMPLATE_CACHE: Optional[str] = None
_RENDERED_QSS_CACHE: Dict[ThemeTokens, str] = {}


def _load_qss_template() -> str:
    """Загрузка сырого шаблона стилей из style.css."""
    global _QSS_TEMPLATE_CACHE
    if _QSS_TEMPLATE_CACHE is None:
        style_path = os.path.join(os.path.dirname(__file__), "styles", "style.css")
        if os.path.exists(style_path):
            with open(style_path, "r", encoding="utf-8") as f:
                _QSS_TEMPLATE_CACHE = f.read()
        else:
            logger.error("Файл стилей style.css не найден по пути: %s", style_path)
            _QSS_TEMPLATE_CACHE = ""
    return _QSS_TEMPLATE_CACHE


def get_rendered_stylesheet(tokens: Union[ThemeTokens, str]) -> str:
    """Рендерит QSS подставляя токены в шаблон style.css."""
    if isinstance(tokens, str):
        tokens = DARK_TOKENS if tokens == "dark" else LIGHT_TOKENS

    if tokens in _RENDERED_QSS_CACHE:
        return _RENDERED_QSS_CACHE[tokens]

    template = _load_qss_template()
    if not template:
        return ""

    token_dict = asdict(tokens)
    uppercase_dict = {k.upper(): v for k, v in token_dict.items()}
    unresolved: List[str] = []


    def replace_placeholder(match: re.Match) -> str:
        key = match.group(1).upper()
        if key in uppercase_dict:
            return uppercase_dict[key]
        unresolved.append(match.group(1))
        return match.group(0)

    rendered = re.sub(r"\{\{([A-Za-z0-9_]+)\}\}", replace_placeholder, template)
    if unresolved:
        logger.warning("Неизвестные плейсхолдеры токенов в шаблоне CSS: %s", unresolved)
        raise ValueError(f"Шаблон CSS содержит неизвестные токены: {unresolved}")

    _RENDERED_QSS_CACHE[tokens] = rendered
    return rendered


class ThemeApplicationFilter(QObject):
    """Отслеживание системной темы и клавиатурного фокуса приложения."""

    def __init__(self, manager: "ThemeManager") -> None:
        super().__init__()
        self._manager = manager
        self._tab_pending = False

    def _set_keyboard_focus(self, widget: QWidget, visible: bool) -> None:
        from .utils import set_widget_property

        owners = [widget]
        parent = widget.parentWidget()
        while parent is not None:
            if parent.focusProxy() in owners:
                owners.append(parent)
            parent = parent.parentWidget()
        for owner in owners:
            if visible or owner.property("keyboard_focus") == "true":
                set_widget_property(owner, "keyboard_focus", visible)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event is not None:
            event_type = event.type()
            if event_type in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
                self._tab_pending = event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not (
                    event.modifiers() & (
                        Qt.KeyboardModifier.ControlModifier
                        | Qt.KeyboardModifier.AltModifier
                        | Qt.KeyboardModifier.MetaModifier
                    )
                )
                if self._tab_pending:
                    focused = QApplication.focusWidget()
                    if focused is not None:
                        self._set_keyboard_focus(focused, True)
            elif event_type == QEvent.Type.KeyRelease:
                self._tab_pending = False
            elif event_type in (
                QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseButtonRelease,
                QEvent.Type.MouseButtonDblClick,
                QEvent.Type.Wheel,
            ):
                self._tab_pending = False
                focused = QApplication.focusWidget()
                if focused is not None:
                    self._set_keyboard_focus(focused, False)
            elif isinstance(watched, QWidget):
                if event_type == QEvent.Type.FocusIn and watched.hasFocus():
                    visible = self._tab_pending and event.reason() in (
                        Qt.FocusReason.TabFocusReason,
                        Qt.FocusReason.BacktabFocusReason,
                    )
                    self._tab_pending = False
                    self._set_keyboard_focus(watched, visible)
                elif event_type == QEvent.Type.FocusOut:
                    self._set_keyboard_focus(watched, False)

            if event.type() == QEvent.Type.Polish and watched is not None:
                if watched.metaObject().className() == "QTipLabel":
                    if not (watched.windowFlags() & Qt.WindowType.NoDropShadowWindowHint):
                        watched.setWindowFlags(
                            watched.windowFlags() | Qt.WindowType.NoDropShadowWindowHint
                        )
                if isinstance(watched, (QPushButton, QToolButton)):
                    watched.setCursor(Qt.CursorShape.PointingHandCursor)

            if (
                not self._manager._applying
                and self._manager._user_mode == ThemeMode.SYSTEM
            ):
                app = QApplication.instance()
                if watched is app and event.type() in (
                    QEvent.Type.ApplicationPaletteChange,
                    QEvent.Type.PaletteChange,
                ):
                    self._manager._on_system_scheme_changed()
        return False


class ThemeManager(QObject):
    """Центральный менеджер темы оформления приложения."""

    theme_changed = pyqtSignal(str, str, object)  # (user_mode, effective_theme, tokens)

    @classmethod
    def instance(cls) -> "ThemeManager":
        """Синглтон ThemeManager."""
        return get_theme_manager()

    def __init__(self) -> None:
        super().__init__()
        self._user_mode: str = ThemeMode.SYSTEM
        self._effective_theme: str = "dark"
        self._current_tokens: ThemeTokens = DARK_TOKENS
        self._applying: bool = False
        self._system_listener_installed: bool = False
        self._initialized: bool = False
        self._base_style_applied: bool = False
        self._app_event_filter: Optional[ThemeApplicationFilter] = None

    @property
    def is_initialized(self) -> bool:
        """Флаг, была ли тема инициализирована хотя бы один раз."""
        return self._initialized

    @property
    def user_mode(self) -> str:
        return self._user_mode

    @property
    def effective_theme(self) -> str:
        return self._effective_theme

    @property
    def current_tokens(self) -> ThemeTokens:
        return self._current_tokens

    def set_theme_mode(self, mode: str) -> bool:
        """Устанавливает и применяет режим темы."""
        return self.apply_theme(mode=mode)

    def _ensure_system_listeners(self, app: QApplication) -> None:
        if self._system_listener_installed:
            return
        self._system_listener_installed = True
        try:
            hints = app.styleHints()
            if hints is not None and hasattr(hints, "colorSchemeChanged"):
                hints.colorSchemeChanged.connect(self._on_system_scheme_changed)
        except Exception as e:
            logger.debug("Не удалось подключить colorSchemeChanged: %s", e)

        try:
            self._app_event_filter = ThemeApplicationFilter(self)
            app.installEventFilter(self._app_event_filter)
        except Exception as e:
            logger.debug("Не удалось установить ThemeApplicationFilter: %s", e)


    def _on_system_scheme_changed(self, *args) -> None:
        if self._applying or self._user_mode != ThemeMode.SYSTEM:
            return
        new_scheme = detect_system_color_scheme()
        if new_scheme != self._effective_theme:
            self.apply_theme(mode=ThemeMode.SYSTEM)

    def apply_theme(
        self,
        app: Optional[QApplication] = None,
        mode: Optional[str] = None,
    ) -> bool:
        """Применяет тему оформления ко всему приложению."""
        if self._applying:
            return False

        if app is None:
            app = QApplication.instance()
            if app is None:
                return False

        _capture_initial_palette(app)
        self._ensure_system_listeners(app)

        if mode is not None:
            new_user_mode = mode if isinstance(mode, str) and mode in VALID_THEME_MODES else DEFAULT_THEME_MODE
        else:
            new_user_mode = self._user_mode

        if new_user_mode == ThemeMode.SYSTEM:
            effective = detect_system_color_scheme()
        elif new_user_mode == ThemeMode.LIGHT:
            effective = "light"
        else:
            effective = "dark"

        tokens = LIGHT_TOKENS if effective == "light" else DARK_TOKENS

        mode_changed = (new_user_mode != self._user_mode)
        effective_changed = (effective != self._effective_theme or tokens != self._current_tokens)

        if self._initialized and not mode_changed and not effective_changed:
            return True

        if self._initialized and mode_changed and not effective_changed:
            self._applying = True
            try:
                self._user_mode = new_user_mode
                self.theme_changed.emit(self._user_mode, effective, tokens)
                return True
            finally:
                self._applying = False

        self._applying = True
        try:
            palette = build_palette(tokens)
            try:
                stylesheet = get_rendered_stylesheet(tokens)
            except Exception as e:
                logger.error("Не удалось подготовить стили темы: %s", e)
                return False

            old_palette = app.palette()
            old_stylesheet = app.styleSheet()

            from .resources import clear_resources_cache
            clear_resources_cache()

            if not self._base_style_applied:
                app.setStyle("Fusion")
                self._base_style_applied = True

            try:
                app.setPalette(palette)
                app.setStyleSheet(stylesheet)
            except Exception as e:
                logger.error("Ошибка при установке палитры/QSS: %s", e)
                try:
                    app.setPalette(old_palette)
                    app.setStyleSheet(old_stylesheet)
                except Exception as rb_err:
                    logger.warning("Не удалось полностью восстановить предыдущее оформление: %s", rb_err)
                return False

            self._user_mode = new_user_mode
            self._effective_theme = effective
            self._current_tokens = tokens
            self._initialized = True

            self.theme_changed.emit(self._user_mode, effective, tokens)

            from .utils import repolish
            for widget in app.topLevelWidgets():
                try:
                    repolish(widget)
                    for child in widget.findChildren(QWidget):
                        try:
                            repolish(child)
                        except Exception as child_err:
                            logger.debug("Ошибка при repolish дочернего виджета %s: %s", child, child_err)
                except Exception as widget_err:
                    logger.warning("Ошибка при repolish окна %s: %s", widget, widget_err)

            return True
        finally:
            self._applying = False


_THEME_MANAGER: Optional[ThemeManager] = None


def get_theme_manager() -> ThemeManager:
    """Получение глобального менеджера темы."""
    global _THEME_MANAGER
    if _THEME_MANAGER is not None:
        try:
            _THEME_MANAGER.objectName()
        except RuntimeError:
            _THEME_MANAGER = None

    if _THEME_MANAGER is None:
        _THEME_MANAGER = ThemeManager()
    return _THEME_MANAGER


def get_current_tokens() -> ThemeTokens:
    """Получение актуального набора токенов оформления."""
    return get_theme_manager().current_tokens


get_theme_tokens = get_current_tokens


def get_theme_mode() -> str:
    """Получение выбранного режима ('system', 'light', 'dark')."""
    return get_theme_manager().user_mode


def set_theme_mode(mode: str) -> bool:
    """Установка и применение режима темы."""
    return get_theme_manager().apply_theme(mode=mode)


def init_theme(app: QApplication, mode: Optional[str] = None) -> bool:
    """Инициализация темы при запуске приложения."""
    if mode is None:
        saved_mode = get_gui_state().get_section("appearance").get("theme_mode")
        mode = saved_mode if isinstance(saved_mode, str) and saved_mode in VALID_THEME_MODES else DEFAULT_THEME_MODE
    return get_theme_manager().apply_theme(app=app, mode=mode)


def ensure_theme_initialized(app: Optional[QApplication] = None) -> bool:
    """Гарантирует инициализацию темы (для тестов и автономных точек входа)."""
    if app is None:
        app = QApplication.instance()
    if app is None:
        return False
    manager = get_theme_manager()
    if not manager.is_initialized:
        return init_theme(app)
    return True
