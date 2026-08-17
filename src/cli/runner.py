"""
Оркестратор CLI сценария (Runner).
"""

import os
import signal
from typing import Any

from .. import __version__
from ..api import OperationCancelledError, RanobeLibAPI
from ..auth import RanobeLibAuth
from ..branches import get_formatted_branches_with_teams
from ..cache import ChapterCache
from ..creators import CREATORS
from ..download_service import DownloadRequest, DownloadResult, DownloadService
from ..img import ImageHandler
from ..novel_service import (
    LicensedContentError,
    NoChaptersError,
    NovelLoadError,
    NovelNotFoundError,
    NovelService,
    format_novel_title,
)
from ..parser import RanobeLibParser
from ..settings import settings
from . import ui
from .auth_flow import handle_authentication
from .event_sink import CLIEventSink
from .models import OutputMode, SettingsChanges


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


def _print_download_summary(result: DownloadResult) -> None:
    """Печать итогового отчета о созданных файлах и ошибках форматов в CLI."""
    if result.cancelled:
        print("\n⛔️ Прервано пользователем.")
        return

    if result.created_files:
        if result.format_errors:
            print("\n📁 Успешно созданы файлы:")
        else:
            print("\n📁 Созданы файлы:")
        for i, file_path in enumerate(result.created_files, 1):
            print(f"{i}. {file_path}")

    if result.format_errors:
        print("\n❌ Не удалось создать форматы:")
        for fmt, err in result.format_errors.items():
            print(f"• {fmt}: {err}")
    elif not result.created_files:
        print("\n❌ Ни одного файла не было создано")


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
        novel_service = NovelService(api)
        try:
            load_result = novel_service.load(slug)
        except NovelNotFoundError:
            print(
                "❌ Не удалось загрузить информацию о новелле. Возможно, ссылка некорректна или требуется авторизация."
            )
            return
        except LicensedContentError:
            print("❌ Доступ ограничен по требованию Правообладателя или РКН")
            return
        except NoChaptersError:
            print("❌ Не удалось загрузить список глав.")
            return
        except NovelLoadError as e:
            print(f"❌ {e}")
            return
        except OperationCancelledError:
            print("\n⛔️ Прервано пользователем.")
            return

        novel_info = load_result.novel_info
        chapters_data = load_result.chapters

        title = format_novel_title(
            novel_info,
            combine_rus_eng=False,
        )
        print(f"📖 Название: {title}")

        try:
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
            download_options = settings.snapshot()
            if selection.mode == OutputMode.CACHE_ONLY:
                request = DownloadRequest.for_cache(
                    novel_info=novel_info,
                    chapters=chapters_data,
                    options=download_options,
                    branch_id=selected_branch_id,
                    all_chapters=chapters_data,
                )
            else:
                request = DownloadRequest.for_formats(
                    novel_info=novel_info,
                    chapters=chapters_data,
                    format_ids=format_ids,
                    options=download_options,
                    branch_id=selected_branch_id,
                    all_chapters=chapters_data,
                )

            with CLIEventSink() as sink:
                result = service.execute(request, event_sink=sink)
            if selection.mode != OutputMode.CACHE_ONLY:
                _print_download_summary(result)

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
