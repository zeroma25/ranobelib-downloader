"""
Консольный сценарий аутентификации в API RanobeLIB.
"""

from dataclasses import dataclass
from enum import Enum
import logging
from typing import Optional

from ..api import OperationCancelledError
from ..auth import (
    AuthError,
    AuthRestoreResult,
    AuthRestoreStatus,
    OAuthCallback,
    RanobeLibAuth,
    normalize_direct_token,
    parse_oauth_callback,
)
from . import ui

logger = logging.getLogger(__name__)

MIN_DIRECT_TOKEN_LENGTH = 40


class CliAuthInputKind(Enum):
    DIRECT_TOKEN = "direct_token"
    OAUTH_CALLBACK = "oauth_callback"


@dataclass(frozen=True)
class CliAuthInput:
    kind: CliAuthInputKind
    token: Optional[str] = None
    callback: Optional[OAuthCallback] = None


def parse_cli_auth_input(raw_value: str) -> Optional[CliAuthInput]:
    """Разбор пользовательского ввода в консоли."""
    if not isinstance(raw_value, str):
        return None
    raw = raw_value.strip()
    if not raw:
        return None

    if raw.lower().startswith("bearer"):
        token = normalize_direct_token(raw)
        if token:
            return CliAuthInput(kind=CliAuthInputKind.DIRECT_TOKEN, token=token)
        return None

    if "://" in raw or "code=" in raw or "?" in raw or "&" in raw or raw.startswith("/"):
        callback = parse_oauth_callback(raw)
        return CliAuthInput(kind=CliAuthInputKind.OAUTH_CALLBACK, callback=callback)

    if len(raw) > MIN_DIRECT_TOKEN_LENGTH:
        return CliAuthInput(kind=CliAuthInputKind.DIRECT_TOKEN, token=raw)

    if " " not in raw:
        return CliAuthInput(
            kind=CliAuthInputKind.OAUTH_CALLBACK,
            callback=OAuthCallback(code=raw),
        )

    return None


def authorize_with_cli(auth: RanobeLibAuth) -> Optional[str]:
    """Интерактивный процесс консольной авторизации."""
    auth_details = auth.generate_auth_details()
    ui.show_auth_instructions(auth_details["url"])

    user_input = ui.prompt_auth_credentials()
    parsed_input = parse_cli_auth_input(user_input)

    if parsed_input is None:
        ui.print_auth_cancelled()
        return None

    if parsed_input.kind == CliAuthInputKind.DIRECT_TOKEN:
        if parsed_input.token:
            token = auth.login_with_direct_token(parsed_input.token)
            if not token:
                raise AuthError("Введенный токен недействителен")
            return token
        return None

    if parsed_input.kind == CliAuthInputKind.OAUTH_CALLBACK and parsed_input.callback:
        callback = parsed_input.callback
        if (
            callback.code
            and not callback.state
            and not callback.error
            and "://" not in user_input
            and "?" not in user_input
            and "&" not in user_input
            and "=" not in user_input
        ):
            callback = OAuthCallback(
                code=callback.code,
                state=auth_details.get("state"),
                error=callback.error,
                error_description=callback.error_description,
            )

        try:
            token = auth.complete_oauth_callback(auth_details, callback)
            if not token:
                raise AuthError("Не удалось получить токен")
            return token
        except OperationCancelledError:
            raise
        except AuthError as e:
            logger.warning("Ошибка при завершении авторизации: %s", e)
            raise
        except Exception as e:
            logger.warning("Непредвиденная ошибка авторизации: %s", e)
            raise

    return None


def handle_authentication(auth: RanobeLibAuth) -> None:
    """Обработка процесса аутентификации в консольном интерфейсе."""
    try:
        result = auth.restore_saved_session()
    except OperationCancelledError:
        raise
    except Exception as e:
        logger.warning("Ошибка при проверке сохранённой сессии: %s", e)
        result = AuthRestoreResult(status=AuthRestoreStatus.TEMPORARILY_UNAVAILABLE)

    if result.authenticated and result.user_info:
        ui.print_auth_success(result.user_info.get("username", "Пользователь"))
        return

    if result.status == AuthRestoreStatus.INVALID_CREDENTIALS:
        ui.print_auth_invalid()
    elif result.status == AuthRestoreStatus.TEMPORARILY_UNAVAILABLE:
        ui.print_auth_server_unavailable()
    elif result.status == AuthRestoreStatus.AUTH_STATE_CHANGED:
        ui.print_auth_invalid()

    if ui.prompt_auth_choice():
        try:
            token = authorize_with_cli(auth)
            if token:
                user_info = auth.validate_token()
                if user_info and isinstance(user_info, dict) and "username" in user_info:
                    ui.print_auth_success(user_info.get("username", "Пользователь"))
                else:
                    ui.print_auth_failed("Не удалось получить данные профиля")
        except OperationCancelledError:
            raise
        except AuthError as e:
            ui.print_auth_failed(str(e))
        except Exception as e:
            ui.print_auth_failed(str(e))
    else:
        ui.print_auth_declined()
