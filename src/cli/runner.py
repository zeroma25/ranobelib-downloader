"""
Оркестратор CLI сценария (Runner).
"""

import signal
from typing import Any

from requests import RequestException

from .. import __version__
from ..api import OperationCancelledError, RanobeLibAPI
from ..auth import RanobeLibAuth
from ..branches import get_formatted_branches_with_teams
from ..cache import ChapterCache, build_migration_notice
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
from ..processing import IncompleteDownloadError
from ..settings import (
    get_image_optimization_mode,
    image_optimization_updates,
    normalize_image_jpeg_quality,
    normalize_image_max_dimension,
    prepare_save_directory,
    settings,
)
from . import ui
from .auth_flow import handle_authentication
from .event_sink import CLIEventSink
from .models import OutputMode, SettingsChanges


def apply_settings_changes(changes: SettingsChanges, cache: ChapterCache) -> None:
    """Применение собранных изменений настроек и обработка побочных эффектов."""
    if changes.clear_cache:
        try:
            cache.clear_all_cache()
            ui.print_status("✅ Кэш очищен")
        except Exception as e:
            ui.print_error(f"Не удалось очистить кэш: {e}")

    values = dict(changes.bool_settings)
    if changes.chapter_download_threads is not None:
        values["chapter_download_threads"] = changes.chapter_download_threads

    if any(value is not None for value in (
        changes.image_optimization_mode, changes.image_max_dimension, changes.image_jpeg_quality,
        changes.image_convert_png_to_jpeg,
    )):
        dimension = normalize_image_max_dimension(
            changes.image_max_dimension if changes.image_max_dimension is not None
            else settings.get("image_max_dimension")
        )
        quality = normalize_image_jpeg_quality(
            changes.image_jpeg_quality if changes.image_jpeg_quality is not None
            else settings.get("image_jpeg_quality")
        )
        convert_png = changes.image_convert_png_to_jpeg
        if convert_png is None:
            convert_png = settings.get("image_convert_png_to_jpeg")
        mode = changes.image_optimization_mode
        if mode is None:
            mode = get_image_optimization_mode(
                bool(values.get("compress_images", settings.get("compress_images"))), dimension, quality,
                convert_png,
            )
        values.update(image_optimization_updates(mode, dimension, quality, convert_png))

    if changes.save_directory is not None:
        dir_result = prepare_save_directory(changes.save_directory)
        if not dir_result.ok:
            ui.print_error(dir_result.error or "Неизвестная ошибка каталога.")
            return
        values["save_directory"] = dir_result.path

    if not values:
        return

    if settings.set_many(values):
        if "save_directory" in values:
            ui.print_status(f"✅ Папка сохранения: {values['save_directory']}")
        ui.print_status("✅ Настройки сохранены")
    else:
        ui.print_error("Не удалось записать настройки на диск.")


def _print_download_summary(result: DownloadResult) -> None:
    """Печать итогового отчета о созданных файлах и ошибках форматов в CLI."""
    if result.created_files:
        if result.format_errors or result.cancelled:
            print("\n📁 Успешно созданы файлы:")
        else:
            print("\n📁 Созданы файлы:")
        for i, file_path in enumerate(result.created_files, 1):
            print(f"{i}. {file_path}")

    if result.format_errors:
        print("\n❌ Не удалось создать форматы:")
        for fmt, err in result.format_errors.items():
            print(f"• {fmt}: {err}")

    if result.cancelled:
        print("\n⛔️ Прервано пользователем.")
    elif not result.created_files and not result.format_errors:
        print("\n❌ Ни одного файла не было создано")


def _notify_cache_migration(cache: ChapterCache) -> None:
    """Вывод уведомления об успешной архивной миграции кэша (после заголовка, до авторизации)."""
    archive_path = getattr(cache, "_migration_archive_path", None)
    if archive_path:
        ui.print_status(build_migration_notice(archive_path))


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
        _notify_cache_migration(cache)
        try:
            api.initialize_api(on_discovery_start=lambda: ui.print_status("Определение адреса API..."))
        except RequestException as exc:
            ui.print_error(str(exc))
            return
        handle_authentication(auth)
        ui.print_divider()

        ui.show_settings(settings.get_all())

        if ui.ask_change_settings():
            changes = ui.prompt_change_settings(settings.get_all())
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

        title = format_novel_title(novel_info)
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
        except IncompleteDownloadError as e:
            print(f"\n❌ Ошибка: {e}")

    finally:
        if previous_sigint is not None:
            try:
                signal.signal(signal.SIGINT, previous_sigint)
            except (ValueError, AttributeError):
                pass
        api.close_thread_session()
        cache.close()
