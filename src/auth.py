"""
Модуль для аутентификации в API RanobeLIB
"""

import base64
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import os
import secrets
from typing import Any, Dict, Mapping, Optional
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
import keyring
import keyring.errors
import requests

from .api import OperationCancelledError, RanobeLibAPI
from .settings import USER_DATA_DIR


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


class RanobeLibAuth:
    """Класс для работы с аутентификацией в API RanobeLIB"""

    def __init__(self, api: RanobeLibAPI):
        self.api = api
        self.keyring_service = "ranobelib-downloader"
        self.keyring_username = "auth_token"
        self.fallback_token_path = os.path.join(USER_DATA_DIR, "auth.enc")
        self.legacy_token_path = os.path.join(USER_DATA_DIR, "auth.json")
        self._ephemeral_fernet_key: Optional[bytes] = None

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
            "state": state
        }

    def finish_authorization(self, auth_data: Dict[str, str]) -> Optional[str]:
        """Завершает процесс авторизации, обменивая код на токен."""
        code = auth_data.get("code")
        secret = auth_data.get("secret")
        redirect_uri = auth_data.get("redirect_uri")

        if not all([code, secret, redirect_uri]):
            raise ValueError("Отсутствуют необходимые данные для завершения авторизации.")

        token_data = self._exchange_code_for_token(code, secret, redirect_uri)  # type: ignore
        if token_data and "access_token" in token_data:
            self.api.set_token(token_data["access_token"])
            self.save_token(token_data)
            print("✅ Токен успешно получен")
            return token_data["access_token"]
        else:
            print("⚠️ Ответ не содержит access_token")
            return None

    def login_with_direct_token(self, token: str) -> Optional[str]:
        """Прямая авторизация по готовому токену."""
        self.api.set_token(token)
        if self.validate_token():
            self.save_token({"access_token": token})
            print("✅ Токен успешно сохранён")
            return token
        else:
            print("⚠️ Введенный токен недействителен")
            self.api.clear_token()
            return None

    def get_auth_code_via_cli(self) -> Optional[Dict[str, str]]:
        """Получение кода авторизации через консоль (копирование ссылки)."""
        auth_details = self.generate_auth_details()
        challenge_url = auth_details["url"]
        
        print("\n" + "═" * 60)
        print("🔐 АВТОРИЗАЦИЯ")
        print("\nСпособ 1 (Токен напрямую - Рекомендуется):")
        print("1. Зайдите на сайт https://ranobelib.me и авторизуйтесь.")
        print("2. Откройте Инструменты разработчика (F12) -> вкладка Network (Сеть).")
        print("3. Включите фильтр 'Fetch/XHR' и обновите страницу (F5).")
        print("4. Кликните на любой успешный GET запрос (например, 'me' или 'count').")
        print("5. В разделе Request Headers (Заголовки запроса) найдите 'Authorization: Bearer <ваш-токен>'.")
        print("6. Скопируйте этот длинный токен (всё что идет после слова Bearer) и вставьте ниже.")
        
        print("\nСпособ 2 (Перехват ссылки с кодом):")
        print("1. Откройте Инструменты разработчика (F12) -> вкладка Network (Сеть).")
        print("2. Включите 'Preserve log / Persist Logs' (Сохранять журнал / Непрерывные логи).")
        print(f"3. Откройте ссылку:\n   {challenge_url}")
        print("4. После авторизации найдите в списке запрос 'callback?code=' и скопируйте его URL.")
        print("═" * 60 + "\n")

        user_input = input("🔗 Вставьте токен ИЛИ ссылку с кодом: ").strip()
        if not user_input:
            print("ℹ️ Авторизация отменена.")
            return None

        if user_input.lower().startswith("bearer "):
            user_input = user_input[7:].strip()

        if "://" not in user_input and "code=" not in user_input and len(user_input) > 40:
            return {"direct_token": user_input}

        code = user_input
        if "code=" in user_input:
            try:
                parsed_url = urlparse(user_input)
                query_params = parse_qs(parsed_url.query)
                extracted_code = query_params.get("code", [None])[0]
                if extracted_code:
                    code = extracted_code
            except Exception:
                pass
        
        auth_details["code"] = code
        return auth_details

    def authorize_with_cli(self) -> Optional[str]:
        """Консольный процесс авторизации."""
        auth_data = self.get_auth_code_via_cli()
        if not auth_data:
            return None
            
        if "direct_token" in auth_data:
            return self.login_with_direct_token(auth_data["direct_token"])

        return self.finish_authorization(auth_data)

    def _keyring_chunk_count(self) -> int:
        """Получение количества сохраненных чанков из keyring."""
        try:
            raw = keyring.get_password(self.keyring_service, f"{self.keyring_username}_count")
            return int(raw) if raw else 0
        except Exception:
            return 0

    def save_token(self, token_data: Dict[str, Any], skip_keyring: bool = False) -> None:
        """Сохранение данных аутентификации (keyring с фолбэком на файл)."""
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
                print(f"⚠️ Не удалось сохранить токен в keyring (используем фолбэк): {e}")

        if not saved_to_keyring:
            try:
                fernet = self._get_fernet()
                encrypted_data = fernet.encrypt(json.dumps(token_data).encode("utf-8"))
                with open(self.fallback_token_path, "wb") as f:
                    f.write(encrypted_data)
            except Exception as e:
                print(f"⚠️ Фолбэк также не удался. Не удалось сохранить токен в зашифрованный файл: {e}")

    def logout(self) -> None:
        """Выход из системы: удаление токена из всех хранилищ."""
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
            print("🗑️ Токен удален из keyring (если был).")
        except Exception as e:
            print(f"⚠️ Ошибка при удалении токена из keyring: {e}")

        for path in [self.fallback_token_path, self.legacy_token_path]:
            if os.path.exists(path):
                try:
                    os.remove(path)
                    print(f"🗑️ Файл токена ({os.path.basename(path)}) удален.")
                except OSError as e:
                    print(f"⚠️ Не удалось удалить файл токена {os.path.basename(path)}: {e}")

    def load_token(self) -> Optional[Dict[str, Any]]:
        """Загрузка данных аутентификации (keyring -> фолбэк-файл)."""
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
                        print("⚠️ Данные токена в keyring повреждены (ошибка JSON).")
                        token_data = None
                else:
                    print(f"⚠️ Прочитано {chunks_read} чанков из {count}. Токен повреждён.")
                    token_data = None
                    
                if token_data is None:
                    print("🧹 Очистка поврежденных данных из keyring...")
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
            print(f"⚠️ Ошибка доступа к keyring при загрузке: {e}")

        if not token_data:
            if os.path.exists(self.fallback_token_path):
                try:
                    with open(self.fallback_token_path, "rb") as f:
                        encrypted_data = f.read()
                    fernet = self._get_fernet()
                    decrypted_data = fernet.decrypt(encrypted_data)
                    token_data = json.loads(decrypted_data.decode("utf-8"))
                except Exception as e:
                    print(f"⚠️ Не удалось расшифровать токен из файла: {e}")

            if not token_data and os.path.exists(self.legacy_token_path):
                try:
                    with open(self.legacy_token_path, "r", encoding="utf-8") as f:
                        token_data = json.load(f)
                        
                    if token_data:
                        try:
                            self.save_token(token_data)
                            os.remove(self.legacy_token_path)
                            print("✅ Токен успешно мигрирован и старый файл удален.")
                        except Exception as e:
                            print(f"⚠️ Миграция не удалась: {e}")
                except (OSError, json.JSONDecodeError) as e:
                    print(f"⚠️ Не удалось загрузить токен из старого файла: {e}")

        return token_data

    def refresh_token(self, expected_epoch: Optional[int] = None) -> bool:
        """Обновление access-токена с помощью refresh-токена."""
        if expected_epoch is None:
            expected_epoch = self.api.get_auth_epoch()

        return self._refresh_token_detailed(expected_epoch) == TokenRefreshStatus.SUCCESS

    def _refresh_token_detailed(self, expected_epoch: Optional[int] = None) -> TokenRefreshStatus:
        """Детальное обновление access токена с возвратом статуса."""
        if expected_epoch is None:
            expected_epoch = self.api.get_auth_epoch()

        token_data = self.load_token()
        if not token_data or "refresh_token" not in token_data:
            return TokenRefreshStatus.INVALID_CREDENTIALS

        refresh_token_str = token_data["refresh_token"]

        print("🔄 Обновление токена...")
        token_url = "https://api.cdnlibs.org/api/auth/oauth/token"
        payload = {
            "grant_type": "refresh_token",
            "client_id": 1,
            "refresh_token": refresh_token_str,
        }
        session = self.api.session
        headers = dict(session.headers)

        try:
            old_auth = session.auth
            session.auth = None
            try:
                response = session.post(token_url, json=payload, headers=headers, timeout=10)
            finally:
                session.auth = old_auth

            if response.status_code in (400, 401, 403):
                print("⚠️ Refresh-токен недействителен. Требуется повторная авторизация.")
                return TokenRefreshStatus.INVALID_CREDENTIALS

            if response.status_code in (408, 429) or response.status_code >= 500:
                return TokenRefreshStatus.TEMPORARILY_UNAVAILABLE

            response.raise_for_status()
            new_token_data = response.json()

            if "access_token" in new_token_data:
                print("✅ Токен успешно обновлён")
                if not self.api.set_token(new_token_data["access_token"], expected_epoch=expected_epoch):
                    print("⚠️ Токен отклонен: состояние авторизации изменилось (вероятно выход из аккаунта).")
                    return TokenRefreshStatus.AUTH_STATE_CHANGED
                self.save_token(new_token_data)
                return TokenRefreshStatus.SUCCESS
            else:
                print("⚠️ Ответ при обновлении токена не содержит access_token")
                return TokenRefreshStatus.INVALID_CREDENTIALS
        except OperationCancelledError:
            raise
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else 0
            if status in (400, 401, 403):
                return TokenRefreshStatus.INVALID_CREDENTIALS
            return TokenRefreshStatus.TEMPORARILY_UNAVAILABLE
        except requests.exceptions.RequestException as e:
            print(f"⚠️ Не удалось обновить токен: {e}")
            return TokenRefreshStatus.TEMPORARILY_UNAVAILABLE
        except Exception as e:
            print(f"⚠️ Ошибка при обновлении токена: {e}")
            return TokenRefreshStatus.TEMPORARILY_UNAVAILABLE

    def validate_token(self) -> Optional[Dict[str, Any]]:
        """Проверка действительности токена. Возвращает данные пользователя в случае успеха."""
        user_data = self.api.get_current_user()

        if isinstance(user_data, dict) and "id" in user_data:
            return user_data
        return None

    def restore_saved_session(self) -> AuthRestoreResult:
        """Восстановление сохранённой сессии пользователя."""
        token_data = self.load_token()
        if not token_data or not isinstance(token_data, dict) or "access_token" not in token_data:
            return AuthRestoreResult(status=AuthRestoreStatus.NO_SAVED_SESSION)

        self.api.set_token(token_data["access_token"])

        need_refresh = False
        try:
            user_info = self.api.get_current_user(raise_on_error=True, auto_refresh=False)
            if isinstance(user_info, dict) and "id" in user_info:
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
                refresh_status = self._refresh_token_detailed()
                if refresh_status == TokenRefreshStatus.SUCCESS:
                    try:
                        user_info = self.api.get_current_user(raise_on_error=True, auto_refresh=False)
                        if isinstance(user_info, dict) and "id" in user_info:
                            return AuthRestoreResult(
                                status=AuthRestoreStatus.AUTHENTICATED,
                                user_info=user_info,
                                refreshed=True,
                            )
                        self.api.clear_token()
                        return AuthRestoreResult(status=AuthRestoreStatus.INVALID_CREDENTIALS)
                    except OperationCancelledError:
                        raise
                    except requests.exceptions.HTTPError as e:
                        status_code = e.response.status_code if e.response is not None else 0
                        if status_code in (401, 403):
                            self.api.clear_token()
                            return AuthRestoreResult(status=AuthRestoreStatus.INVALID_CREDENTIALS)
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

            self.api.clear_token()
            return AuthRestoreResult(status=AuthRestoreStatus.INVALID_CREDENTIALS)

        self.api.clear_token()
        return AuthRestoreResult(status=AuthRestoreStatus.INVALID_CREDENTIALS)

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
        token_url = "https://api.cdnlibs.org/api/auth/oauth/token"
        payload = {
            "grant_type": "authorization_code",
            "client_id": 1,
            "redirect_uri": redirect_uri,
            "code_verifier": secret,
            "code": code,
        }
        headers = dict(self.api.session.headers)

        try:
            response = self.api.session.post(token_url, json=payload, headers=headers, timeout=10)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            print(f"⚠️ Не удалось получить токен: {e}")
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
                print(f"⚠️ Не удалось создать файл секрета: {e}")
                self._ephemeral_fernet_key = key
                return Fernet(key)
        else:
            try:
                with open(secret_path, "rb") as f:
                    key = f.read().strip()
            except OSError as e:
                print(f"⚠️ Не удалось прочитать файл секрета: {e}")
                key = Fernet.generate_key()
                self._ephemeral_fernet_key = key
                
        return Fernet(key) 