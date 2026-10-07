"""
Главное окно приложения RanobeLIB.
"""

import logging
from collections import OrderedDict
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QEvent, QSettings, QSize, Qt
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
from ..auth_manager import AuthManager
from ..chapters_widget import ChaptersWidget
from ..download_dialog import DownloadDialog
from ..novel_info_drawer import NovelInfoDrawer
from ..resources import SVG_NOVEL_INFO, get_svg_icon
from ..theme import ensure_theme_initialized, get_theme_manager
from ..utils import show_error_message
from ..widgets import PANEL_BAR_HEIGHT, ElidedLabel, UrlLineEdit
from .novel_loader import NovelLoaderController
from .settings_persistence import SettingsPersistence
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


def _resolve_qfiledialog():
    """Разрешает класс QFileDialog с поддержкой моков patch('src.gui.main_window.QFileDialog')."""
    import sys
    shim = sys.modules.get("src.gui.main_window")
    if shim is not None and hasattr(shim, "QFileDialog"):
        return shim.QFileDialog
    return QFileDialog


def _resolve_download_dialog():
    """Разрешает класс DownloadDialog с поддержкой моков patch('src.gui.main_window.DownloadDialog')."""
    import sys
    shim = sys.modules.get("src.gui.main_window")
    if shim is not None and hasattr(shim, "DownloadDialog"):
        return shim.DownloadDialog
    return DownloadDialog


def _resolve_show_error_message():
    """Разрешает функцию show_error_message с поддержкой моков в src.gui.main_window."""
    import sys
    shim = sys.modules.get("src.gui.main_window")
    if shim is not None and hasattr(shim, "show_error_message"):
        return shim.show_error_message
    return show_error_message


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
        self.about_button: Optional[QPushButton] = None
        self._cover_thumb_cache: "OrderedDict[str, str]" = OrderedDict()
        self._MAX_CACHED_THUMBS = 50
        self._initial_layout_done = False
        self._close_requested = False
        self.novel_info_worker = None

        self._novel_loader = NovelLoaderController(self)
        self._settings_persistence = SettingsPersistence()
        self._theme_controller = ThemeController()

        self.setWindowTitle(f"RanobeLIB Downloader v{__version__}")
        self.setMinimumSize(700, 620)

        self.statusbar = QStatusBar()
        self.setStatusBar(self.statusbar)
        self.statusbar.showMessage("Готов к работе")

        ensure_theme_initialized()
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

        self._setup_ui()
        self._setup_connections()

        self.resize(900, 620)
        self.settings = QSettings("RanobeLIB", "Downloader")
        self._load_settings()

        if self.auth_button:
            self.auth_manager.auth_changed.connect(self._on_auth_changed)
            self.auth_manager.status_message.connect(self.statusbar.showMessage)

    @property
    def novel_loader(self) -> NovelLoaderController:
        """Контроллер загрузки новеллы (ленивая инициализация для совместимости с моками в тестах)."""
        if "_novel_loader" not in self.__dict__:
            self._novel_loader = NovelLoaderController(self)
        return self._novel_loader

    @novel_loader.setter
    def novel_loader(self, value: NovelLoaderController) -> None:
        self._novel_loader = value

    @property
    def settings_persistence(self) -> SettingsPersistence:
        """Контроллер сохранения настроек."""
        if "_settings_persistence" not in self.__dict__:
            self._settings_persistence = SettingsPersistence()
        return self._settings_persistence

    @settings_persistence.setter
    def settings_persistence(self, value: SettingsPersistence) -> None:
        self._settings_persistence = value

    @property
    def theme_controller(self) -> ThemeController:
        """Контроллер переключения тем оформления."""
        if "_theme_controller" not in self.__dict__:
            self._theme_controller = ThemeController()
        return self._theme_controller

    @theme_controller.setter
    def theme_controller(self, value: ThemeController) -> None:
        self._theme_controller = value

    def _on_theme_changed(self, user_mode: str, effective_theme: str, tokens: Any) -> None:
        """Реакция на изменение темы оформления."""
        auth_button = _safe_get(self, "auth_button")
        auth_manager = _safe_get(self, "auth_manager")
        if auth_button and auth_manager and not auth_manager.is_authenticated():
            url_input = _safe_get(self, "url_input")
            button_height = url_input.height() if url_input else 30
            auth_manager.configure_auth_button(auth_button, button_height)
        self._update_theme_button_state(user_mode)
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
            theme_button = _safe_get(self, "theme_button")
            if theme_button:
                theme_button.setFixedSize(button_height, button_height)
            auth_button = _safe_get(self, "auth_button")
            auth_manager = _safe_get(self, "auth_manager")
            if auth_button and auth_manager:
                auth_manager.configure_auth_button(auth_button, button_height)
            about_button = _safe_get(self, "about_button")
            if about_button:
                about_button.setFixedSize(button_height, button_height)
            info_button = _safe_get(self, "info_button")
            if info_button:
                info_button.setFixedSize(button_height, button_height)
            self._initial_layout_done = True

    def resizeEvent(self, event):
        """Гарантирует корректный порядок наложения слоев при изменении размера окна."""
        super().resizeEvent(event)
        self._sync_layers_order()

    def changeEvent(self, event):
        """Обработка системных событий окна (например, сворачивание и восстановление)."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._sync_layers_order()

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

        self.theme_button = QPushButton()
        self.theme_button.setObjectName("themeButton")
        self.theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.theme_button.setIconSize(QSize(18, 18))
        self.theme_button.setFixedSize(32, 32)
        address_layout.addWidget(self.theme_button)

        self.auth_button = QPushButton("Вход")
        self.auth_button.setObjectName("authButton")
        self.auth_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auth_button.setToolTip("Авторизация на сайте RanobeLIB")
        address_layout.addWidget(self.auth_button)

        self.about_button = QPushButton("?")
        self.about_button.setObjectName("aboutButton")
        self.about_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.about_button.setToolTip("О программе")
        font = self.about_button.font()
        font.setBold(True)
        self.about_button.setFont(font)
        address_layout.addWidget(self.about_button)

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
        self.info_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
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
            "Вставьте ссылку на новеллу и нажмите Enter для загрузки",
            elide_mode=Qt.TextElideMode.ElideRight,
        )
        self.novel_title_label.setObjectName("novelTitleLabel")
        font = self.novel_title_label.font()
        font.setPointSize(11)
        font.setBold(True)
        self.novel_title_label.setFont(font)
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
        if hasattr(self, "theme_button") and self.theme_button:
            self.theme_button.clicked.connect(self._cycle_theme_mode)
            self._update_theme_button_state()
        if self.auth_button:
            self.auth_button.clicked.connect(self._show_auth_menu)
        if self.about_button:
            self.about_button.clicked.connect(self._show_about)
        if self.info_button:
            self.info_button.clicked.connect(self._toggle_novel_info_drawer)
        self.chapters_widget.settings_widget.download_button.clicked.connect(self._start_download)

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
            theme_button=_safe_get(self, "theme_button"),
            statusbar=_safe_get(self, "statusbar"),
        )

    def _update_theme_button_state(self, mode: Optional[str] = None) -> None:
        """Обновляет иконку, подсказку и доступное имя кнопки темы."""
        self.theme_controller.update_theme_button_state(
            _safe_get(self, "theme_button"),
            mode=mode,
        )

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
        settings = _safe_get(self, "settings")
        if settings is not None:
            self.settings_persistence.load_settings(self, settings)

    def _save_settings(self):
        """Сохранение настроек приложения"""
        settings = _safe_get(self, "settings")
        if settings is not None:
            self.settings_persistence.save_settings(self, settings)

    def _show_auth_menu(self):
        """Показ меню авторизации."""
        auth_button = _safe_get(self, "auth_button")
        auth_manager = _safe_get(self, "auth_manager")
        if auth_button and auth_manager:
            auth_manager.show_auth_menu(auth_button)

    def _on_auth_changed(self):
        """Обработчик изменения состояния авторизации"""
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
        QMessageBox.about(
            self,
            "О программе",
            f"<h3>RanobeLIB Downloader v{__version__}</h3>"
            "<p>Программа для скачивания новелл с сайта RanobeLIB.</p>"
            "<p><a href='https://github.com/zeroma25/ranobelib-downloader'>GitHub</a></p>",
        )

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
            qfiledialog_cls = _resolve_qfiledialog()
            selected_dir = qfiledialog_cls.getExistingDirectory(self, "Выберите каталог для сохранения")
            if not selected_dir:
                return
            if not settings_widget.set_save_directory(selected_dir):
                show_error_fn = _resolve_show_error_message()
                show_error_fn(self, "Ошибка", "Не удалось подготовить выбранный каталог для сохранения")
                return
            save_dir = settings_widget.get_save_directory()

        options = settings_widget.get_options()
        download_dialog_cls = _resolve_download_dialog()

        download_dialog = download_dialog_cls(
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
            parent=self,
        )
        download_dialog.exec()
        if hasattr(chapters_widget, "refresh_cached_chapters"):
            chapters_widget.refresh_cached_chapters()

    def closeEvent(self, event):
        """Обработка закрытия приложения"""
        if _safe_get(self, "novel_info_worker") is not None:
            self._close_requested = True
            self._cancel_novel_loading()
            event.ignore()
            return

        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except Exception:
            pass

        auth_manager = _safe_get(self, "auth_manager")
        if auth_manager:
            worker = getattr(auth_manager, "token_validate_worker", None)
            if worker and worker.isRunning():
                worker.wait(1000)

        chapters_widget = _safe_get(self, "chapters_widget")
        if chapters_widget:
            if hasattr(chapters_widget, "cancel_cache_workers"):
                chapters_widget.cancel_cache_workers()
            if hasattr(chapters_widget, "settings_widget"):
                chapters_widget.settings_widget.flush_pending_settings()
        self._save_settings()
        cache = _safe_get(self, "cache")
        if cache:
            cache.close()
        super().closeEvent(event)
