"""
Главное окно приложения RanobeLIB.
"""

import logging
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Union
from urllib.parse import quote

from PyQt6.QtCore import QEvent, QSize, QTimer, Qt
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStatusBar,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ... import __version__
from ...api import RanobeLibAPI
from ...auth import RanobeLibAuth
from ...cache import ChapterCache
from ...img import ImageHandler
from ...parser import RanobeLibParser
from ...settings import settings as app_settings
from ..auth_manager import AuthManager
from ..chapters import ChaptersWidget
from ..download import DownloadDialog
from ..gui_state import get_gui_state
from ..novel_info_drawer import NovelInfoDrawer
from ..preview_dialog import PreviewDialog
from ..resources import SVG_HISTORY, SVG_MENU, SVG_NOVEL_INFO, get_svg_icon
from ..theme import ensure_theme_initialized, get_theme_manager
from ..tree.covers import CoverPreviewDialog
from ..utils import (
    ask_confirmation,
    set_widget_property,
    show_error_message,
    show_warning_message,
)
from ..widgets import PANEL_BAR_HEIGHT, ElidedLabel, UrlLineEdit
from .header_menu import HeaderMenu
from .novel_loader import NovelLoaderController
from .recent_novels_menu import RecentNovelsMenu
from .settings_persistence import SettingsPersistence
from .shutdown import ShutdownController
from .theme_controller import ThemeController

logger = logging.getLogger(__name__)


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


class MainWindow(QMainWindow):
    """Главное окно приложения"""

    def __init__(self):
        super().__init__()

        self.api = RanobeLibAPI()
        self.auth = RanobeLibAuth(self.api)
        self.parser = RanobeLibParser(self.api)
        self.cache = ChapterCache()
        self.image_handler = ImageHandler(self.api, self.cache)
        self.api.set_token_refresh_callback(self.auth.refresh_token)
        self.auth_manager = AuthManager(self.api, self.auth, self)

        self.novel_info: Optional[Dict[str, Any]] = None
        self.chapters_data: List[Dict[str, Any]] = []
        self.main_toolbar: Optional[QToolBar] = None
        self.url_input: Optional[UrlLineEdit] = None
        self.load_button: Optional[QToolButton] = None
        self.auth_button: Optional[QPushButton] = None
        self.novel_info_bar: Optional[QFrame] = None
        self.novel_title_label: Optional[QLabel] = None
        self.novel_subtitle_label: Optional[QLabel] = None
        self.novel_titles_layout: Optional[QVBoxLayout] = None
        self.info_button: Optional[QPushButton] = None
        self.novel_info_drawer: Optional[NovelInfoDrawer] = None
        self._current_thumb_b64: Optional[str] = None
        self.menu_button: Optional[QPushButton] = None
        self._header_menu: Optional[HeaderMenu] = None
        self.recent_novels_button: Optional[QPushButton] = None
        self._recent_novels_menu: Optional[RecentNovelsMenu] = None
        self._cover_thumb_cache: "OrderedDict[str, str]" = OrderedDict()
        self._MAX_CACHED_THUMBS = 50
        self._initial_layout_done = False
        self._close_requested = False
        self.novel_info_worker = None
        self._active_download_dialogs: set[DownloadDialog] = set()
        self.gui_state = get_gui_state()
        self._gui_state_loaded = False
        self._gui_state_timer = QTimer(self)
        self._gui_state_timer.setSingleShot(True)
        self._gui_state_timer.setInterval(500)
        self._gui_state_timer.timeout.connect(self._save_settings)

        self._novel_loader = NovelLoaderController(self)
        self._settings_persistence = SettingsPersistence()
        self._theme_controller = ThemeController()

        self.setWindowTitle(f"RanobeLIB Downloader v{__version__}")
        self.setMinimumSize(700, 620)

        self.statusbar = QStatusBar()
        self.setStatusBar(self.statusbar)
        self.statusbar.showMessage(
            "Определение адреса API..." if not self.auth_manager.is_api_ready()
            else "Проверка сохранённой сессии..." if self.auth_manager.is_restoring_session()
            else "Готов к работе"
        )

        ensure_theme_initialized()
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

        self._setup_ui()
        self._setup_connections()
        self._shutdown = ShutdownController(self)

        self.resize(900, 620)
        self._load_settings()

        self.auth_manager.auth_worker_finished.connect(self._retry_close_after_auth)

        if self.auth_button:
            self.auth_manager.auth_changed.connect(self._on_auth_changed)
            self.auth_manager.status_message.connect(self.statusbar.showMessage)
            self.auth_manager.configure_auth_button(self.auth_button, self.url_input.height())

    @property
    def novel_loader(self) -> NovelLoaderController:
        """Контроллер загрузки новеллы."""
        if "_novel_loader" not in self.__dict__:
            self._novel_loader = NovelLoaderController(self)
        return self._novel_loader

    @property
    def settings_persistence(self) -> SettingsPersistence:
        """Контроллер сохранения настроек."""
        if "_settings_persistence" not in self.__dict__:
            self._settings_persistence = SettingsPersistence()
        return self._settings_persistence

    @property
    def theme_controller(self) -> ThemeController:
        """Контроллер переключения тем оформления."""
        if "_theme_controller" not in self.__dict__:
            self._theme_controller = ThemeController()
        return self._theme_controller

    def _on_theme_changed(self, user_mode: str, effective_theme: str, tokens: Any) -> None:
        """Реакция на изменение темы оформления."""
        if _safe_get(self, "_close_requested", False):
            return
        auth_button = _safe_get(self, "auth_button")
        auth_manager = _safe_get(self, "auth_manager")
        if auth_button and auth_manager and not auth_manager.is_authenticated():
            url_input = _safe_get(self, "url_input")
            button_height = url_input.height() if url_input else 30
            auth_manager.configure_auth_button(auth_button, button_height)
        header_menu = _safe_get(self, "_header_menu")
        if header_menu:
            header_menu.refresh_theme(user_mode)
        menu_button = _safe_get(self, "menu_button")
        if menu_button:
            menu_button.setIcon(get_svg_icon(SVG_MENU))
        recent_novels_button = _safe_get(self, "recent_novels_button")
        if recent_novels_button:
            recent_novels_button.setIcon(get_svg_icon(SVG_HISTORY))
        info_button = _safe_get(self, "info_button")
        if info_button:
            info_button.setIcon(get_svg_icon(SVG_NOVEL_INFO))
        novel_info_drawer = _safe_get(self, "novel_info_drawer")
        if novel_info_drawer:
            novel_info_drawer.update_theme()

    def _sync_layers_order(self) -> None:
        """Синхронизирует порядок наложения слоев интерфейса."""
        main_toolbar = _safe_get(self, "main_toolbar")
        central = None
        try:
            central = self.centralWidget()
        except RuntimeError:
            pass
        if central and main_toolbar:
            central.stackUnder(main_toolbar)
            main_toolbar.raise_()
        novel_info_drawer = _safe_get(self, "novel_info_drawer")
        if novel_info_drawer and hasattr(novel_info_drawer, "isVisible") and novel_info_drawer.isVisible():
            novel_info_drawer.ensure_active()

    def _apply_toolbar_layout_margins(self) -> None:
        """Гарантирует нулевые отступы макета главного тулбара для точного выравнивания по сетке."""
        self.settings_persistence.apply_toolbar_layout_margins(self)

    def hideEvent(self, event: Any) -> None:
        """Снятие глобальных фильтров дочерних оверлеев при скрытии окна."""
        super().hideEvent(event)
        header_menu = _safe_get(self, "_header_menu")
        if header_menu:
            header_menu.close()
        recent_novels_menu = _safe_get(self, "_recent_novels_menu")
        if recent_novels_menu:
            recent_novels_menu.close()
        novel_info_drawer = _safe_get(self, "novel_info_drawer")
        if novel_info_drawer and hasattr(novel_info_drawer, "deactivate_filter"):
            novel_info_drawer.deactivate_filter()

    def showEvent(self, event):
        """Перехват события первого отображения окна для настройки кнопок и слоев."""
        super().showEvent(event)
        self._sync_layers_order()
        if not getattr(self, "_initial_layout_done", False):
            self._apply_toolbar_layout_margins()
            url_input = _safe_get(self, "url_input")
            button_height = url_input.height() if url_input else 32
            auth_button = _safe_get(self, "auth_button")
            auth_manager = _safe_get(self, "auth_manager")
            if auth_button and auth_manager:
                auth_manager.configure_auth_button(auth_button, button_height)
            menu_button = _safe_get(self, "menu_button")
            if menu_button:
                menu_button.setFixedSize(button_height, button_height)
            recent_novels_button = _safe_get(self, "recent_novels_button")
            if recent_novels_button:
                recent_novels_button.setFixedSize(button_height, button_height)
            info_button = _safe_get(self, "info_button")
            if info_button:
                info_button.setFixedSize(button_height, button_height)
            self._initial_layout_done = True

    def resizeEvent(self, event):
        """Гарантирует корректный порядок наложения слоев при изменении размера окна."""
        super().resizeEvent(event)
        self._sync_layers_order()
        self._schedule_gui_state_save()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._schedule_gui_state_save()

    def changeEvent(self, event):
        """Обработка системных событий окна (например, сворачивание и восстановление)."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._sync_layers_order()
            self._schedule_gui_state_save()

    def createPopupMenu(self):
        """Отключает контекстное меню скрытия тулбаров и панелей."""
        return None

    def _setup_ui(self):
        """Настройка пользовательского интерфейса"""
        central_widget = QWidget()
        central_widget.setObjectName("centralWidget")
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(8, 6, 8, 6)
        main_layout.setSpacing(6)

        self.main_toolbar = QToolBar()
        self.main_toolbar.setObjectName("mainToolBar")
        self.main_toolbar.setMovable(False)
        self.main_toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.main_toolbar.setIconSize(QSize(16, 16))
        self.addToolBar(self.main_toolbar)

        self._toolbar_shadow = QGraphicsDropShadowEffect(self.main_toolbar)
        self._toolbar_shadow.setBlurRadius(8)
        self._toolbar_shadow.setOffset(0, 2)
        self._toolbar_shadow.setColor(QColor(0, 0, 0, 40))
        self.main_toolbar.setGraphicsEffect(self._toolbar_shadow)

        address_layout = QHBoxLayout()
        address_layout.setContentsMargins(8, 6, 8, 6)
        address_layout.setSpacing(6)

        self.url_input = UrlLineEdit()
        self.load_button = self.url_input.load_button
        address_layout.addWidget(self.url_input)

        self.recent_novels_button = QPushButton()
        self.recent_novels_button.setObjectName("recentNovelsButton")
        self.recent_novels_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_novels_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.recent_novels_button.setIcon(get_svg_icon(SVG_HISTORY))
        self.recent_novels_button.setIconSize(QSize(18, 18))
        self.recent_novels_button.setFixedSize(32, 32)
        self.recent_novels_button.setToolTip("История новелл")
        self.recent_novels_button.setAccessibleName("История недавно открытых новелл")
        address_layout.addWidget(self.recent_novels_button)
        self._recent_novels_menu = RecentNovelsMenu(self.recent_novels_button, app_settings, self)

        self.auth_button = QPushButton("Вход")
        self.auth_button.setObjectName("authButton")
        self.auth_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auth_button.setToolTip("Авторизация на сайте RanobeLIB")
        address_layout.addWidget(self.auth_button)

        self.menu_button = QPushButton()
        self.menu_button.setObjectName("menuButton")
        self.menu_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.menu_button.setIcon(get_svg_icon(SVG_MENU))
        self.menu_button.setIconSize(QSize(18, 18))
        self.menu_button.setFixedSize(32, 32)
        self.menu_button.setToolTip("Меню")
        self.menu_button.setAccessibleName("Меню приложения")
        address_layout.addWidget(self.menu_button)
        self._header_menu = HeaderMenu(self.menu_button, self)

        address_widget = QWidget()
        address_widget.setObjectName("addressWidget")
        address_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        address_widget.setLayout(address_layout)
        self.main_toolbar.addWidget(address_widget)

        self.novel_info_bar = QFrame()
        self.novel_info_bar.setObjectName("novelInfoBar")
        self.novel_info_bar.setFixedHeight(PANEL_BAR_HEIGHT)
        novel_info_layout = QHBoxLayout(self.novel_info_bar)
        novel_info_layout.setContentsMargins(0, 0, 0, 0)
        novel_info_layout.setSpacing(6)
        novel_info_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.info_button = QPushButton()
        self.info_button.setObjectName("novelInfoButton")
        self.info_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.info_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.info_button.setIcon(get_svg_icon(SVG_NOVEL_INFO))
        self.info_button.setIconSize(QSize(18, 18))
        self.info_button.setFixedSize(32, 32)
        self.info_button.setToolTip("Информация о новелле")
        self.info_button.setAccessibleName("Информация о новелле")
        self.info_button.setVisible(False)
        novel_info_layout.addWidget(self.info_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.novel_titles_layout = QVBoxLayout()
        self.novel_titles_layout.setContentsMargins(0, 0, 0, 0)
        self.novel_titles_layout.setSpacing(1)
        self.novel_titles_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.novel_title_label = ElidedLabel(
            "Новелла не загружена",
            elide_mode=Qt.TextElideMode.ElideRight,
        )
        self.novel_title_label.setObjectName("novelTitleLabel")
        font = self.novel_title_label.font()
        font.setPointSize(11)
        font.setBold(True)
        self.novel_title_label.setFont(font)
        set_widget_property(self.novel_title_label, "state", "placeholder")
        self.novel_titles_layout.addWidget(self.novel_title_label)

        self.novel_subtitle_label = ElidedLabel(
            "",
            elide_mode=Qt.TextElideMode.ElideRight,
        )
        self.novel_subtitle_label.setObjectName("novelSubtitleLabel")
        sub_font = self.novel_subtitle_label.font()
        sub_font.setPointSize(9)
        sub_font.setBold(False)
        self.novel_subtitle_label.setFont(sub_font)
        self.novel_subtitle_label.setVisible(False)
        self.novel_titles_layout.addWidget(self.novel_subtitle_label)

        novel_info_layout.addLayout(self.novel_titles_layout, 1)

        main_layout.addWidget(self.novel_info_bar, 0)

        self.chapters_widget = ChaptersWidget(self.cache)
        main_layout.addWidget(self.chapters_widget, 1)

        self.novel_info_drawer = NovelInfoDrawer(self, parser=self.parser)

        self._apply_toolbar_layout_margins()

    def _setup_connections(self):
        """Настройка сигналов и слотов"""
        self.url_input.returnPressed.connect(self._on_url_return_pressed)
        if self.load_button:
            self.load_button.clicked.connect(self._on_load_button_clicked)
        if self.auth_button:
            self.auth_button.clicked.connect(self._show_auth_menu)
        if self.recent_novels_button:
            self.recent_novels_button.clicked.connect(self._show_recent_novels_menu)
        if self._recent_novels_menu:
            self._recent_novels_menu.novel_selected.connect(self._open_recent_novel)
            self._recent_novels_menu.clear_requested.connect(self._clear_recent_novels)
            self._recent_novels_menu.entries_changed.connect(self._on_recent_entries_changed)
        if hasattr(self.chapters_widget, "novel_selected"):
            self.chapters_widget.novel_selected.connect(self._open_recent_novel)
        if hasattr(self.chapters_widget, "retry_requested"):
            self.chapters_widget.retry_requested.connect(self._on_retry_requested)
        if self.menu_button:
            self.menu_button.clicked.connect(self._show_header_menu)
        if self._header_menu:
            self._header_menu.theme_action.triggered.connect(self._cycle_theme_mode)
            self._header_menu.about_action.triggered.connect(self._show_about)
        if self.info_button:
            self.info_button.clicked.connect(self._toggle_novel_info_drawer)
        self.chapters_widget.settings_widget.download_button.clicked.connect(self._start_download)
        self.chapters_widget.focus_chain_changed.connect(self._apply_tab_order)
        self.chapters_widget.splitter.state_changed.connect(self._schedule_gui_state_save)
        self._on_recent_entries_changed()
        self._apply_tab_order()

    def _apply_tab_order(self) -> None:
        chain = [
            self.url_input, self.load_button, self.recent_novels_button,
            self.auth_button, self.menu_button, self.info_button,
            *self.chapters_widget.get_focus_chain(),
        ]
        chain = [widget for widget in chain if widget is not None]
        for first, second in zip(chain, chain[1:]):
            if first.window() == second.window():
                QWidget.setTabOrder(first, second)

    def _toggle_novel_info_drawer(self) -> None:
        """Переключает отображение боковой всплывающей панели с информацией о новелле."""
        novel_info_drawer = _safe_get(self, "novel_info_drawer")
        novel_info = _safe_get(self, "novel_info")
        if not novel_info_drawer or not novel_info:
            return
        if novel_info_drawer.is_open:
            novel_info_drawer.close_drawer(animated=True)
        else:
            thumb_b64 = _safe_get(self, "_current_thumb_b64")
            cover_cache = _safe_get(self, "_cover_thumb_cache")
            if not thumb_b64 and novel_info and cover_cache is not None:
                cover_dict = novel_info.get("cover", {}) or {}
                cover_url = cover_dict.get("default") or cover_dict.get("thumbnail")
                if cover_url:
                    thumb_b64 = cover_cache.get(cover_url)
            novel_info_drawer.set_novel_data(
                novel_info,
                _safe_get(self, "chapters_data", []),
                thumb_b64,
            )
            novel_info_drawer.open_drawer(animated=True)

    def _cycle_theme_mode(self) -> None:
        """Циклическое переключение темы оформления: system -> light -> dark -> system."""
        self.theme_controller.cycle_theme_mode(
            parent_widget=self,
            statusbar=_safe_get(self, "statusbar"),
        )
        header_menu = _safe_get(self, "_header_menu")
        if header_menu:
            header_menu.refresh_theme()

    def _show_header_menu(self) -> None:
        """Показ меню темы и информации о приложении."""
        if _safe_get(self, "_close_requested", False):
            return
        recent_novels_menu = _safe_get(self, "_recent_novels_menu")
        if recent_novels_menu:
            recent_novels_menu.close()
        header_menu = _safe_get(self, "_header_menu")
        if header_menu:
            header_menu.show_menu()

    def _show_recent_novels_menu(self) -> None:
        if _safe_get(self, "_close_requested", False):
            return
        menu = _safe_get(self, "_recent_novels_menu")
        if menu:
            header_menu = _safe_get(self, "_header_menu")
            if header_menu:
                header_menu.close()
            url_input = _safe_get(self, "url_input")
            menu.set_loading(
                _safe_get(self, "novel_info_worker") is not None
                or (url_input is not None and getattr(url_input, "state", "idle") != "idle")
            )
            menu.show_menu()

    def _open_recent_novel(self, slug_url: str) -> None:
        if _safe_get(self, "_close_requested", False):
            return
        if not self.auth_manager.ensure_api_ready():
            return
        url_input = _safe_get(self, "url_input")
        if (
            url_input is None
            or _safe_get(self, "novel_info_worker") is not None
            or getattr(url_input, "state", "idle") != "idle"
        ):
            return
        api = _safe_get(self, "api")
        if api is not None:
            url_input.setText(f"{api.site_url.rstrip('/')}/ru/book/{quote(slug_url, safe='-_%')}")
            self._load_novel()

    def _clear_recent_novels(self) -> None:
        if _safe_get(self, "_close_requested", False):
            return
        menu = _safe_get(self, "_recent_novels_menu")
        if menu is None or not menu.entries:
            return
        confirmed = ask_confirmation(
            self,
            "Очистить историю",
            "Удалить историю недавно открытых новелл?\nКэш и скачанные файлы останутся без изменений.",
        )
        if not confirmed or _safe_get(self, "_close_requested", False):
            return
        if not menu.clear_history():
            show_warning_message(
                self, "История не очищена",
                "Не удалось сохранить изменения на диск. История не очищена.",
            )
        else:
            self.statusbar.showMessage("История очищена", 3000)

    def _on_recent_entries_changed(self) -> None:
        """Синхронизация последних новелл с карточкой глав."""
        menu = _safe_get(self, "_recent_novels_menu")
        chapters_widget = _safe_get(self, "chapters_widget")
        if menu and chapters_widget and hasattr(chapters_widget, "set_recent_novels"):
            chapters_widget.set_recent_novels(menu.entries[:3])

    def _on_retry_requested(self) -> None:
        """Повтор неудачной попытки загрузки новеллы."""
        self.novel_loader.retry_last_failed_load()

    def _on_url_return_pressed(self):
        """Обработка нажатия Enter в поле ввода URL."""
        url_input = _safe_get(self, "url_input")
        if url_input and getattr(url_input, "state", "idle") != "idle":
            return
        if _safe_get(self, "novel_info_worker") is not None:
            return
        self._load_novel()

    def _on_load_button_clicked(self):
        """Обработка клика по встроенной кнопке поля URL."""
        if _safe_get(self, "novel_info_worker") is not None:
            self._cancel_novel_loading()
        else:
            self._load_novel()

    def restoreState(self, state, version: int = 0) -> bool:
        """Переопределение restoreState для сохранения контракта отступов тулбара."""
        result = super().restoreState(state, version)
        self._apply_toolbar_layout_margins()
        return result

    def _load_settings(self):
        """Загрузка настроек приложения"""
        gui_state = _safe_get(self, "gui_state")
        if gui_state is not None:
            self.settings_persistence.load_settings(self, gui_state)
            self._gui_state_loaded = True

    def _schedule_gui_state_save(self) -> None:
        if not _safe_get(self, "_gui_state_loaded", False) or _safe_get(self, "_close_requested", False):
            return
        timer = _safe_get(self, "_gui_state_timer")
        if timer is not None and not self.isMinimized():
            timer.start()

    def _save_settings(self):
        """Сохранение настроек приложения"""
        timer = _safe_get(self, "_gui_state_timer")
        if timer is not None:
            timer.stop()
        gui_state = _safe_get(self, "gui_state")
        if gui_state is not None:
            self.settings_persistence.save_settings(self, gui_state)

    def _show_auth_menu(self):
        """Показ меню авторизации."""
        if _safe_get(self, "_close_requested", False):
            return
        auth_button = _safe_get(self, "auth_button")
        auth_manager = _safe_get(self, "auth_manager")
        if auth_button and auth_manager:
            auth_manager.show_auth_menu(auth_button)

    def _on_auth_changed(self):
        """Обработчик изменения состояния авторизации"""
        if _safe_get(self, "_close_requested", False):
            return
        auth_button = _safe_get(self, "auth_button")
        auth_manager = _safe_get(self, "auth_manager")
        if auth_button and auth_manager:
            auth_button.setIcon(QIcon())
            auth_button.setText("")
            url_input = _safe_get(self, "url_input")
            height = url_input.height() if url_input else 32
            auth_manager.configure_auth_button(auth_button, height)

    def _show_about(self):
        """Показ информации о программе"""
        dialog = QMessageBox(self)
        dialog.setWindowTitle("О программе")
        dialog.setTextFormat(Qt.TextFormat.RichText)
        dialog.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        dialog.setText(
            f"<h3>RanobeLIB Downloader v{__version__}</h3>"
            "<p>Программа для скачивания новелл с сайта RanobeLIB.</p>"
            "<p><a href='https://github.com/zeroma25/ranobelib-downloader'>GitHub</a></p>",
        )
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok)
        dialog.setIconPixmap(self.windowIcon().pixmap(64, 64))
        dialog.button(QMessageBox.StandardButton.Ok).setFocus(Qt.FocusReason.OtherFocusReason)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _cancel_novel_loading(self):
        """Запрос отмены загрузки информации о новелле."""
        self.novel_loader.cancel_novel_loading()

    def _load_novel(self):
        """Загрузка информации о новелле по URL"""
        self.novel_loader.load_novel()

    def _on_novel_info_cancelled(self, worker=None):
        """Обработчик отмены загрузки информации о новелле."""
        self.novel_loader.on_novel_info_cancelled(worker=worker)

    def _on_novel_info_worker_finished(self, worker=None):
        """Очистка состояния после завершения потока загрузки новеллы."""
        self.novel_loader.on_novel_info_worker_finished(worker=worker)

    def _on_novel_info_loaded(self, novel_info, chapters_data, thumb_b64, worker=None):
        """Обработчик успешной загрузки информации о новелле"""
        self.novel_loader.on_novel_info_loaded(
            novel_info, chapters_data, thumb_b64, worker=worker
        )

    def _on_novel_info_error(self, error_message, worker=None):
        """Обработчик ошибки при загрузке информации о новелле"""
        self.novel_loader.on_novel_info_error(error_message, worker=worker)

    def _start_download(self):
        """Начало процесса загрузки выбранных глав"""
        if _safe_get(self, "_close_requested", False):
            return
        if _safe_get(self, "novel_info_worker") is not None:
            return
        if not self.auth_manager.ensure_api_ready():
            return
        novel_info = _safe_get(self, "novel_info")
        chapters_data = _safe_get(self, "chapters_data")
        if not novel_info or not chapters_data:
            return

        chapters_widget = _safe_get(self, "chapters_widget")
        if not chapters_widget:
            return

        selected_chapters = chapters_widget.get_selected_chapters()
        if not selected_chapters:
            return

        settings_widget = _safe_get(chapters_widget, "settings_widget")
        if not settings_widget:
            return

        selected_formats = settings_widget.get_selected_formats()
        options = settings_widget.get_options()

        if not selected_formats and not options.get("cache_chapters", False):
            return

        save_dir = settings_widget.get_save_directory()
        if not save_dir:
            selected_dir = QFileDialog.getExistingDirectory(self, "Выберите папку сохранения")
            if not selected_dir or _safe_get(self, "_close_requested", False):
                return
            if not settings_widget.set_save_directory(selected_dir):
                show_error_message(self, "Ошибка", "Не удалось подготовить выбранный каталог для сохранения")
                return
            save_dir = settings_widget.get_save_directory()

        options = settings_widget.get_options()

        if _safe_get(self, "_close_requested", False):
            return
        download_dialog = DownloadDialog(
            novel_info,
            selected_chapters,
            selected_formats,
            _safe_get(self, "api"),
            _safe_get(self, "parser"),
            _safe_get(self, "image_handler"),
            save_dir,
            options,
            _safe_get(self, "cache"),
            all_chapters=chapters_data,
            cover_source=chapters_widget.get_cover_source(),
            parent=self,
        )
        self._active_download_dialogs.add(download_dialog)
        download_dialog.destroyed.connect(
            lambda *_: self._active_download_dialogs.discard(download_dialog)
        )
        download_dialog.exec()
        if not _safe_get(self, "_close_requested", False) and hasattr(chapters_widget, "refresh_cached_chapters"):
            chapters_widget.refresh_cached_chapters()

    def closeEvent(self, event):
        """Обработка закрытия приложения без блокировки GUI-потока."""
        self._get_shutdown_controller().handle_close_event(event)

    def _get_shutdown_controller(self) -> ShutdownController:
        """Ленивое создание контроллера для частично инициализированных окон."""
        try:
            controller = getattr(self, "_shutdown", None)
        except RuntimeError:
            controller = None
        if controller is None:
            controller = ShutdownController(self)
            try:
                self._shutdown = controller
            except RuntimeError:
                pass
        return controller

    def preview_dialogs(self) -> List[Union[PreviewDialog, CoverPreviewDialog]]:
        """Все принадлежащие окну предпросмотры, включая скрытые."""
        try:
            return list(self.findChildren(PreviewDialog)) + list(self.findChildren(CoverPreviewDialog))
        except RuntimeError:
            return []

    def download_dialogs(self) -> List[DownloadDialog]:
        """Все принадлежащие окну скачивания, включая скрытые диалоги."""
        try:
            return list(self.findChildren(DownloadDialog))
        except RuntimeError:
            return []

    def _retry_close_after_auth(self):
        """Повторное закрытие окна после завершения фонового потока авторизации."""
        if _safe_get(self, "_close_requested", False):
            self.close()
