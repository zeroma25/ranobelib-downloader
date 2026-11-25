"""
Менеджер авторизации для работы с API RanobeLIB
"""

import logging
import secrets
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Set
from urllib.parse import urlparse

from PyQt6.QtCore import QObject, QPoint, QSize, Qt, QThread, pyqtSignal, QUrl
from PyQt6.QtGui import QIcon, QImage, QKeyEvent, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebEngineCore import QWebEnginePage
except ImportError:
    QWebEngineView = None
    QWebEnginePage = None

from ..api import OperationCancelledError, RanobeLibAPI
from ..auth import AuthRestoreStatus, OAuthCallback, RanobeLibAuth, normalize_direct_token, parse_oauth_callback
from .floating import FLOATING_SHADOW_PADDING, paint_floating_card
from .resources import SVG_AUTH_USER, get_svg_icon
from .scrollbar import apply_custom_scrollbars_floating
from .thread_state import is_thread_started
from .widgets import ElidedLabel

logger = logging.getLogger(__name__)


class TokenValidateWorker(QThread):
    """Рабочий поток для проверки сохраненного токена"""

    api_initialized = pyqtSignal()
    api_initialization_failed = pyqtSignal(str)
    token_validated = pyqtSignal(bool, dict, str)

    def __init__(self, auth: RanobeLibAuth, parent=None):
        super().__init__(parent)
        self.auth = auth
        self.attempt_id: int = 0

    def run(self):
        initialized = False
        try:
            self.auth.api.initialize_api()
            initialized = True
            self.api_initialized.emit()
            if self.auth.api.cancellation_event.is_set():
                raise OperationCancelledError("Операция отменена")
            result = self.auth.restore_saved_session()
            if result.authenticated and result.user_info:
                msg = (
                    "Токен обновлен и авторизация восстановлена"
                    if result.refreshed
                    else "Авторизация загружена из сохраненных данных"
                )
                self.token_validated.emit(True, dict(result.user_info), msg)
            elif result.status == AuthRestoreStatus.NO_SAVED_SESSION:
                self.token_validated.emit(False, {}, "")
            elif result.status == AuthRestoreStatus.AUTH_STATE_CHANGED:
                self.token_validated.emit(
                    False, {}, "Состояние авторизации изменилось во время проверки"
                )
            elif result.status == AuthRestoreStatus.TEMPORARILY_UNAVAILABLE:
                msg = f"Сервер авторизации временно недоступен ({result.error_message or 'ошибка сети'})"
                self.token_validated.emit(False, {}, msg)
            else:
                self.token_validated.emit(
                    False, {}, "Сохраненный токен недействителен, требуется повторная авторизация"
                )
        except OperationCancelledError:
            pass
        except Exception as e:
            if initialized:
                self.token_validated.emit(False, {}, f"Ошибка при проверке токена: {str(e)}")
            else:
                self.api_initialization_failed.emit(str(e))
        finally:
            self.auth.api.close_thread_session()


class AuthWorker(QThread):
    """Рабочий поток для авторизации"""

    auth_finished = pyqtSignal(bool, str)

    def __init__(
        self,
        auth: RanobeLibAuth,
        *,
        direct_token: Optional[str] = None,
        auth_details: Optional[Mapping[str, str]] = None,
        callback: Optional[OAuthCallback] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.auth = auth
        self.direct_token = direct_token
        self.auth_details = auth_details
        self.callback = callback
        self.user_data: Dict[str, Any] = {}
        self.attempt_id: int = 0

    @classmethod
    def for_direct_token(cls, auth: RanobeLibAuth, token: str, parent=None) -> "AuthWorker":
        return cls(auth=auth, direct_token=token, parent=parent)

    @classmethod
    def for_oauth_callback(
        cls,
        auth: RanobeLibAuth,
        auth_details: Mapping[str, str],
        callback: OAuthCallback,
        parent=None,
    ) -> "AuthWorker":
        return cls(auth=auth, auth_details=auth_details, callback=callback, parent=parent)

    def run(self):
        """Запуск процесса авторизации"""
        try:
            if self.direct_token is not None:
                token = self.auth.login_with_direct_token(self.direct_token)
            elif self.callback is not None and self.auth_details is not None:
                token = self.auth.complete_oauth_callback(self.auth_details, self.callback)
            else:
                token = None

            if token:
                user_data = self.auth.api.get_current_user()
                if user_data:
                    self.user_data = dict(user_data)
                else:
                    logger.warning("Не удалось загрузить профиль пользователя после авторизации")
                self.auth_finished.emit(True, "Авторизация успешна")
            else:
                self.auth_finished.emit(False, "Не удалось получить токен")
        except OperationCancelledError:
            pass
        except Exception as e:
            self.auth_finished.emit(False, str(e))


class AvatarLoader(QThread):
    """Рабочий поток для асинхронной загрузки аватара"""

    avatar_loaded = pyqtSignal(bytes)
    error = pyqtSignal(str)

    def __init__(self, url: str, api, parent=None):
        super().__init__(parent)
        self.url = url
        self.api = api

    def run(self):
        """Запуск загрузки изображения."""
        try:
            response = self.api.session.get(self.url, timeout=10)
            response.raise_for_status()
            self.avatar_loaded.emit(response.content)
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self.api.close_thread_session()


class SilentWebEnginePage(QWebEnginePage if QWebEnginePage else object):
    """Кастомная страница для отключения вывода JS предупреждений в консоль."""
    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
        pass


class WebAuthDialog(QDialog):
    """Диалог авторизации через встроенный браузер."""

    callback_received = pyqtSignal(object)

    def __init__(
        self,
        challenge_url: str,
        redirect_uri: str,
        expected_state: Optional[str] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Авторизация RanobeLIB")
        self.resize(650, 750)
        self.redirect_uri = redirect_uri
        self.expected_state = expected_state
        expected = urlparse(redirect_uri)
        self._expected_origin = (expected.scheme, expected.netloc.lower(), expected.path.rstrip("/"))

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)

        if QWebEngineView is not None:
            self.web_view = QWebEngineView(self)
            self.page = SilentWebEnginePage(self.web_view)
            self.web_view.setPage(self.page)
            self.layout.addWidget(self.web_view)

            self.web_view.urlChanged.connect(self._on_url_changed)
            self.web_view.load(QUrl(challenge_url))
        else:
            self.layout.addWidget(QLabel("Библиотека PyQt6-WebEngine не установлена."))

    def _on_url_changed(self, url: QUrl):
        """Отслеживает изменение URL для перехвата редиректа с кодом."""
        current_url = url.toString()
        parsed = urlparse(current_url)
        if (parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip("/")) != self._expected_origin:
            return
        callback = parse_oauth_callback(current_url)
        if callback.error:
            self.callback_received.emit(callback)
            self.reject()
            return

        if callback.code:
            if self.expected_state and (
                not callback.state or not secrets.compare_digest(callback.state, self.expected_state)
            ):
                mismatch_callback = OAuthCallback(
                    code=callback.code,
                    state=callback.state,
                    error="state_mismatch",
                    error_description="Несовпадение OAuth state: возможна попытка подмены запроса",
                )
                self.callback_received.emit(mismatch_callback)
                self.reject()
                return

            self.callback_received.emit(callback)
            self.accept()


class TokenInputDialog(QDialog):
    """Диалог для прямого ввода токена."""

    token_received = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ввод токена")
        self.setFixedSize(550, 280)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)

        info_browser = QTextBrowser()
        info_browser.setHtml(
            "<p><b>Как получить токен:</b></p>"
            "<ol>"
            "<li>Зайдите на сайт <a href='https://ranobelib.me'>ranobelib.me</a> и авторизуйтесь</li>"
            "<li>Откройте Инструменты разработчика (F12) → вкладка Network (Сеть)</li>"
            "<li>Включите фильтр 'Fetch/XHR' и обновите страницу (F5)</li>"
            "<li>Кликните на любой успешный GET запрос (например, 'me' или 'count')</li>"
            "<li>В разделе Request Headers найдите 'Authorization: Bearer &lt;ваш-токен&gt;'</li>"
            "<li>Скопируйте токен (всё что идет после слова Bearer) и вставьте ниже</li>"
            "</ol>"
        )
        info_browser.setOpenExternalLinks(True)
        info_browser.setMaximumHeight(140)
        apply_custom_scrollbars_floating(info_browser)
        layout.addWidget(info_browser)

        self.token_input = QLineEdit()
        self.token_input.setPlaceholderText("Вставьте токен сюда...")
        layout.addWidget(self.token_input)

        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch()

        cancel_button = QPushButton("Отмена")
        cancel_button.clicked.connect(self.reject)
        buttons_layout.addWidget(cancel_button)

        ok_button = QPushButton("Войти")
        ok_button.setObjectName("primaryDialogBtn")
        ok_button.setDefault(True)
        ok_button.clicked.connect(self._on_accept)
        buttons_layout.addWidget(ok_button)

        layout.addLayout(buttons_layout)
        self.token_input.setFocus(Qt.FocusReason.OtherFocusReason)

    def _on_accept(self):
        """Обработка нажатия кнопки Войти."""
        token = normalize_direct_token(self.token_input.text())
        if token:
            self.token_received.emit(token)
            self.accept()
        else:
            QMessageBox.warning(self, "Ошибка", "Пожалуйста, введите токен")


def _is_widget_alive(widget: Optional[QWidget]) -> bool:
    """Проверяет, что виджет не None и его базовый C++ объект существует."""
    if widget is None:
        return False
    try:
        _ = widget.parent()
        return True
    except (RuntimeError, AttributeError):
        return False


class AuthPopup(QFrame):
    """Всплывающее окно профиля и авторизации пользователя."""

    SHADOW_PADDING: int = FLOATING_SHADOW_PADDING

    def __init__(self, auth_manager: "AuthManager", parent: Optional[QWidget] = None):
        parent_widget = getattr(auth_manager, "parent_widget", None) if auth_manager else None
        super().__init__(
            parent or parent_widget,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.auth_manager = auth_manager
        self._trigger_button: Optional[QPushButton] = None
        self._last_close_time: float = 0.0
        self.avatar_label: Optional[QLabel] = None
        self._focus_actions: List[QPushButton] = []

        self.setObjectName("authMenu")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.main_layout = QVBoxLayout(self)
        self.main_layout.setSpacing(0)
        self._update_margins()

    def _update_margins(self) -> None:
        p = self.SHADOW_PADDING
        self.main_layout.setContentsMargins(p + 10, p + 10, p + 10, p + 10)

    def get_last_close_time(self) -> float:
        return self._last_close_time

    def focus_first_action(self) -> None:
        for button in self._focus_actions:
            if button.isEnabled():
                if self.isVisible():
                    button.show()
                button.setFocus(Qt.FocusReason.OtherFocusReason)
                break

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.focus_first_action()

    def hideEvent(self, event) -> None:
        self._last_close_time = time.monotonic()
        super().hideEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            if self._trigger_button is not None and _is_widget_alive(self._trigger_button):
                self._trigger_button.setFocus()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        """Отрисовка мягкой тени, скругленного фона и рамки всплывающего окна."""
        painter = QPainter(self)
        if not painter.isActive():
            return
        try:
            paint_floating_card(painter, self.rect(), pad=self.SHADOW_PADDING)
        finally:
            painter.end()

    def update_content(self, trigger_button: Optional[QPushButton] = None) -> None:
        """Обновляет и пересобирает элементы интерфейса попапа."""
        self._trigger_button = trigger_button
        self._update_margins()
        self._focus_actions = []

        while self.main_layout.count():
            item = self.main_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
            l = item.layout()
            if l is not None:
                while l.count():
                    child = l.takeAt(0)
                    cw = child.widget()
                    if cw is not None:
                        cw.hide()
                        cw.deleteLater()

        if self.auth_manager.is_authenticated():
            self.auth_manager._create_authenticated_menu(self, trigger_button)
        else:
            self.auth_manager._create_unauthenticated_menu(self)

        for first, second in zip(self._focus_actions, self._focus_actions[1:]):
            QWidget.setTabOrder(first, second)
        self.adjustSize()
        if self.isVisible():
            self.focus_first_action()


class AuthManager(QObject):
    """Менеджер авторизации пользователя"""

    auth_changed = pyqtSignal()
    status_message = pyqtSignal(str, int)
    auth_worker_finished = pyqtSignal()

    def __init__(self, api: RanobeLibAPI, auth: RanobeLibAuth, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.api = api
        self.auth = auth
        self.user_data: Dict[str, Any] = {}
        self.avatar_worker: Optional[AvatarLoader] = None
        self.auth_worker: Optional[AuthWorker] = None
        self.token_validate_worker: Optional[TokenValidateWorker] = None
        self._auth_attempt = 0
        self._api_ready = False
        self._api_initialization_error: Optional[str] = None
        self._restoring_session = False
        self._shutting_down = False
        self._avatar_workers: Set[AvatarLoader] = set()
        self.parent_widget = parent
        self.raw_avatar_pixmap: Optional[QPixmap] = None
        self._auth_popup: Optional[AuthPopup] = None

        self._load_saved_token()

    def logout(self):
        """Выход из системы."""
        self._auth_attempt += 1
        self._restoring_session = False
        self.auth.logout()
        self.user_data = {}
        self.raw_avatar_pixmap = None
        if self._auth_popup and self._auth_popup.isVisible():
            self._auth_popup.hide()
        self.status_message.emit("Выход из системы выполнен", 3000)
        self.auth_changed.emit()

    def request_shutdown(self) -> None:
        """Запрещает запуск новых фоновых задач авторизации."""
        self._shutting_down = True

    def _is_shutting_down(self) -> bool:
        """Состояние закрытия: собственный флаг или флаг родительского окна."""
        if getattr(self, "_shutting_down", False):
            return True
        return getattr(self.parent_widget, "_close_requested", False) is True

    def pending_tasks(self) -> List[QThread]:
        """Начатые задачи авторизации до их GUI-cleanup."""
        tasks: List[QThread] = []
        for worker in (
            getattr(self, "auth_worker", None),
            getattr(self, "token_validate_worker", None),
        ):
            if is_thread_started(worker):
                tasks.append(worker)
        for worker in list(getattr(self, "_avatar_workers", ())):
            if is_thread_started(worker):
                tasks.append(worker)
        return tasks

    def _load_saved_token(self):
        """Определение адреса API и восстановление сохранённой сессии."""
        if self._is_shutting_down() or self.token_validate_worker is not None:
            return
        self._api_initialization_error = None
        self._restoring_session = True
        self.token_validate_worker = TokenValidateWorker(self.auth)
        self.token_validate_worker.attempt_id = self._auth_attempt
        self.token_validate_worker.api_initialized.connect(self._on_api_initialized)
        self.token_validate_worker.api_initialization_failed.connect(self._on_api_initialization_failed)
        self.token_validate_worker.token_validated.connect(self._on_token_validated)
        self.token_validate_worker.finished.connect(self._on_token_worker_finished)
        self.status_message.emit("Определение адреса API...", 0)
        self.auth_changed.emit()
        self.token_validate_worker.start()

    def _on_api_initialization_failed(self, message: str) -> None:
        """Ошибка API не означает недействительность сохранённого токена."""
        worker = self.sender()
        if worker is None or worker is not self.token_validate_worker or self._is_shutting_down():
            return
        self._restoring_session = False
        self._api_initialization_error = f"Не удалось определить адрес API: {message}"
        self.status_message.emit(
            f"{self._api_initialization_error}. Нажмите кнопку профиля или загрузки для повтора.", 0
        )
        self.auth_changed.emit()

    def _on_api_initialized(self) -> None:
        """Готовность API не зависит от номера попытки авторизации."""
        worker = self.sender()
        if worker is None or worker is not self.token_validate_worker or self._is_shutting_down():
            return
        self._api_ready = True
        self._api_initialization_error = None
        self.status_message.emit(
            "Проверка сохранённой сессии..." if self._restoring_session else "Готов к работе", 0
        )
        self.auth_changed.emit()

    def _on_token_worker_finished(self):
        """Очистка ссылки на завершённый worker."""
        worker = self.sender()
        if worker is None or worker is not self.token_validate_worker:
            return
        self.token_validate_worker = None
        if self._restoring_session or self._api_initialization_error is not None:
            self._restoring_session = False
            if not self._is_shutting_down():
                self.auth_changed.emit()

    def _on_token_validated(self, success: bool, user_data: dict, message: str):
        """Обработка результатов проверки токена."""
        worker = self.sender()
        if worker is None:
            return
        if worker is not self.token_validate_worker:
            logger.info("Результат проверки сохраненного токена отброшен: worker уже не актуален")
            return
        if worker.attempt_id != self._auth_attempt:
            logger.info(
                "Результат проверки сохраненного токена отброшен: состояние авторизации изменилось"
            )
            return

        closing = self._is_shutting_down()
        self._restoring_session = False
        if success:
            self.user_data = user_data
            if not closing:
                if message:
                    self.status_message.emit(message, 3000)
                self.auth_changed.emit()
        elif not closing:
            self.status_message.emit(message or "Готов к работе", 5000 if message else 3000)
            self.auth_changed.emit()

    def show_auth_menu(self, button: QPushButton):
        """Показывает всплывающее окно в зависимости от состояния авторизации."""
        if not self.ensure_api_ready():
            return
        if self._auth_popup is not None and self._auth_popup.isVisible():
            self._auth_popup.hide()
            return

        now = time.monotonic()
        if self._auth_popup is not None and now - self._auth_popup.get_last_close_time() < 0.2:
            return

        if self._auth_popup is None:
            self._auth_popup = AuthPopup(self, parent=self.parent_widget)

        self._auth_popup.update_content(trigger_button=button)

        popup_size = self._auth_popup.sizeHint()
        popup_width = popup_size.width()
        button_global_pos = button.mapToGlobal(QPoint(0, 0))

        pad = self._auth_popup.SHADOW_PADDING
        x = button_global_pos.x() + button.width() - popup_width + pad
        y = button_global_pos.y() + button.height() + 3 - pad

        screen = button.screen() or (self.parent_widget.screen() if self.parent_widget else None)
        if screen:
            screen_geom = screen.availableGeometry()
            if x + popup_width - pad > screen_geom.right():
                x = screen_geom.right() - popup_width + pad - 5
            if x + pad < screen_geom.left():
                x = screen_geom.left() - pad + 5
            if y + popup_size.height() - pad > screen_geom.bottom():
                y = max(screen_geom.top() + 5, button_global_pos.y() - popup_size.height() + pad - 4)

        self._auth_popup.move(x, y)
        self._auth_popup.show()
        self._auth_popup.raise_()
        self._auth_popup.focus_first_action()

    def _create_unauthenticated_menu(self, target: "AuthPopup"):
        """Создает элементы интерфейса для неавторизованного пользователя."""
        info_text = "<p>Для загрузки некоторого контента требуется авторизация на сайте RanobeLIB.</p>"
        info_label = QLabel(info_text, target)
        info_label.setWordWrap(True)
        info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info_label.setMaximumWidth(220)
        target.main_layout.addWidget(info_label, 0, Qt.AlignmentFlag.AlignCenter)

        target.main_layout.addSpacing(10)

        buttons_layout = QVBoxLayout()
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(8)

        login_button = QPushButton("Вход через браузер", target)
        login_button.setObjectName("authLoginBtn")
        login_button.setFixedWidth(150)
        login_button.clicked.connect(target.hide)
        login_button.clicked.connect(self.start_auth_process)
        buttons_layout.addWidget(login_button, 0, Qt.AlignmentFlag.AlignCenter)

        token_button = QPushButton("Ввод токена", target)
        token_button.setObjectName("authTokenBtn")
        token_button.setFixedWidth(150)
        token_button.clicked.connect(target.hide)
        token_button.clicked.connect(self.start_token_input_process)
        buttons_layout.addWidget(token_button, 0, Qt.AlignmentFlag.AlignCenter)

        target.main_layout.addLayout(buttons_layout)
        target._focus_actions.extend([login_button, token_button])

    def _create_authenticated_menu(self, target: "AuthPopup", button: Optional[QPushButton] = None):
        """Создает элементы интерфейса для авторизованного пользователя."""
        username = self.get_username()

        avatar_label = QLabel(target)
        avatar_label.setObjectName("authAvatarLabel")
        avatar_label.setFixedSize(96, 96)
        avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        target.avatar_label = avatar_label
        self.load_avatar(avatar_label)
        target.main_layout.addWidget(avatar_label, 0, Qt.AlignmentFlag.AlignCenter)

        target.main_layout.addSpacing(8)

        username_label = ElidedLabel(username, target)
        username_label.setObjectName("authUsernameLabel")
        username_label.setMaximumWidth(180)
        username_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = username_label.font()
        font.setBold(True)
        username_label.setFont(font)
        target.main_layout.addWidget(username_label, 0, Qt.AlignmentFlag.AlignCenter)

        target.main_layout.addSpacing(10)

        logout_button = QPushButton("Выход", target)
        logout_button.setObjectName("authLogoutBtn")
        logout_button.setFixedWidth(100)
        logout_button.clicked.connect(target.hide)
        logout_button.clicked.connect(self.logout)
        target.main_layout.addWidget(logout_button, 0, Qt.AlignmentFlag.AlignCenter)
        target._focus_actions.append(logout_button)

    def start_auth_process(self):
        """Запуск процесса авторизации."""
        if not self.ensure_api_ready():
            return
        if self.auth_worker and self.auth_worker.isRunning():
            self.status_message.emit("Процесс авторизации уже запущен", 3000)
            return

        self.status_message.emit("Открывается окно авторизации...", 0)

        auth_details = self.auth.generate_auth_details()
        received_callback: Optional[OAuthCallback] = None

        try:
            if QWebEngineView is None:
                raise ImportError("PyQt6-WebEngine is missing")

            dialog = WebAuthDialog(
                auth_details["url"],
                auth_details["redirect_uri"],
                expected_state=auth_details.get("state"),
                parent=self.parent_widget,
            )

            def on_callback_received(callback: OAuthCallback):
                nonlocal received_callback
                received_callback = callback
                if self._is_shutting_down():
                    return
                if callback.error:
                    self.status_message.emit(f"Ошибка авторизации: {callback.error}", 5000)
                    QMessageBox.critical(
                        self.parent_widget,
                        "Ошибка авторизации",
                        callback.error_description or callback.error,
                    )
                    return

                self.status_message.emit("Код авторизации получен, обмен на токен...", 0)
                self.auth_worker = AuthWorker.for_oauth_callback(self.auth, auth_details, callback)
                self.auth_worker.attempt_id = self._auth_attempt
                self.auth_worker.auth_finished.connect(self._on_auth_finished)
                self.auth_worker.finished.connect(self._on_auth_worker_finished)
                self.auth_worker.start()

            dialog.callback_received.connect(on_callback_received)

            if dialog.exec() != QDialog.DialogCode.Accepted and received_callback is None:
                if not self._is_shutting_down():
                    self.status_message.emit("Авторизация отменена пользователем", 3000)
        except ImportError as e:
            self.status_message.emit("Ошибка инициализации окна авторизации. Убедитесь, что установлен PyQt6-WebEngine.", 5000)
            logger.error("Ошибка импорта WebAuthDialog: %s", e)

    def start_token_input_process(self):
        """Запуск процесса авторизации через прямой ввод токена."""
        if not self.ensure_api_ready():
            return
        if self.auth_worker and self.auth_worker.isRunning():
            self.status_message.emit("Процесс авторизации уже запущен", 3000)
            return

        dialog = TokenInputDialog(self.parent_widget)

        def on_token_received(token: str):
            if self._is_shutting_down():
                return
            self.status_message.emit("Проверка токена...", 0)
            self.auth_worker = AuthWorker.for_direct_token(self.auth, token)
            self.auth_worker.attempt_id = self._auth_attempt
            self.auth_worker.auth_finished.connect(self._on_auth_finished)
            self.auth_worker.finished.connect(self._on_auth_worker_finished)
            self.auth_worker.start()

        dialog.token_received.connect(on_token_received)
        dialog.exec()

    def _on_auth_finished(self, success: bool, message: str):
        """Обработка завершения авторизации."""
        worker = self.sender()
        if worker is None or worker is not self.auth_worker:
            return

        if worker.attempt_id != self._auth_attempt:
            logger.info(
                "Результат авторизации отброшен: состояние авторизации изменилось во время попытки входа"
            )
            return

        closing = self._is_shutting_down()
        if success:
            self.user_data = dict(worker.user_data)
            self.raw_avatar_pixmap = None
            self._auth_attempt += 1
            self._restoring_session = False
            if not closing:
                self.status_message.emit("Авторизация прошла успешно!", 3000)
                self.auth_changed.emit()
        else:
            if not closing:
                self.status_message.emit(f"Ошибка авторизации: {message}", 5000)
                QMessageBox.critical(self.parent_widget, "Ошибка авторизации", message)

    def _on_auth_worker_finished(self):
        """Очистка ссылки на завершённый worker."""
        worker = self.sender()
        if worker is None or worker is not self.auth_worker:
            return
        self.auth_worker = None
        self.auth_worker_finished.emit()

    def is_api_ready(self) -> bool:
        return self._api_ready

    def ensure_api_ready(self) -> bool:
        """После ошибки запускает повтор; текущее действие не продолжается автоматически."""
        if self._is_shutting_down():
            return False
        if self.is_api_ready():
            return True
        if self._api_initialization_error is not None:
            self._load_saved_token()
        else:
            self.status_message.emit("Определение адреса API, подождите...", 3000)
        return False

    def is_restoring_session(self) -> bool:
        return self._restoring_session

    def is_authenticated(self) -> bool:
        """Проверка состояния авторизации."""
        return bool(self.user_data and self.user_data.get("username"))

    def get_username(self) -> str:
        """Получение имени пользователя."""
        return self.user_data.get("username", "")

    def get_avatar_url(self) -> Optional[str]:
        """Получение URL аватара пользователя."""
        if self.user_data and self.user_data.get("avatar"):
            return self.user_data["avatar"].get("url")
        return None

    def _process_and_set_avatar(
        self,
        avatar_pixmap: QPixmap,
        target_widget: QLabel | QPushButton,
        on_complete: Optional[Callable] = None,
        height: Optional[int] = None,
    ):
        """Обрабатывает (масштабирует, скругляет с учетом DPR) и устанавливает аватар на виджет."""
        if not _is_widget_alive(target_widget):
            return

        widget_size = height if height else target_widget.height()
        if widget_size <= 0:
            widget_size = 30

        target_widget.setFixedSize(widget_size, widget_size)
        avatar_size = max(16, widget_size - 4) if isinstance(target_widget, QPushButton) else widget_size

        dpr = float(
            target_widget.devicePixelRatioF()
            if hasattr(target_widget, "devicePixelRatioF")
            else target_widget.devicePixelRatio()
        )
        if dpr <= 0.0:
            dpr = 1.0

        target_px = int(round(avatar_size * dpr))
        if target_px <= 0:
            target_px = int(round(30 * dpr))

        scaled_pixmap = avatar_pixmap.scaled(
            target_px,
            target_px,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )

        crop_x = max(0, (scaled_pixmap.width() - target_px) // 2)
        crop_y = max(0, (scaled_pixmap.height() - target_px) // 2)
        cropped_pixmap = scaled_pixmap.copy(crop_x, crop_y, target_px, target_px)

        rounded_pixmap = QPixmap(target_px, target_px)
        rounded_pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(rounded_pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            path = QPainterPath()
            radius_px = (3.0 if isinstance(target_widget, QPushButton) else 5.0) * dpr
            path.addRoundedRect(0.0, 0.0, float(target_px), float(target_px), radius_px, radius_px)
            painter.setClipPath(path)
            painter.drawPixmap(0, 0, cropped_pixmap)
        finally:
            painter.end()

        rounded_pixmap.setDevicePixelRatio(dpr)

        if not _is_widget_alive(target_widget):
            return

        if isinstance(target_widget, QPushButton):
            target_widget.setEnabled(True)
            target_widget.setText("")
            target_widget.setIcon(QIcon(rounded_pixmap))
            target_widget.setIconSize(QSize(avatar_size, avatar_size))
            target_widget.setCursor(Qt.CursorShape.PointingHandCursor)
            target_widget.setToolTip(f"{self.get_username()}")
        elif isinstance(target_widget, QLabel):
            target_widget.setPixmap(rounded_pixmap)

        if on_complete:
            on_complete()

    def load_avatar(
        self,
        target_widget: QLabel | QPushButton,
        on_complete: Optional[Callable] = None,
        height: Optional[int] = None,
    ) -> None:
        """Загрузка аватара пользователя и установка его на виджет (кнопку или метку)."""
        if self._is_shutting_down():
            return
        if self.raw_avatar_pixmap:
            self._process_and_set_avatar(self.raw_avatar_pixmap, target_widget, on_complete, height)
            return

        avatar_url = self.get_avatar_url()
        if not avatar_url:
            return

        if isinstance(target_widget, QPushButton) and height:
            target_widget.setFixedSize(height, height)

        attempt_id = self._auth_attempt
        worker = AvatarLoader(avatar_url, self.api)
        self.avatar_worker = worker
        if not hasattr(self, "_avatar_workers"):
            self._avatar_workers = set()
        self._avatar_workers.add(worker)

        def on_avatar_loaded(content: bytes):
            """Обработка успешной загрузки аватара."""
            if (self._is_shutting_down() or attempt_id != self._auth_attempt
                    or avatar_url != self.get_avatar_url()):
                return
            image = QImage.fromData(content)
            if image.isNull():
                on_avatar_error("Не удалось декодировать изображение аватара")
                return
            avatar_pixmap = QPixmap.fromImage(image)
            self.raw_avatar_pixmap = avatar_pixmap
            if not _is_widget_alive(target_widget):
                return
            self._process_and_set_avatar(avatar_pixmap, target_widget, on_complete, height)

        def on_avatar_error(error_message: str):
            """Обработка ошибки загрузки аватара."""
            if (self._is_shutting_down() or attempt_id != self._auth_attempt
                    or avatar_url != self.get_avatar_url()):
                return
            logger.error("Ошибка загрузки аватара: %s", error_message)
            if not _is_widget_alive(target_widget):
                return
            if isinstance(target_widget, QPushButton):
                target_widget.setEnabled(True)

                username = self.get_username()
                first_letter = username[0].upper() if username else "?"

                widget_size = height if height else target_widget.height()
                if widget_size <= 0:
                    widget_size = 30

                target_widget.setFixedSize(widget_size, widget_size)
                target_widget.setText(first_letter)
                target_widget.setIcon(QIcon())
                font = target_widget.font()
                font.setBold(True)
                target_widget.setFont(font)
                target_widget.setCursor(Qt.CursorShape.PointingHandCursor)
                target_widget.setToolTip(f"{username}")

            if on_complete:
                on_complete()

        worker.avatar_loaded.connect(on_avatar_loaded)
        worker.error.connect(on_avatar_error)
        worker.finished.connect(self._on_avatar_worker_finished)
        worker.start()

    def _on_avatar_worker_finished(self):
        """Освобождение ссылки на завершённый загрузчик аватара."""
        worker = self.sender()
        if worker is None:
            return
        worker.deleteLater()
        workers = getattr(self, "_avatar_workers", None)
        if workers is not None:
            workers.discard(worker)
        if getattr(self, "avatar_worker", None) is worker:
            self.avatar_worker = None

    def configure_auth_button(self, button: QPushButton, input_height: int) -> None:
        """Настройка кнопки авторизации в зависимости от состояния входа."""
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._is_shutting_down():
            button.setEnabled(False)
            return
        button_size = input_height if input_height > 0 else 30
        button.setFixedSize(button_size, button_size)
        button.setText("")
        button.setIcon(get_svg_icon(SVG_AUTH_USER))
        button.setIconSize(QSize(button_size - 10, button_size - 10))
        if not self.is_api_ready():
            button.setEnabled(self._api_initialization_error is not None and self.token_validate_worker is None)
            button.setToolTip(
                f"{self._api_initialization_error}\nНажмите, чтобы повторно определить адрес API"
                if self._api_initialization_error is not None else "Определение адреса API..."
            )
            return
        button.setEnabled(True)
        if self.is_authenticated():
            username = self.get_username()
            button.setText(username[0].upper())
            button.setIcon(QIcon())
            font = button.font()
            font.setBold(True)
            button.setFont(font)
            button.setToolTip(username)
            self.load_avatar(button, height=button_size)
        elif self.is_restoring_session():
            button.setToolTip("Проверка сохранённой сессии...")
        else:
            button.setToolTip("Вход")
