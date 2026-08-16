"""
Оркестратор CLI сценария (Runner).
"""

import os
import re
import signal
from typing import Any

from .. import __version__
from ..api import OperationCancelledError, RanobeLibAPI
from ..auth import RanobeLibAuth
from ..branches import get_formatted_branches_with_teams
from ..cache import ChapterCache
from ..creators import CREATORS
from ..download_service import DownloadRequest, DownloadService
from ..img import ImageHandler
from ..parser import RanobeLibParser
from ..settings import settings
from . import ui
from .models import OutputMode, SettingsChanges


def handle_authentication(auth: RanobeLibAuth) -> None:
    """Обработка процесса аутентификации в консольном интерфейсе."""
    token_data = auth.load_token()
    user_info = None

    if token_data and "access_token" in token_data:
        auth.api.set_token(token_data["access_token"])
        user_info = auth.validate_token()
        if user_info:
            ui.print_auth_success(user_info.get("username", "Пользователь"))
            return

        ui.print_auth_invalid()
        if "refresh_token" in token_data and auth.refresh_token():
            user_info = auth.validate_token()
            if user_info:
                ui.print_auth_success(user_info.get("username", "Пользователь"))
                return

    if ui.prompt_auth_choice():
        if auth.authorize_with_cli():
            user_info = auth.validate_token()
            if user_info:
                ui.print_auth_success(user_info.get("username", "Пользователь"))
    else:
        ui.print_auth_declined()


def apply_settings_changes(changes: SettingsChanges, cache: ChapterCache) -> None:
    """Применение собранных изменений настроек и обработка побочных эффектов."""
    for key, value in changes.bool_settings.items():
        settings.set(key, value)

    if changes.clear_cache:
        try:
            cache.clear_all_cache()
            ui.print_status("✅ Кэш очищен")
        except Exception as e:
            ui.print_error(f"Не удалось очистить кэш: {e}")

    if changes.save_directory is not None:
        new_dir = changes.save_directory
        if os.path.isfile(new_dir):
            ui.print_error(f"'{new_dir}' является файлом, а не каталогом.")
        else:
            try:
                os.makedirs(new_dir, exist_ok=True)
                settings.set("save_directory", os.path.abspath(new_dir))
                ui.print_status(f"✅ Каталог для сохранения: {os.path.abspath(new_dir)}")
            except Exception as e:
                ui.print_error(f"Не удалось создать каталог: {e}")

    ui.print_status("✅ Настройки сохранены")


def run_cli() -> None:
    """Запуск консольной версии приложения."""
    api = RanobeLibAPI()
    auth = RanobeLibAuth(api)
    parser = RanobeLibParser(api)
    cache = ChapterCache()

    previous_sigint = None
    try:
        image_handler = ImageHandler(api, cache)
        api.set_token_refresh_callback(auth.refresh_token)

        def signal_handler(sig: Any, frame: Any) -> None:
            api.cancel_pending_requests()
            raise OperationCancelledError("Операция отменена пользователем")

        try:
            previous_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, signal_handler)
        except (ValueError, AttributeError):
            pass

        ui.print_header(__version__)
        handle_authentication(auth)
        ui.print_divider()

        ui.show_settings(settings.snapshot().__dict__)

        if ui.ask_change_settings():
            changes = ui.prompt_change_settings(settings.snapshot().__dict__)
            apply_settings_changes(changes, cache)
        ui.print_divider()

        slug = ui.prompt_novel_slug(api.extract_slug_from_url)

        print("🔄 Получение информации о новелле...")
        novel_info = api.get_novel_info(slug)
        if not novel_info.get("id"):
            print(
                "❌ Не удалось загрузить информацию о новелле. Возможно, ссылка некорректна или требуется авторизация."
            )
            return

        title_raw = novel_info.get("rus_name") or novel_info.get("eng_name") or "Без названия"
        title = re.sub(r"\s*\((?:Новелла|Novel)\)\s*$", "", title_raw, flags=re.IGNORECASE).strip()
        print(f"📖 Название: {title}")

        try:
            print("🔄 Получение списка глав...")
            chapters_data = api.get_novel_chapters(slug)
            if not chapters_data:
                if novel_info.get("is_licensed"):
                    print("❌ Доступ ограничен по требованию Правообладателя или РКН")
                else:
                    print("❌ Не удалось загрузить список глав.")
                return

            branches = get_formatted_branches_with_teams(novel_info, chapters_data)
            selected_branch_id = ui.prompt_select_branch(branches, chapters_data)
            if not selected_branch_id:
                return

            available_creators = list(CREATORS.values())
            selection = ui.prompt_select_output_formats(
                available_creators,
                cache_enabled=bool(settings.get("cache_chapters")),
            )

            service = DownloadService(api, parser, image_handler, cache, CREATORS)
            format_ids = tuple(
                getattr(c, "format_name", str(c))
                for c in selection.creators
            )

            ui.print_divider()
            request = DownloadRequest(
                novel_info=novel_info,
                chapters=chapters_data,
                branch_id=selected_branch_id,
                format_ids=format_ids,
                options=settings.snapshot(),
                cache_only=(selection.mode == OutputMode.CACHE_ONLY),
            )

            result = service.execute(request, on_status=print)
            if result.cancelled:
                print("\n⛔️ Прервано пользователем.")

        except OperationCancelledError:
            print("\n⛔️ Прервано пользователем.")

    finally:
        if previous_sigint is not None:
            try:
                signal.signal(signal.SIGINT, previous_sigint)
            except (ValueError, AttributeError):
                pass
        api.close_thread_session()
        cache.close()
