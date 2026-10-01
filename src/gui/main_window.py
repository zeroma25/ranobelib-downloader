"""
Главное окно приложения RanobeLIB
"""

import base64
import logging
import threading
from typing import Any, Dict, List, Optional
from collections import OrderedDict

from PyQt6.QtCore import QEvent, QSettings, QSize, Qt, QThread, pyqtSignal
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

from .. import __version__
from ..api import OperationCancelledError, RanobeLibAPI
from ..auth import RanobeLibAuth
from ..img import ImageHandler
from ..parser import RanobeLibParser
from ..cache import ChapterCache
from ..novel_service import (
    LicensedContentError,
    NoChaptersError,
    NovelLoadError,
    NovelNotFoundError,
    NovelService,
    get_novel_title_parts,
)
from ..settings import settings
from .auth_manager import AuthManager
from .chapters_widget import ChaptersWidget
from .download_dialog import DownloadDialog
from .novel_info_drawer import NovelInfoDrawer
from .resources import (
    SVG_THEME_SYSTEM,
    SVG_THEME_LIGHT,
    SVG_THEME_DARK,
    SVG_NOVEL_INFO,
    get_svg_icon,
)
from .theme import (
    ensure_theme_initialized,
    get_theme_manager,
    get_theme_mode,
    set_theme_mode,
)
from .utils import set_widget_property, show_error_message, show_warning_message
from .widgets import PANEL_BAR_HEIGHT, ElidedLabel, UrlLineEdit

logger = logging.getLogger(__name__)


class NovelInfoWorker(QThread):
    """Рабочий поток для загрузки информации о новелле"""

    info_loaded = pyqtSignal(dict, list, object)
    error = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(
        self,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        slug: str,
        is_authenticated: bool,
        thumb_cache: dict,
        novel_service: Optional[NovelService] = None,
        cancel_event: Optional[threading.Event] = None,
    ):
        super().__init__()
        self.api = api
        self.parser = parser
        self.slug = slug
        self.is_authenticated = is_authenticated
        self.thumb_cache = thumb_cache
        self.novel_service = novel_service if novel_service is not None else NovelService(api)
        self.cancel_event = cancel_event if cancel_event is not None else threading.Event()

    def cancel(self) -> None:
        """Идемпотентный запрос отмены операции."""
        self.cancel_event.set()

    def is_cancelled(self) -> bool:
        """Проверка, была ли запрошена отмена операции."""
        return self.cancel_event.is_set()

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise OperationCancelledError("Операция отменена")

    def run(self):
        try:
            self._check_cancelled()
            try:
                load_result = self.novel_service.load(self.slug, cancel_event=self.cancel_event)
            except NovelNotFoundError:
                if not self.is_authenticated:
                    raise ValueError(
                        "Ошибка загрузки. Возможно, ссылка некорректна или требуется авторизация."
                    )
                raise ValueError("Ошибка загрузки. Возможно, ссылка некорректна.")
            except LicensedContentError:
                raise ValueError(
                    "Доступ ограничен по требованию Правообладателя или РКН"
                )
            except NoChaptersError:
                raise ValueError("Не удалось загрузить список глав")
            except NovelLoadError as e:
                raise ValueError(f"Ошибка загрузки данных новеллы: {e}")

            self._check_cancelled()

            novel_info = dict(load_result.novel_info)
            chapters_data = list(load_result.chapters)

            thumb_b64 = None
            cover_dict = novel_info.get("cover", {}) or {}
            cover_url = cover_dict.get("default") or cover_dict.get("thumbnail")
            if cover_url:
                thumb_b64 = self.thumb_cache.get(cover_url)
                if thumb_b64 is None:
                    self._check_cancelled()
                    try:
                        response = self.api.session.get(cover_url, timeout=10)
                        self._check_cancelled()
                        response.raise_for_status()
                        self._check_cancelled()
                        thumb_b64 = base64.b64encode(response.content).decode("ascii")
                    except OperationCancelledError:
                        raise
                    except Exception as e:
                        print(f"⚠️ Не удалось загрузить миниатюру обложки: {e}")

            self._check_cancelled()
            self.info_loaded.emit(novel_info, chapters_data, thumb_b64)
        except OperationCancelledError:
            self.cancelled.emit()
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self.api.close_thread_session()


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

    def _on_theme_changed(self, user_mode: str, effective_theme: str, tokens: Any) -> None:
        """Реакция на изменение темы оформления."""
        if self.auth_button and not self.auth_manager.is_authenticated():
            button_height = self.url_input.height() if self.url_input else 30
            self.auth_manager.configure_auth_button(self.auth_button, button_height)
        self._update_theme_button_state(user_mode)
        if self.info_button:
            self.info_button.setIcon(get_svg_icon(SVG_NOVEL_INFO))
        novel_info_drawer = self.__dict__.get("novel_info_drawer")
        if novel_info_drawer:
            novel_info_drawer.update_theme()

    def _sync_layers_order(self) -> None:
        """Синхронизирует порядок наложения слоев интерфейса."""
        if self.centralWidget() and self.main_toolbar:
            self.centralWidget().stackUnder(self.main_toolbar)
            self.main_toolbar.raise_()
        novel_info_drawer = self.__dict__.get("novel_info_drawer")
        if novel_info_drawer and novel_info_drawer.isVisible():
            novel_info_drawer.ensure_active()

    def _apply_toolbar_layout_margins(self) -> None:
        """Гарантирует нулевые отступы макета главного тулбара для точного выравнивания по сетке."""
        if self.main_toolbar and self.main_toolbar.layout():
            self.main_toolbar.layout().setContentsMargins(0, 0, 0, 0)
            self.main_toolbar.layout().setSpacing(0)
        self._sync_layers_order()

    def hideEvent(self, event: Any) -> None:
        """Снятие глобальных фильтров дочерних оверлеев при скрытии окна."""
        super().hideEvent(event)
        novel_info_drawer = self.__dict__.get("novel_info_drawer")
        if novel_info_drawer and hasattr(novel_info_drawer, "deactivate_filter"):
            novel_info_drawer.deactivate_filter()

    def showEvent(self, event):
        """Перехват события первого отображения окна для настройки кнопок и слоев."""
        super().showEvent(event)
        self._sync_layers_order()
        if not self._initial_layout_done:
            self._apply_toolbar_layout_margins()
            button_height = self.url_input.height()
            if self.theme_button:
                self.theme_button.setFixedSize(button_height, button_height)
            if self.auth_button:
                self.auth_manager.configure_auth_button(self.auth_button, button_height)
            if self.about_button:
                self.about_button.setFixedSize(button_height, button_height)
            if self.info_button:
                self.info_button.setFixedSize(button_height, button_height)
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
        if not self.novel_info_drawer or not self.novel_info:
            return
        if self.novel_info_drawer.is_open:
            self.novel_info_drawer.close_drawer(animated=True)
        else:
            thumb_b64 = self._current_thumb_b64
            if not thumb_b64 and self.novel_info:
                cover_dict = self.novel_info.get("cover", {}) or {}
                cover_url = cover_dict.get("default") or cover_dict.get("thumbnail")
                if cover_url:
                    thumb_b64 = self._cover_thumb_cache.get(cover_url)
            self.novel_info_drawer.set_novel_data(
                self.novel_info,
                self.chapters_data,
                thumb_b64,
            )
            self.novel_info_drawer.open_drawer(animated=True)

    def _cycle_theme_mode(self) -> None:
        """Циклическое переключение темы оформления: system -> light -> dark -> system."""
        order = ["system", "light", "dark"]
        curr = get_theme_mode()
        next_idx = (order.index(curr) + 1) % len(order) if curr in order else 0
        next_mode = order[next_idx]

        applied = set_theme_mode(next_mode)
        if not applied:
            logger.warning("Не удалось применить тему оформления: %s", next_mode)
            if hasattr(self, "statusbar") and self.statusbar:
                self.statusbar.showMessage("Не удалось применить тему оформления", 4000)
            self._update_theme_button_state()
            return

        save_ok = False
        try:
            save_ok = settings.set("theme_mode", next_mode)
        except Exception as e:
            logger.error("Ошибка при сохранении настройки theme_mode: %s", e)

        if not save_ok:
            logger.warning("Тема '%s' применена, но не сохранена в настройках", next_mode)
            show_warning_message(
                self,
                "Предупреждение",
                "Тема оформления применена, но настройку не удалось сохранить на диск.",
            )

        self._update_theme_button_state()

    def _update_theme_button_state(self, mode: Optional[str] = None) -> None:
        """Обновляет иконку, подсказку и доступное имя кнопки темы."""
        if not hasattr(self, "theme_button") or not self.theme_button:
            return
        if mode is None:
            mode = get_theme_mode()

        effective = get_theme_manager().effective_theme

        if mode == "light":
            self.theme_button.setIcon(get_svg_icon(SVG_THEME_LIGHT))
            self.theme_button.setToolTip("Тема: Светлая (нажмите для переключения на Тёмную)")
            self.theme_button.setAccessibleName("Тема оформления: Светлая")
        elif mode == "dark":
            self.theme_button.setIcon(get_svg_icon(SVG_THEME_DARK))
            self.theme_button.setToolTip("Тема: Тёмная (нажмите для переключения на Системную)")
            self.theme_button.setAccessibleName("Тема оформления: Тёмная")
        else:
            self.theme_button.setIcon(get_svg_icon(SVG_THEME_SYSTEM))
            eff_desc = "тёмная" if effective == "dark" else "светлая"
            self.theme_button.setToolTip(f"Тема: Системная (сейчас {eff_desc}, нажмите для переключения на Светлую)")
            self.theme_button.setAccessibleName(f"Тема оформления: Системная ({eff_desc})")



    def _on_url_return_pressed(self):
        """Обработка нажатия Enter в поле ввода URL."""
        if self.url_input and self.url_input.state != "idle":
            return
        if self.novel_info_worker is not None:
            return
        self._load_novel()

    def _on_load_button_clicked(self):
        """Обработка клика по встроенной кнопке поля URL."""
        if self.novel_info_worker is not None:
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
        if self.settings.contains("geometry"):
            self.restoreGeometry(self.settings.value("geometry"))
        if self.settings.contains("state"):
            self.restoreState(self.settings.value("state"))
        if self.settings.contains("last_url"):
            self.url_input.setText(self.settings.value("last_url"))

        if hasattr(self, "chapters_widget"):
            if hasattr(self.chapters_widget, "settings_widget"):
                self.chapters_widget.settings_widget._load_settings()
            if hasattr(self.chapters_widget, "splitter") and self.settings.contains("splitter_state"):
                splitter_state = self.settings.value("splitter_state")
                if splitter_state:
                    self.chapters_widget.splitter.restoreState(splitter_state)
                    sizes = self.chapters_widget.splitter.sizes()
                    if len(sizes) >= 2 and sizes[1] < 200:
                        self.chapters_widget.splitter.setSizes([625, 260])

    def _save_settings(self):
        """Сохранение настроек приложения"""
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("state", self.saveState())
        self.settings.setValue("last_url", self.url_input.text())
        
        if hasattr(self, "chapters_widget") and hasattr(self.chapters_widget, "splitter"):
            self.settings.setValue("splitter_state", self.chapters_widget.splitter.saveState())

    def _show_auth_menu(self):
        """Показ меню авторизации."""
        if self.auth_button:
            self.auth_manager.show_auth_menu(self.auth_button)

    def _on_auth_changed(self):
        """Обработчик изменения состояния авторизации"""
        if self.auth_button:
            self.auth_button.setIcon(QIcon())
            self.auth_button.setText("")
            self.auth_manager.configure_auth_button(self.auth_button, self.url_input.height())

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
        if self.novel_info_worker is not None:
            if self.novel_info_worker.is_cancelled():
                return
            url_input = self.__dict__.get("url_input")
            if url_input:
                url_input.set_state("cancelling")
            self.statusbar.showMessage("Отмена загрузки...")
            self.novel_info_worker.cancel()

    def _load_novel(self):
        """Загрузка информации о новелле по URL"""
        if self.novel_info_worker is not None:
            self.statusbar.showMessage("Загрузка уже выполняется...", 3000)
            return

        url_input = self.__dict__.get("url_input")
        url = url_input.text().strip() if url_input else ""
        if not url:
            show_error_message(self, "Ошибка", "Введите URL новеллы")
            return

        slug = self.api.extract_slug_from_url(url)
        if not slug:
            show_error_message(self, "Ошибка", "Неверный формат ссылки на новеллу")
            return

        if url_input:
            url_input.set_state("loading")
        self.statusbar.showMessage("Загрузка информации о новелле...")

        chapters_widget = self.__dict__.get("chapters_widget")
        if chapters_widget and hasattr(chapters_widget, "settings_widget"):
            chapters_widget.settings_widget.download_button.setEnabled(False)
            if hasattr(chapters_widget.settings_widget, "summary_label") and chapters_widget.settings_widget.summary_label:
                chapters_widget.settings_widget.summary_label.setText("Загрузка новеллы...")
                chapters_widget.settings_widget.summary_label.setProperty("state", "idle")
                chapters_widget.settings_widget.summary_label.style().unpolish(chapters_widget.settings_widget.summary_label)
                chapters_widget.settings_widget.summary_label.style().polish(chapters_widget.settings_widget.summary_label)

        is_authenticated = self.auth_manager.is_authenticated()
        self.novel_info_worker = NovelInfoWorker(
            self.api, self.parser, slug, is_authenticated, self._cover_thumb_cache
        )
        worker = self.novel_info_worker
        worker.info_loaded.connect(
            lambda info, chs, thumb, w=worker: self._on_novel_info_loaded(info, chs, thumb, worker=w)
        )
        worker.error.connect(
            lambda err, w=worker: self._on_novel_info_error(err, worker=w)
        )
        worker.cancelled.connect(
            lambda w=worker: self._on_novel_info_cancelled(worker=w)
        )
        worker.finished.connect(
            lambda w=worker: self._on_novel_info_worker_finished(worker=w)
        )
        worker.start()

    def _on_novel_info_cancelled(self, worker=None):
        """Обработчик отмены загрузки информации о новелле."""
        if worker is not None and worker is not self.novel_info_worker:
            return
        self.statusbar.showMessage("Загрузка отменена", 3000)

    def _on_novel_info_worker_finished(self, worker=None):
        """Очистка состояния после завершения потока загрузки новеллы."""
        if worker is not None and worker is not self.novel_info_worker:
            return
        self.novel_info_worker = None
        url_input = self.__dict__.get("url_input")
        if url_input:
            url_input.set_state("idle")

        novel_info = self.__dict__.get("novel_info")
        chapters_data = self.__dict__.get("chapters_data")
        has_valid_novel = bool(novel_info and chapters_data)

        chapters_widget = self.__dict__.get("chapters_widget")
        if chapters_widget:
            if hasattr(chapters_widget, "_update_download_summary"):
                chapters_widget._update_download_summary()
            elif hasattr(chapters_widget, "settings_widget"):
                chapters_widget.settings_widget.download_button.setEnabled(has_valid_novel)

        if self.__dict__.get("_close_requested"):
            self.close()

    def _on_novel_info_loaded(self, novel_info, chapters_data, thumb_b64, worker=None):
        """Обработчик успешной загрузки информации о новелле"""
        if worker is not None and (worker is not self.novel_info_worker or worker.is_cancelled()):
            return
        if self.novel_info_worker is not None and self.novel_info_worker.is_cancelled():
            return

        self.novel_info = novel_info
        self.chapters_data = chapters_data

        main_title, sub_title = get_novel_title_parts(self.novel_info)

        cover_dict = self.novel_info.get("cover", {}) or {}
        cover_url = cover_dict.get("default") or cover_dict.get("thumbnail")

        if cover_url and thumb_b64 and cover_url not in self._cover_thumb_cache:
            self._cover_thumb_cache[cover_url] = thumb_b64
            while len(self._cover_thumb_cache) > self._MAX_CACHED_THUMBS:
                self._cover_thumb_cache.popitem(last=False)

        self.__dict__["_current_thumb_b64"] = thumb_b64
        novel_info_drawer = self.__dict__.get("novel_info_drawer")
        if novel_info_drawer and getattr(novel_info_drawer, "is_open", False):
            novel_info_drawer.set_novel_data(
                self.novel_info,
                self.chapters_data,
                thumb_b64,
            )

        if self.novel_title_label:
            self.novel_title_label.setText(main_title)
            set_widget_property(self.novel_title_label, "state", "")
        if self.novel_subtitle_label:
            if sub_title:
                self.novel_subtitle_label.setText(sub_title)
                self.novel_subtitle_label.setVisible(True)
            else:
                self.novel_subtitle_label.setText("")
                self.novel_subtitle_label.setVisible(False)
        if self.info_button:
            self.info_button.setToolTip("Информация о новелле")
            self.info_button.setVisible(True)

        self.chapters_widget.set_api_components(self.api, self.parser, self.image_handler)
        self.chapters_widget.update_chapters(self.novel_info, self.chapters_data)

        self.statusbar.showMessage(
            f"Информация о новелле загружена", 5000
        )

    def _on_novel_info_error(self, error_message, worker=None):
        """Обработчик ошибки при загрузке информации о новелле"""
        if worker is not None and worker is not self.novel_info_worker:
            return
        self.statusbar.showMessage(f"Ошибка загрузки: {error_message}", 5000)

        if self.__dict__.get("novel_info") is not None:
            return

        self.__dict__["_current_thumb_b64"] = None
        novel_info_drawer = self.__dict__.get("novel_info_drawer")
        if novel_info_drawer and getattr(novel_info_drawer, "is_open", False):
            novel_info_drawer.close_drawer(animated=False)

        novel_title_label = self.__dict__.get("novel_title_label")
        if novel_title_label:
            novel_title_label.setText(error_message)
            set_widget_property(novel_title_label, "state", "error")
        novel_subtitle_label = self.__dict__.get("novel_subtitle_label")
        if novel_subtitle_label:
            novel_subtitle_label.setText("")
            novel_subtitle_label.setVisible(False)
        info_button = self.__dict__.get("info_button")
        if info_button:
            info_button.setVisible(False)

        chapters_widget = self.__dict__.get("chapters_widget")
        if chapters_widget:
            chapters_widget.clear()
        self.novel_info = None
        self.chapters_data = []

    def _start_download(self):
        """Начало процесса загрузки выбранных глав"""
        if not self.novel_info or not self.chapters_data:
            return

        selected_chapters = self.chapters_widget.get_selected_chapters()
        if not selected_chapters:
            return

        settings_widget = self.chapters_widget.settings_widget
        selected_formats = settings_widget.get_selected_formats()
        options = settings_widget.get_options()
        
        if not selected_formats and not options["cache_chapters"]:
            return

        save_dir = settings_widget.get_save_directory()
        if not save_dir:
            selected_dir = QFileDialog.getExistingDirectory(self, "Выберите каталог для сохранения")
            if not selected_dir:
                return
            if not settings_widget.set_save_directory(selected_dir):
                show_error_message(self, "Ошибка", "Не удалось подготовить выбранный каталог для сохранения")
                return
            save_dir = settings_widget.get_save_directory()

        options = settings_widget.get_options()

        download_dialog = DownloadDialog(
            self.novel_info,
            selected_chapters,
            selected_formats,
            self.api,
            self.parser,
            self.image_handler,
            save_dir,
            options,
            self.cache,
            all_chapters=self.chapters_data,
            parent=self,
        )
        download_dialog.exec()
        self.chapters_widget.refresh_cached_chapters()

    def closeEvent(self, event):
        """Обработка закрытия приложения"""
        if self.novel_info_worker is not None:
            self._close_requested = True
            self._cancel_novel_loading()
            event.ignore()
            return

        chapters_widget = self.__dict__.get("chapters_widget")
        if chapters_widget and hasattr(chapters_widget, "settings_widget"):
            chapters_widget.settings_widget.flush_pending_settings()
        self._save_settings()
        cache = self.__dict__.get("cache")
        if cache:
            cache.close()
        super().closeEvent(event) 