"""
Менеджер авторизации для работы с API RanobeLIB
"""

import base64
import logging
import secrets
from typing import Any, Callable, Dict, Mapping, Optional
from urllib.parse import urlparse

from PyQt6.QtCore import QObject, QPoint, QSize, Qt, QThread, pyqtSignal, QUrl
from PyQt6.QtGui import QIcon, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import QLabel, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget, QWidgetAction, QDialog, QLineEdit, QHBoxLayout, QTextBrowser

try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebEngineCore import QWebEnginePage
except ImportError:
    QWebEngineView = None
    QWebEnginePage = None

from ..api import OperationCancelledError, RanobeLibAPI
from ..auth import AuthRestoreStatus, OAuthCallback, RanobeLibAuth, normalize_direct_token, parse_oauth_callback

logger = logging.getLogger(__name__)


class TokenValidateWorker(QThread):
    """Рабочий поток для проверки сохраненного токена"""

    token_validated = pyqtSignal(bool, dict, str)

    def __init__(self, auth: RanobeLibAuth, parent=None):
        super().__init__(parent)
        self.auth = auth

    def run(self):
        try:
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
            self.token_validated.emit(False, {}, f"Ошибка при проверке токена: {str(e)}")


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
                self.auth_finished.emit(True, "Авторизация успешна")
            else:
                self.auth_finished.emit(False, "Не удалось получить токен")
        except Exception as e:
            self.auth_finished.emit(False, str(e))


class AvatarLoader(QThread):
    """Рабочий поток для асинхронной загрузки аватара"""

    avatar_loaded = pyqtSignal(QPixmap)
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
            pixmap = QPixmap()
            if not pixmap.loadFromData(response.content):
                raise ValueError("Не удалось создать QPixmap из полученных данных")
            self.avatar_loaded.emit(pixmap)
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
        ok_button.setStyleSheet("background-color: #2a82da; color: white; padding: 5px 15px;")
        ok_button.clicked.connect(self._on_accept)
        buttons_layout.addWidget(ok_button)

        layout.addLayout(buttons_layout)

    def _on_accept(self):
        """Обработка нажатия кнопки Войти."""
        token = normalize_direct_token(self.token_input.text())
        if token:
            self.token_received.emit(token)
            self.accept()
        else:
            QMessageBox.warning(self, "Ошибка", "Пожалуйста, введите токен")


class AuthManager(QObject):
    """Менеджер авторизации пользователя"""

    auth_changed = pyqtSignal()
    status_message = pyqtSignal(str, int)

    def __init__(self, api: RanobeLibAPI, auth: RanobeLibAuth, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.api = api
        self.auth = auth
        self.user_data: Dict[str, Any] = {}
        self.avatar_worker: Optional[AvatarLoader] = None
        self.auth_worker: Optional[AuthWorker] = None
        self.token_validate_worker: Optional[TokenValidateWorker] = None
        self.parent_widget = parent
        self.raw_avatar_pixmap: Optional[QPixmap] = None

        self._load_saved_token()

    def logout(self):
        """Выход из системы."""
        self.auth.logout()
        self.user_data = {}
        self.raw_avatar_pixmap = None
        self.status_message.emit("Выход из системы выполнен", 3000)
        self.auth_changed.emit()

    def _load_saved_token(self):
        """Загрузка сохраненного токена авторизации."""
        self.token_validate_worker = TokenValidateWorker(self.auth)
        self.token_validate_worker.token_validated.connect(self._on_token_validated)
        self.token_validate_worker.finished.connect(self._on_token_worker_finished)
        self.token_validate_worker.start()

    def _on_token_worker_finished(self):
        """Очистка ссылки на завершённый worker."""
        self.token_validate_worker = None

    def _on_token_validated(self, success: bool, user_data: dict, message: str):
        """Обработка результатов проверки токена."""
        if success:
            self.user_data = user_data
            if message:
                self.status_message.emit(message, 3000)
            self.auth_changed.emit()
        else:
            if message:
                self.status_message.emit(message, 5000)

    def show_auth_menu(self, button: QPushButton):
        """Показывает всплывающее меню в зависимости от состояния авторизации."""
        menu = QMenu(self.parent_widget)
        menu.setObjectName("authMenu")

        if self.is_authenticated():
            self._create_authenticated_menu(menu, button)
        else:
            self._create_unauthenticated_menu(menu)

        menu_width = menu.sizeHint().width()
        button_global_pos = button.mapToGlobal(QPoint(0, 0))

        x = button_global_pos.x() + button.width() - menu_width
        y = button_global_pos.y() + button.height() + 3

        menu.exec(QPoint(x, y))

    def _create_unauthenticated_menu(self, menu: QMenu):
        """Создает меню для неавторизованного пользователя."""
        info_widget = QWidget()
        info_layout = QVBoxLayout(info_widget)
        info_layout.setContentsMargins(10, 10, 10, 10)

        info_text = "<p>Для загрузки некоторого контента требуется авторизация на сайте RanobeLIB.</p>"
        info_label = QLabel(info_text)
        info_label.setWordWrap(True)
        info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info_layout.addWidget(info_label)

        info_action = QWidgetAction(menu)
        info_action.setDefaultWidget(info_widget)
        menu.addAction(info_action)

        button_container = QWidget()
        button_layout = QVBoxLayout(button_container)
        button_layout.setContentsMargins(10, 5, 10, 10)
        button_layout.setSpacing(8)

        login_button = QPushButton("Вход через браузер")
        login_button.setStyleSheet("background-color: #2a82da; color: white; padding: 5px;")
        login_button.setFixedWidth(150)
        login_button.clicked.connect(menu.close)
        login_button.clicked.connect(self.start_auth_process)
        button_layout.addWidget(login_button, 0, Qt.AlignmentFlag.AlignCenter)

        token_button = QPushButton("Ввод токена")
        token_button.setStyleSheet("background-color: #28a745; color: white; padding: 5px;")
        token_button.setFixedWidth(150)
        token_button.clicked.connect(menu.close)
        token_button.clicked.connect(self.start_token_input_process)
        button_layout.addWidget(token_button, 0, Qt.AlignmentFlag.AlignCenter)

        login_action = QWidgetAction(menu)
        login_action.setDefaultWidget(button_container)
        menu.addAction(login_action)

    def _create_authenticated_menu(self, menu: QMenu, button: QPushButton):
        """Создает меню для авторизованного пользователя."""
        user_widget = QWidget()
        user_layout = QVBoxLayout(user_widget)
        user_layout.setContentsMargins(10, 10, 10, 10)
        user_layout.setSpacing(10)
        user_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        avatar_label = QLabel()
        avatar_label.setFixedSize(96, 96)
        avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar_label.setStyleSheet("border: 2px solid #555555; border-radius: 5px;")
        self.load_avatar(avatar_label)
        user_layout.addWidget(avatar_label)

        username_label = QLabel(self.get_username())
        username_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        username_label.setStyleSheet("font-weight: bold; background-color: transparent;")
        user_layout.addWidget(username_label)

        user_action = QWidgetAction(menu)
        user_action.setDefaultWidget(user_widget)
        menu.addAction(user_action)

        button_container = QWidget()
        button_layout = QVBoxLayout(button_container)
        button_layout.setContentsMargins(10, 5, 10, 10)

        logout_button = QPushButton("Выход")
        logout_button.setStyleSheet("background-color: #e74c3c; color: white; padding: 5px;")
        logout_button.setFixedWidth(100)
        logout_button.clicked.connect(self.logout)
        logout_button.clicked.connect(menu.close)

        button_layout.addWidget(logout_button, 0, Qt.AlignmentFlag.AlignCenter)

        logout_action = QWidgetAction(menu)
        logout_action.setDefaultWidget(button_container)
        menu.addAction(logout_action)

    def start_auth_process(self):
        """Запуск процесса авторизации."""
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
                self.auth_worker.auth_finished.connect(self._on_auth_finished)
                self.auth_worker.start()

            dialog.callback_received.connect(on_callback_received)

            if dialog.exec() != QDialog.DialogCode.Accepted and received_callback is None:
                self.status_message.emit("Авторизация отменена пользователем", 3000)
        except ImportError as e:
            self.status_message.emit("Ошибка инициализации окна авторизации. Убедитесь, что установлен PyQt6-WebEngine.", 5000)
            logger.error("Ошибка импорта WebAuthDialog: %s", e)

    def start_token_input_process(self):
        """Запуск процесса авторизации через прямой ввод токена."""
        if self.auth_worker and self.auth_worker.isRunning():
            self.status_message.emit("Процесс авторизации уже запущен", 3000)
            return

        dialog = TokenInputDialog(self.parent_widget)

        def on_token_received(token: str):
            self.status_message.emit("Проверка токена...", 0)
            self.auth_worker = AuthWorker.for_direct_token(self.auth, token)
            self.auth_worker.auth_finished.connect(self._on_auth_finished)
            self.auth_worker.start()

        dialog.token_received.connect(on_token_received)
        dialog.exec()

    def _on_auth_finished(self, success: bool, message: str):
        """Обработка завершения авторизации."""
        if success:
            self.user_data = self.api.get_current_user()
            self.status_message.emit("Авторизация прошла успешно!", 3000)
            self.auth_changed.emit()
        else:
            self.status_message.emit(f"Ошибка авторизации: {message}", 5000)
            QMessageBox.critical(self.parent_widget, "Ошибка авторизации", message)

        self.auth_worker = None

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
        """Обрабатывает (масштабирует, скругляет) и устанавливает аватар на виджет."""
        if not target_widget:
            return

        widget_size = height if height else target_widget.height()
        if widget_size <= 0:
            widget_size = 30

        target_widget.setFixedSize(widget_size, widget_size)

        scaled_pixmap = avatar_pixmap.scaled(
            widget_size,
            widget_size,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        rounded_pixmap = QPixmap(scaled_pixmap.size())
        rounded_pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(rounded_pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(0, 0, scaled_pixmap.width(), scaled_pixmap.height(), 4, 4)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, scaled_pixmap)
        painter.end()

        if isinstance(target_widget, QPushButton):
            target_widget.setEnabled(True)
            target_widget.setText("")
            target_widget.setIcon(QIcon(rounded_pixmap))
            target_widget.setIconSize(QSize(widget_size - 6, widget_size - 6))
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
        if self.raw_avatar_pixmap:
            self._process_and_set_avatar(self.raw_avatar_pixmap, target_widget, on_complete, height)
            return

        avatar_url = self.get_avatar_url()
        if not avatar_url:
            return

        if isinstance(target_widget, QPushButton):
            target_widget.setText("…")
            if height:
                target_widget.setFixedSize(height, height)
            target_widget.setEnabled(False)

        self.avatar_worker = AvatarLoader(avatar_url, self.api)

        def on_avatar_loaded(avatar_pixmap: QPixmap):
            """Обработка успешной загрузки аватара."""
            if not target_widget:
                return

            self.raw_avatar_pixmap = avatar_pixmap
            self._process_and_set_avatar(avatar_pixmap, target_widget, on_complete, height)

        def on_avatar_error(error_message: str):
            """Обработка ошибки загрузки аватара."""
            logger.error("Ошибка загрузки аватара: %s", error_message)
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
                target_widget.setStyleSheet("font-weight: bold;")
                target_widget.setToolTip(f"{username}")

            if on_complete:
                on_complete()

        self.avatar_worker.avatar_loaded.connect(on_avatar_loaded)
        self.avatar_worker.error.connect(on_avatar_error)
        self.avatar_worker.start()

    def configure_auth_button(self, button: QPushButton, input_height: int) -> None:
        """Настройка кнопки авторизации в зависимости от состояния входа."""
        if self.is_authenticated():
            self.load_avatar(button, height=input_height)
        else:
            button.setEnabled(True)
            button.setText("")

            base64_icon = "iVBORw0KGgoAAAANSUhEUgAAACgAAAAoCAYAAACM/rhtAAAACXBIWXMAAAsTAAALEwEAmpwYAAAB60lEQVR4nO2WPUtcQRSGV1dtNohoKm1NxK+AWmkpliopJHVA8QekMAgqWkWLIEhE0EAKLbVQBH9E7GIiIX40VkJUokJIJI8c9r0w4Me9ce/OtbgvDFxm3nPOw+7MnMlkUqVKlSoD5ICXwBsN+849BrAyYBw456Zsbsw8ScFVAFsO0G9gW8O+A5mnIgnADwL4B0wDlc5aJTCjNdOcb7gG4ErFR+7xvZXnL/DMJ+CECu8B2Xt8WWBf3jGfgGsqOh/BuyDvqh+6fNHgcLyL4J0ODosfunzRjyq6EcG7Ke+iH7p80Vcq+gd4HnKYzGMa8AlYDvxQ4S9A7S2eOmBHnu8W4w1QAF3OhXyqvdYH9OsOPHUu8E6vcA5kN3DM3bK17kTgHMgq9dxt9V8bnzVXlTTcU2AIWAd2gQuNXc0NAjVJgD0BpgQTJvtFJy3GF1w98M0BOAGWgWGgV8O+V7QW6KvFFhuuGfipgpfaZ7mQh+y4vCi2qZj7LWj8R0D7f8R2KCZ4YFQXA/CTCvwCWh8Q3wicKcdS3HAtzvvvdQF5BpXjKta/GphVYmtdpQXkyeqwmN7HCXgQ9nqOKmBUuQ4jB4UkrHGuirYY8nU4+Qo/LMCLOBOSvw0CtcTVa3s0SmLIV+LkS7ZXp0qVKlXm8esa/AZWqgtB6iwAAAAASUVORK5CYII="
            pixmap = QPixmap()
            pixmap.loadFromData(base64.b64decode(base64_icon))
            icon = QIcon(pixmap)
            button.setIcon(icon)

            button_size = input_height
            if button_size <= 0:
                button_size = 30

            button.setFixedSize(button_size, button_size)
            button.setIconSize(QSize(button_size - 8, button_size - 8))

            button.setToolTip("Вы не авторизованы")