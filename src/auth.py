"""
Модуль для аутентификации в API RanobeLIB
"""

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Mapping, Optional
from urllib.parse import parse_qs, urlparse

import keyring
import keyring.errors
import requests
from cryptography.fernet import Fernet
from requests.auth import AuthBase

from .api import OperationCancelledError, RanobeLibAPI
from .settings import USER_DATA_DIR

logger = logging.getLogger(__name__)

OAUTH_TOKEN_URL = "https://api.cdnlibs.org/api/auth/oauth/token"


class NoAuthorization(AuthBase):
    """Сбрасывает заголовок Authorization для запроса."""

    def __call__(self, request):
        request.headers.pop("Authorization", None)
        return request


class OAuthRedirectRejected(requests.exceptions.RequestException):
    """Исключение при попытке редиректа на эндпоинте OAuth."""
    pass


class AuthError(Exception):
    """Базовое исключение для ошибок аутентификации."""
    pass


class OAuthError(AuthError):
    """Ошибка OAuth провайдера."""

    def __init__(self, error: str, description: Optional[str] = None):
        self.error = error
        self.description = description
        super().__init__(f"{error}: {description}" if description else error)


class OAuthStateMismatchError(AuthError):
    """Несовпадение параметра OAuth state (возможная CSRF атака)."""
    pass


class TokenRefreshStatus(str, Enum):
    """Статус попытки обновления токена."""

    SUCCESS = "success"
    INVALID_CREDENTIALS = "invalid_credentials"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"
    AUTH_STATE_CHANGED = "auth_state_changed"


class AuthRestoreStatus(str, Enum):
    """Статус результата восстановления сессии."""

    AUTHENTICATED = "authenticated"
    NO_SAVED_SESSION = "no_saved_session"
    INVALID_CREDENTIALS = "invalid_credentials"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"
    AUTH_STATE_CHANGED = "auth_state_changed"


@dataclass(frozen=True)
class AuthRestoreResult:
    """Результат восстановления сохранённой сессии."""

    status: AuthRestoreStatus
    user_info: Optional[Mapping[str, Any]] = None
    refreshed: bool = False
    error_message: Optional[str] = None

    @property
    def authenticated(self) -> bool:
        return self.status == AuthRestoreStatus.AUTHENTICATED


@dataclass(frozen=True)
class OAuthCallback:
    """Результат разбора OAuth callback."""

    code: Optional[str] = None
    state: Optional[str] = None
    error: Optional[str] = None
    error_description: Optional[str] = None


def normalize_direct_token(token: str) -> str:
    """Удаление префикса Bearer и лишних пробелов из токена."""
    if not isinstance(token, str):
        raise TypeError(f"Токен должен быть строкой, получено: {type(token).__name__}")
    cleaned = token.strip()
    if not cleaned:
        return ""
    if cleaned.lower().startswith("bearer"):
        remainder = cleaned[6:]
        if not remainder or remainder[0].isspace():
            return remainder.lstrip()
    return cleaned


def parse_oauth_callback(value: str) -> OAuthCallback:
    """Разбор OAuth callback из URL, query-строки или сырого кода."""
    if not isinstance(value, str):
        return OAuthCallback()
    raw = value.strip()
    if not raw:
        return OAuthCallback()

    if "?" in raw or "&" in raw or "=" in raw or "://" in raw or raw.startswith("/"):
        try:
            parsed_url = urlparse(raw)
            query = parsed_url.query
            if not query and ("=" in raw or "&" in raw):
                query = raw.lstrip("?")
            params = parse_qs(query)
            code = params.get("code", [None])[0]
            state = params.get("state", [None])[0]
            error = params.get("error", [None])[0]
            error_desc = params.get("error_description", [None])[0]
            return OAuthCallback(
                code=code,
                state=state,
                error=error,
                error_description=error_desc,
            )
        except Exception:
            return OAuthCallback()

    if " " in raw or "/" in raw:
        return OAuthCallback()
    return OAuthCallback(code=raw)


class RanobeLibAuth:
    """Класс для работы с аутентификацией в API RanobeLIB"""

    def __init__(self, api: RanobeLibAPI):
        self.api = api
        self.keyring_service = "ranobelib-downloader"
        self.keyring_username = "auth_token"
        self.fallback_token_path = os.path.join(USER_DATA_DIR, "auth.enc")
        self.legacy_token_path = os.path.join(USER_DATA_DIR, "auth.json")
        self._ephemeral_fernet_key: Optional[bytes] = None
        self._session_lock = threading.RLock()

    def generate_auth_details(self) -> Dict[str, str]:
        """Генерация данных для авторизации (URL, секрет и др.)."""
        secret = self._generate_random_string(128)
        state = self._generate_random_string(40)
        redirect_uri = f"{self.api.site_url}/ru/front/auth/oauth/callback"
        challenge = self._code_challenge(secret)

        challenge_url = (
            "https://auth.lib.social/auth/oauth/authorize?scope=&client_id=1&response_type=code"
            f"&redirect_uri={redirect_uri}&state={state}&code_challenge={challenge}"
            "&code_challenge_method=S256&prompt=consent"
        )

        return {
            "url": challenge_url,
            "secret": secret,
            "redirect_uri": redirect_uri,
            "state": state,
        }

    def complete_oauth_callback(
        self,
        auth_details: Mapping[str, str],
        callback: OAuthCallback,
    ) -> Optional[str]:
        """Завершает OAuth авторизацию с валидацией OAuthCallback и state."""
        if callback.error:
            raise OAuthError(callback.error, callback.error_description)

        code = callback.code
        secret = auth_details.get("secret")
        redirect_uri = auth_details.get("redirect_uri")
        expected_state = auth_details.get("state")

        if not all([code, secret, redirect_uri]):
            raise ValueError("Отсутствуют необходимые данные для завершения авторизации.")

        if not expected_state or not callback.state or not secrets.compare_digest(callback.state, expected_state):
            raise OAuthStateMismatchError("Несовпадение OAuth state: возможна попытка подмены запроса.")

        start_epoch = self.api.get_auth_epoch()
        token_data = self._exchange_code_for_token(code, secret, redirect_uri)  # type: ignore
        if token_data and "access_token" in token_data:
            with self._session_lock:
                if not self.api.switch_token(token_data["access_token"], expected_epoch=start_epoch):
                    logger.warning("Токен отклонен: состояние авторизации изменилось во время OAuth обмена")
                    return None
                self.save_token(token_data)
                logger.info("Успешно получен access_token по OAuth callback")
                return token_data["access_token"]
        return None

    def login_with_direct_token(self, token: str) -> Optional[str]:
        """Прямая авторизация по готовому токену."""
        normalized = normalize_direct_token(token)
        if not normalized:
            return None

        start_epoch = self.api.get_auth_epoch()
        if not self.validate_token(normalized, auto_refresh=False):
            logger.warning("Введенный прямой токен недействителен")
            return None

        with self._session_lock:
            if not self.api.switch_token(normalized, expected_epoch=start_epoch):
                logger.warning("Токен отклонен: состояние авторизации изменилось во время валидации")
                return None

            self.save_token({"access_token": normalized})
            logger.info("Прямой токен успешно валидирован и сохранён")
            return normalized

    def _keyring_chunk_count(self) -> int:
        """Получение количества сохраненных чанков из keyring."""
        try:
            raw = keyring.get_password(self.keyring_service, f"{self.keyring_username}_count")
            return int(raw) if raw else 0
        except Exception:
            return 0

    def save_token(self, token_data: Dict[str, Any], skip_keyring: bool = False) -> None:
        """Сохранение данных аутентификации (keyring с фолбэком на файл)."""
        with self._session_lock:
            saved_to_keyring = False
            if not skip_keyring:
                try:
                    token_json = json.dumps(token_data)
                    chunk_size = 1000
                    chunks = [token_json[i:i + chunk_size] for i in range(0, len(token_json), chunk_size)]

                    old_count = self._keyring_chunk_count()

                    for i, chunk in enumerate(chunks):
                        keyring.set_password(self.keyring_service, f"{self.keyring_username}_{i}", chunk)

                    keyring.set_password(self.keyring_service, f"{self.keyring_username}_count", str(len(chunks)))

                    saved_to_keyring = True

                    for i in range(len(chunks), old_count):
                        try:
                            keyring.delete_password(self.keyring_service, f"{self.keyring_username}_{i}")
                        except Exception:
                            pass
                except Exception as e:
                    logger.warning("Не удалось сохранить токен в keyring (будет использован фолбэк): %s", e)

            if not saved_to_keyring:
                try:
                    fernet = self._get_fernet()
                    encrypted_data = fernet.encrypt(json.dumps(token_data).encode("utf-8"))
                    with open(self.fallback_token_path, "wb") as f:
                        f.write(encrypted_data)
                except Exception as e:
                    logger.error("Не удалось сохранить токен в зашифрованный файл: %s", e)

    def logout(self) -> None:
        """Выход из системы: удаление токена из всех хранилищ."""
        with self._session_lock:
            self.api.clear_token()

            try:
                try:
                    keyring.delete_password(self.keyring_service, self.keyring_username)
                except keyring.errors.PasswordDeleteError:
                    pass

                old_count = self._keyring_chunk_count()
                for i in range(max(old_count, 0) + 10):
                    try:
                        keyring.delete_password(self.keyring_service, f"{self.keyring_username}_{i}")
                    except keyring.errors.PasswordDeleteError:
                        pass
                try:
                    keyring.delete_password(self.keyring_service, f"{self.keyring_username}_count")
                except keyring.errors.PasswordDeleteError:
                    pass
                logger.info("Токен удален из keyring")
            except Exception as e:
                logger.warning("Ошибка при удалении токена из keyring: %s", e)

            for path in [self.fallback_token_path, self.legacy_token_path]:
                if os.path.exists(path):
                    try:
                        os.remove(path)
                        logger.info("Файл токена удален: %s", os.path.basename(path))
                    except OSError as e:
                        logger.warning("Не удалось удалить файл токена %s: %s", os.path.basename(path), e)

    def load_token(self) -> Optional[Dict[str, Any]]:
        """Загрузка данных аутентификации (keyring -> фолбэк-файл)."""
        with self._session_lock:
            token_data = None

            try:
                count = self._keyring_chunk_count()
                if count > 0:
                    token_json = ""
                    chunks_read = 0
                    for i in range(count):
                        chunk = keyring.get_password(self.keyring_service, f"{self.keyring_username}_{i}")
                        if chunk is not None:
                            token_json += chunk
                            chunks_read += 1

                    if chunks_read == count and token_json:
                        try:
                            token_data = json.loads(token_json)
                        except json.JSONDecodeError:
                            logger.warning("Данные токена в keyring повреждены (ошибка JSON)")
                            token_data = None
                    else:
                        logger.warning("Прочитано %s чанков из %s. Токен повреждён.", chunks_read, count)
                        token_data = None

                    if token_data is None:
                        logger.info("Очистка поврежденных данных из keyring")
                        for i in range(count + 10):
                            try:
                                keyring.delete_password(self.keyring_service, f"{self.keyring_username}_{i}")
                            except keyring.errors.PasswordDeleteError:
                                pass
                        try:
                            keyring.delete_password(self.keyring_service, f"{self.keyring_username}_count")
                        except keyring.errors.PasswordDeleteError:
                            pass
            except Exception as e:
                logger.warning("Ошибка доступа к keyring при загрузке: %s", e)

            if not token_data:
                if os.path.exists(self.fallback_token_path):
                    try:
                        with open(self.fallback_token_path, "rb") as f:
                            encrypted_data = f.read()
                        fernet = self._get_fernet()
                        decrypted_data = fernet.decrypt(encrypted_data)
                        token_data = json.loads(decrypted_data.decode("utf-8"))
                    except Exception as e:
                        logger.warning("Не удалось расшифровать токен из файла: %s", e)

                if not token_data and os.path.exists(self.legacy_token_path):
                    try:
                        with open(self.legacy_token_path, "r", encoding="utf-8") as f:
                            token_data = json.load(f)

                        if token_data:
                            try:
                                self.save_token(token_data)
                                os.remove(self.legacy_token_path)
                                logger.info("Токен успешно мигрирован из старого файла")
                            except Exception as e:
                                logger.warning("Миграция устаревшего файла токена не удалась: %s", e)
                    except (OSError, json.JSONDecodeError) as e:
                        logger.warning("Не удалось загрузить токен из старого файла: %s", e)

            return token_data

    def refresh_token(self, expected_epoch: Optional[int] = None) -> bool:
        """Обновление access-токена с помощью refresh-токена."""
        return self._refresh_token_detailed(expected_epoch) == TokenRefreshStatus.SUCCESS

    def _post_oauth_token(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        """Безопасный POST-запрос к эндпоинту OAuth токенов."""
        response = self.api.session.post(
            OAUTH_TOKEN_URL,
            json=payload,
            auth=NoAuthorization(),
            timeout=(5, 10),
            allow_redirects=False,
        )
        try:
            if 300 <= response.status_code < 400:
                raise OAuthRedirectRejected(f"OAuth redirect rejected: HTTP {response.status_code}")
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise requests.exceptions.RequestException(
                    "Invalid OAuth token response: expected JSON object"
                )
            return data
        finally:
            response.close()

    def _refresh_token_detailed(self, expected_epoch: Optional[int] = None) -> TokenRefreshStatus:
        """Детальное обновление access токена с возвратом статуса."""
        with self._session_lock:
            current_epoch = self.api.get_auth_epoch()
            if expected_epoch is not None and expected_epoch != current_epoch:
                logger.warning(
                    "Refresh отклонен: переданная эпоха устарела до начала запроса (%s != %s)",
                    expected_epoch,
                    current_epoch,
                )
                return TokenRefreshStatus.AUTH_STATE_CHANGED

            target_epoch = expected_epoch if expected_epoch is not None else current_epoch
            token_data = self.load_token()

        if not token_data or "refresh_token" not in token_data:
            return TokenRefreshStatus.INVALID_CREDENTIALS

        refresh_token_str = token_data["refresh_token"]

        logger.info("Запрос на обновление access-токена через refresh-токен")
        payload = {
            "grant_type": "refresh_token",
            "client_id": 1,
            "refresh_token": refresh_token_str,
        }

        try:
            new_token_data = self._post_oauth_token(payload)

            if isinstance(new_token_data, dict) and "access_token" in new_token_data:
                logger.info("Access-токен успешно обновлён")
                with self._session_lock:
                    if not self.api.set_token(new_token_data["access_token"], expected_epoch=target_epoch):
                        logger.warning("Токен отклонен: состояние авторизации изменилось во время обновления")
                        return TokenRefreshStatus.AUTH_STATE_CHANGED
                    if "refresh_token" not in new_token_data and "refresh_token" in token_data:
                        new_token_data["refresh_token"] = token_data["refresh_token"]
                    self.save_token(new_token_data)
                    return TokenRefreshStatus.SUCCESS
            else:
                logger.warning("Ответ сервера не содержит access_token")
                return TokenRefreshStatus.INVALID_CREDENTIALS
        except OperationCancelledError:
            raise
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else 0
            if status in (400, 401, 403):
                logger.warning("Refresh-токен недействителен (HTTP %s)", status)
                return TokenRefreshStatus.INVALID_CREDENTIALS
            logger.warning("Сервер авторизации временно недоступен (HTTP %s)", status)
            return TokenRefreshStatus.TEMPORARILY_UNAVAILABLE
        except requests.exceptions.RequestException as e:
            logger.warning("Сетевая ошибка при обновлении токена: %s", e)
            return TokenRefreshStatus.TEMPORARILY_UNAVAILABLE
        except Exception as e:
            logger.warning("Ошибка при обновлении токена: %s", e)
            return TokenRefreshStatus.TEMPORARILY_UNAVAILABLE

    def validate_token(
        self,
        token: Optional[str] = None,
        *,
        auto_refresh: bool = True,
        raise_on_error: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Проверка действительности токена. Возвращает данные пользователя в случае успеха."""
        try:
            user_data = self.api.get_current_user(
                raise_on_error=True,
                auto_refresh=auto_refresh if token is None else False,
                token=token,
            )
        except OperationCancelledError:
            raise
        except requests.exceptions.HTTPError as exc:
            if exc.response is not None and exc.response.status_code in (401, 403):
                return None
            if raise_on_error:
                raise
            logger.warning("HTTP ошибка при проверке токена: %s", exc)
            return None
        except requests.exceptions.RequestException as exc:
            if raise_on_error:
                raise
            logger.warning("Сетевая ошибка при проверке токена: %s", exc)
            return None

        if isinstance(user_data, dict) and "id" in user_data:
            return user_data
        return None

    def restore_saved_session(self) -> AuthRestoreResult:
        """Восстановление сохранённой сессии пользователя."""
        with self._session_lock:
            start_epoch = self.api.get_auth_epoch()
            token_data = self.load_token()

        if not token_data or not isinstance(token_data, dict) or "access_token" not in token_data:
            return AuthRestoreResult(status=AuthRestoreStatus.NO_SAVED_SESSION)

        saved_token = token_data["access_token"]
        need_refresh = False

        try:
            user_info = self.api.get_current_user(
                raise_on_error=True,
                auto_refresh=False,
                token=saved_token,
            )
            if isinstance(user_info, dict) and "id" in user_info:
                with self._session_lock:
                    current_saved = self.load_token()
                    current_saved_token = current_saved.get("access_token") if isinstance(current_saved, dict) else None
                    active_token = self.api.get_token()
                    if current_saved_token != saved_token or (active_token is not None and active_token != saved_token):
                        logger.warning("Восстановление сессии отклонено: активный или сохраненный токен обновился во время проверки")
                        return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)

                    if not self.api.set_token(saved_token, expected_epoch=start_epoch, bump_epoch=False):
                        logger.warning("Восстановление сессии отклонено: состояние авторизации изменилось")
                        return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)
                    return AuthRestoreResult(
                        status=AuthRestoreStatus.AUTHENTICATED,
                        user_info=user_info,
                        refreshed=False,
                    )
            need_refresh = True
        except OperationCancelledError:
            raise
        except requests.exceptions.HTTPError as e:
            status_code = e.response.status_code if e.response is not None else 0
            if status_code in (401, 403):
                need_refresh = True
            else:
                return AuthRestoreResult(
                    status=AuthRestoreStatus.TEMPORARILY_UNAVAILABLE,
                    error_message=str(e),
                )
        except requests.exceptions.RequestException as e:
            return AuthRestoreResult(
                status=AuthRestoreStatus.TEMPORARILY_UNAVAILABLE,
                error_message=str(e),
            )
        except Exception as e:
            return AuthRestoreResult(
                status=AuthRestoreStatus.TEMPORARILY_UNAVAILABLE,
                error_message=str(e),
            )

        if need_refresh:
            if "refresh_token" in token_data:
                refresh_status = self._refresh_token_detailed(expected_epoch=start_epoch)
                if refresh_status == TokenRefreshStatus.SUCCESS:
                    with self._session_lock:
                        refreshed_epoch = self.api.get_auth_epoch()
                        refreshed_token = self.api.get_token()
                        refreshed_gen = self.api.get_token_generation()
                        if refreshed_epoch != start_epoch or not refreshed_token:
                            logger.warning("Сессия изменилась сразу после refresh")
                            return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)

                    try:
                        user_info = self.api.get_current_user(
                            raise_on_error=True,
                            auto_refresh=False,
                            token=refreshed_token,
                        )
                        if isinstance(user_info, dict) and "id" in user_info:
                            with self._session_lock:
                                if (
                                    self.api.get_auth_epoch() != refreshed_epoch
                                    or self.api.get_token() != refreshed_token
                                    or self.api.get_token_generation() != refreshed_gen
                                ):
                                    logger.warning("Сессия изменилась после refresh во время проверки профиля")
                                    return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)
                                return AuthRestoreResult(
                                    status=AuthRestoreStatus.AUTHENTICATED,
                                    user_info=user_info,
                                    refreshed=True,
                                )
                        with self._session_lock:
                            if (
                                self.api.get_auth_epoch() == refreshed_epoch
                                and self.api.get_token() == refreshed_token
                                and self.api.get_token_generation() == refreshed_gen
                            ):
                                self.api.clear_token()
                                return AuthRestoreResult(status=AuthRestoreStatus.INVALID_CREDENTIALS)
                            return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)
                    except OperationCancelledError:
                        raise
                    except requests.exceptions.HTTPError as e:
                        status_code = e.response.status_code if e.response is not None else 0
                        if status_code in (401, 403):
                            with self._session_lock:
                                if (
                                    self.api.get_auth_epoch() == refreshed_epoch
                                    and self.api.get_token() == refreshed_token
                                    and self.api.get_token_generation() == refreshed_gen
                                ):
                                    self.api.clear_token()
                                    return AuthRestoreResult(status=AuthRestoreStatus.INVALID_CREDENTIALS)
                                return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)
                        return AuthRestoreResult(
                            status=AuthRestoreStatus.TEMPORARILY_UNAVAILABLE,
                            error_message=str(e),
                        )
                    except requests.exceptions.RequestException as e:
                        return AuthRestoreResult(
                            status=AuthRestoreStatus.TEMPORARILY_UNAVAILABLE,
                            error_message=str(e),
                        )
                    except Exception as e:
                        return AuthRestoreResult(
                            status=AuthRestoreStatus.TEMPORARILY_UNAVAILABLE,
                            error_message=str(e),
                        )
                elif refresh_status == TokenRefreshStatus.TEMPORARILY_UNAVAILABLE:
                    return AuthRestoreResult(status=AuthRestoreStatus.TEMPORARILY_UNAVAILABLE)
                elif refresh_status == TokenRefreshStatus.AUTH_STATE_CHANGED:
                    return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)

            with self._session_lock:
                if self.api.get_auth_epoch() == start_epoch:
                    current_saved = self.load_token()
                    current_saved_token = current_saved.get("access_token") if isinstance(current_saved, dict) else None
                    if current_saved_token == saved_token:
                        self.api.clear_token()
                        return AuthRestoreResult(status=AuthRestoreStatus.INVALID_CREDENTIALS)
                return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)

        with self._session_lock:
            if self.api.get_auth_epoch() == start_epoch:
                current_saved = self.load_token()
                current_saved_token = current_saved.get("access_token") if isinstance(current_saved, dict) else None
                if current_saved_token == saved_token:
                    self.api.clear_token()
                    return AuthRestoreResult(status=AuthRestoreStatus.INVALID_CREDENTIALS)
            return AuthRestoreResult(status=AuthRestoreStatus.AUTH_STATE_CHANGED)

    def _generate_random_string(self, length: int) -> str:
        """Генерация случайной строки из буквенно-цифрового алфавита."""
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
        return "".join(secrets.choice(alphabet) for _ in range(length))

    def _code_challenge(self, verifier: str) -> str:
        """Вычисление code_challenge в соответствии с PKCE (SHA256 + Base64url, без =)"""
        digest = hashlib.sha256(verifier.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(digest).decode("utf-8").rstrip("=")

    def _exchange_code_for_token(
        self, code: str, secret: str, redirect_uri: str
    ) -> Optional[Dict[str, Any]]:
        """Обмен кода авторизации на токен."""
        payload = {
            "grant_type": "authorization_code",
            "client_id": 1,
            "redirect_uri": redirect_uri,
            "code_verifier": secret,
            "code": code,
        }

        try:
            return self._post_oauth_token(payload)
        except requests.exceptions.RequestException as e:
            logger.warning("Не удалось получить токен по коду: %s", e)
            return None

    def _get_fernet(self) -> Fernet:
        """Получение объекта Fernet со случайным секретом для устройства."""
        if self._ephemeral_fernet_key:
            return Fernet(self._ephemeral_fernet_key)

        secret_path = os.path.join(USER_DATA_DIR, ".auth_key")

        if not os.path.exists(secret_path):
            key = Fernet.generate_key()
            try:
                fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with open(fd, "wb") as f:
                    f.write(key)

                if os.name == "nt":
                    try:
                        import ctypes
                        FILE_ATTRIBUTE_HIDDEN = 0x02
                        ctypes.windll.kernel32.SetFileAttributesW(str(secret_path), FILE_ATTRIBUTE_HIDDEN)
                    except Exception:
                        pass
            except OSError as e:
                logger.warning("Не удалось создать файл секрета: %s", e)
                self._ephemeral_fernet_key = key
                return Fernet(key)
        else:
            try:
                with open(secret_path, "rb") as f:
                    key = f.read().strip()
            except OSError as e:
                logger.warning("Не удалось прочитать файл секрета: %s", e)
                key = Fernet.generate_key()
                self._ephemeral_fernet_key = key

        return Fernet(key)
