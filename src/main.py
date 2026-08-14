"""
Основной модуль для работы с RanobeLIB API
"""

import os
import re
import shutil
import signal
import sys
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__
from .api import OperationCancelledError, RanobeLibAPI
from .auth import RanobeLibAuth
from .branches import (
    get_branch_info_for_display,
    get_formatted_branches_with_teams,
    get_unique_chapters_count,
)
from .cache import ChapterCache
from .creators import CREATORS, BookCreator
from .img import ImageHandler
from .parser import RanobeLibParser
from .processing import ContentProcessor
from .settings import settings


class OutputMode(Enum):
    """Режим сохранения книги в CLI."""

    CACHE_ONLY = auto()
    FORMATS = auto()


@dataclass(frozen=True)
class OutputSelection:
    """Результат выбора форматов сохранения книги в CLI."""

    mode: OutputMode
    creators: Tuple[BookCreator, ...] = ()

    def __post_init__(self) -> None:
        if self.mode == OutputMode.CACHE_ONLY and self.creators:
            raise ValueError("В режиме CACHE_ONLY кортеж создателей должен быть пустым.")
        if self.mode == OutputMode.FORMATS and not self.creators:
            raise ValueError("В режиме FORMATS должен быть выбран хотя бы один формат.")


def main(use_gui: bool = False):
    """Основная функция программы."""
    if use_gui:
        try:
            from .gui.app import run_gui
        except ImportError as e:
            print(f"⚠️ Ошибка запуска графического интерфейса: {e}")
            print("ℹ️ Запускаю консольную версию...")
            return run_cli()
            
        return run_gui()

    return run_cli()


def run_cli():
    """Запуск консольной версии."""
    api = RanobeLibAPI()
    auth = RanobeLibAuth(api)
    parser = RanobeLibParser(api)
    cache = ChapterCache()
    try:
        image_handler = ImageHandler(api, cache)
        api.set_token_refresh_callback(auth.refresh_token)

        def signal_handler(sig, frame):
            api.cancel_pending_requests()
            raise OperationCancelledError("Операция отменена пользователем")

        signal.signal(signal.SIGINT, signal_handler)

        processor = ContentProcessor(api, parser, image_handler, settings.snapshot(), cache)
        creators = [cls(processor) for cls in CREATORS.values()]

        _print_header()
        _handle_authentication(auth)
        print("─" * 60)

        _show_settings()

        if _ask_change_settings():
            _change_settings(cache)
            processor = ContentProcessor(api, parser, image_handler, settings.snapshot(), cache)
            creators = [cls(processor) for cls in CREATORS.values()]
        print("─" * 60)

        slug = _get_novel_slug(api)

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
            selected_branch_id = _select_branch(branches, chapters_data)
            if not selected_branch_id:
                return

            selection = _select_output_formats(creators)

            temp_images_dir = os.path.join(cache.cache_dir, f"temp_images_{novel_info.get('id')}")
            if os.path.exists(temp_images_dir):
                try:
                    shutil.rmtree(temp_images_dir)
                except Exception:
                    pass

            if selection.mode == OutputMode.CACHE_ONLY:
                print("─" * 60)
                print("🔄 Загрузка глав...")
                try:
                    creator = creators[0]
                    _, image_folder = creator.processor.file_manager.prepare_dirs(novel_info.get("id"))
                    if creator.processor.options.cache_chapters:
                        novel_name = novel_info.get("rus_name") or novel_info.get("name")
                        if novel_name:
                            cache.save_novel_info(str(novel_info.get("id")), str(novel_name))
                    creator.processor.chapter_loader.prepare_chapters(novel_info, chapters_data, selected_branch_id, image_folder)
                    print("✅ Главы успешно загружены в кэш")
                except OperationCancelledError:
                    raise
                except Exception as e:
                    print(f"❌ Ошибка при загрузке глав: {e}")
            elif selection.mode == OutputMode.FORMATS:
                _generate_books(
                    novel_info,
                    chapters_data,
                    selected_branch_id,
                    selection.creators,
                    cache,
                )
        except OperationCancelledError:
            print("\n⛔️ Прервано пользователем.")
        finally:
            _cleanup_temp_folder(novel_info.get("id"), cache.cache_dir)
    finally:
        api.close_thread_session()
        cache.close()



def _print_header():
    """Печать заголовка программы."""
    print("═" * 60)
    print(f"📚 RanobeLIB Downloader v{__version__} 📚".center(60))
    print("═" * 60)


def _handle_authentication(auth: RanobeLibAuth):
    """Обработка процесса аутентификации."""
    token_data = auth.load_token()
    user_info = None

    if token_data and "access_token" in token_data:
        auth.api.set_token(token_data["access_token"])
        user_info = auth.validate_token()
        if user_info:
            print(f"🔑 Выполнен вход как: {user_info.get('username', 'Пользователь')}")
            return

        print("⚠️ Сохранённый токен недействителен")
        if "refresh_token" in token_data:
            if auth.refresh_token():
                user_info = auth.validate_token()
                if user_info:
                    print(f"🔑 Выполнен вход как: {user_info.get('username', 'Пользователь')}")
                    return

    choice = input("🔑 Пройти авторизацию на сайте? (y/n): ").strip().lower()
    if choice in {"y", "yes", "да", "д", "1"}:
        if auth.authorize_with_cli():
            user_info = auth.validate_token()
            if user_info:
                print(f"🔑 Выполнен вход как: {user_info.get('username', 'Пользователь')}")
    else:
        print("ℹ️ Продолжаем без авторизации (часть контента может быть недоступна)")


_BOOL_SETTINGS = [
    ("cache_chapters", "Использовать локальный кэш", "Использовать локальный кэш?"),
    ("download_cover", "Скачивать обложку", "Скачивать обложку?"),
    ("download_images", "Скачивать изображения", "Скачивать изображения из глав?"),
    ("compress_images", "Сжимать изображения", "Сжимать изображения?"),
    ("add_translator", "Добавлять данные о переводчике", "Добавлять данные о переводчике?"),
    ("group_by_volumes", "Группировать по томам", "Группировать главы по томам?"),
]


def _show_settings():
    """Отображение текущих настроек."""
    print("⚙️ Текущие настройки:")
    for key, display_name, _ in _BOOL_SETTINGS:
        print(f"  • {display_name}: {'✅' if settings.get(key) else '❌'}")
    print(f"  • Каталог для сохранения: {settings.get('save_directory')}")


def _ask_change_settings():
    """Спрашивает пользователя, хочет ли он изменить настройки."""
    choice = input("🛠️ Изменить настройки? (y/n): ").strip().lower()
    return choice in {"y", "yes", "да", "д", "1"}


def _change_settings(cache: ChapterCache):
    """Изменение настроек пользователем."""
    print("⚙️ Изменение настроек:")

    for key, _, prompt in _BOOL_SETTINGS:
        current_val = settings.get(key)
        choice = input(f"  {prompt} (y/n) [{('y' if current_val else 'n')}]: ").strip().lower()
        if choice:
            settings.set(key, choice in {"y", "yes", "да", "д", "1"})

        if key == "cache_chapters":
            clear_choice = input("  Очистить весь кэш загрузок прямо сейчас? (y/n) [n]: ").strip().lower()
            if clear_choice in {"y", "yes", "да", "д", "1"}:
                try:
                    cache.clear_all_cache()
                    print("✅ Кэш очищен")
                except Exception as e:
                    print(f"❌ Не удалось очистить кэш: {e}")

    current_dir = settings.get("save_directory")
    new_dir = input(f"  Каталог для сохранения [{current_dir}]: ").strip()
    if new_dir:
        if os.path.isfile(new_dir):
            print(f"❌ '{new_dir}' является файлом, а не каталогом.")
            new_dir = current_dir
        elif not os.path.exists(new_dir):
            try:
                os.makedirs(new_dir, exist_ok=True)
                print(f"✅ Создан каталог: {new_dir}")
            except Exception as e:
                print(f"❌ Не удалось создать каталог: {e}")
                new_dir = current_dir
        settings.set("save_directory", os.path.abspath(new_dir))

    print("✅ Настройки сохранены")


def _get_novel_slug(api: RanobeLibAPI) -> str:
    """Запрос ссылки на новеллу и извлечение из нее slug."""
    while True:
        novel_url = input("🔗 Введите ссылку на новеллу: ")
        slug = api.extract_slug_from_url(novel_url)
        if slug:
            return slug
        print("⚠️ Неверный формат ссылки. Пример: https://ranobelib.me/ru/book/11407--solo-leveling")


def _select_branch(branches: Dict, chapters_data: List[Dict[str, Any]]) -> Optional[str]:
    """Отображение доступных веток перевода и выбор одной из них."""
    if not branches:
        print("❌ Не найдено ни одной ветки перевода с главами.")
        return None

    if len(branches) == 1:
        branch_id = next(iter(branches))
        print(f"💬 Перевод: {get_branch_info_for_display(branches[branch_id])}")
        return branch_id

    print("─" * 60)
    print("📊 Доступные переводы:")

    display_options = []

    default_option = (
        "default",
        f"По умолчанию [Автовыбор] ({get_unique_chapters_count(chapters_data)} глав)",
    )
    display_options.append(default_option)

    sorted_branches = sorted(branches.items(), key=lambda x: x[1]["chapter_count"], reverse=True)
    for branch_id, branch_info in sorted_branches:
        display_options.append((branch_id, get_branch_info_for_display(branch_info)))

    for i, (_, display_str) in enumerate(display_options):
        print(f"  {i+1}. {display_str}")

    while True:
        try:
            choice = int(input("📑 Выберите перевод (номер): "))
            if 1 <= choice <= len(display_options):
                return display_options[choice - 1][0]
            print(f"⚠️ Пожалуйста, выберите номер от 1 до {len(display_options)}")
        except ValueError:
            print("⚠️ Пожалуйста, введите число")


def _select_output_formats(creators: Sequence[BookCreator]) -> OutputSelection:
    """Выбор форматов для сохранения книги."""
    if not creators:
        raise ValueError("Список доступных создателей форматов не может быть пустым.")

    options = {f"{i+1}": creator for i, creator in enumerate(creators)}
    has_all_option = len(creators) > 1
    all_option_num = str(len(creators) + 1) if has_all_option else None

    cache_enabled = settings.get("cache_chapters")

    while True:
        print("─" * 60)
        print("⚙️ Доступные для сохранения форматы:")
        if cache_enabled:
            print("  0. Только кэш (без создания книг)")
        for i, creator in enumerate(creators):
            print(f"  {i+1}. {creator.format_name}")
        if has_all_option:
            print(f"  {all_option_num}. Все форматы")

        prompt = "📑 Выберите формат(ы) (можно несколько через запятую): "
        choice_str = input(prompt).strip()

        choices = {c.strip() for c in choice_str.split(",") if c.strip()}

        if not choices:
            print("⚠️ Выбор не может быть пустым. Пожалуйста, попробуйте снова.")
            continue

        if cache_enabled and "0" in choices:
            if len(choices) > 1:
                print("⚠️ Если вы выбираете '0. Только кэш', другие варианты указывать не нужно.")
                continue
            return OutputSelection(mode=OutputMode.CACHE_ONLY)
        elif not cache_enabled and "0" in choices:
            print("⚠️ Опция 'Только кэш' недоступна, так как использование локального кэша отключено.")
            continue

        if has_all_option and all_option_num in choices:
            if len(choices) > 1:
                print(f"⚠️ Если вы выбираете '{all_option_num}. Все форматы', другие варианты указывать не нужно.")
                continue
            return OutputSelection(mode=OutputMode.FORMATS, creators=tuple(creators))

        selected_creators = set()
        invalid_choices = []

        for choice in choices:
            if choice in options:
                selected_creators.add(options[choice])
            else:
                invalid_choices.append(choice)

        if invalid_choices:
            print(f"⚠️ Неверный выбор: {', '.join(sorted(invalid_choices))}. Пожалуйста, попробуйте снова.")
            continue

        if selected_creators:
            ordered_creators = tuple(c for c in creators if c in selected_creators)
            return OutputSelection(mode=OutputMode.FORMATS, creators=ordered_creators)


def _generate_books(
    novel_info,
    chapters_data,
    selected_branch_id,
    creators: Sequence[BookCreator],
    cache: ChapterCache,
):
    """Запуск процесса создания файлов книг в выбранных форматах."""
    print("─" * 60)

    novel_id = novel_info.get("id")
    temp_dir = cache.cache_dir
    opts = creators[0].processor.options

    if not opts.cache_chapters and len(creators) == 1 and creators[0].format_name == "TXT":
        from dataclasses import replace
        new_opts = replace(opts, download_images=False, download_cover=False)
        old_proc = creators[0].processor
        new_proc = ContentProcessor(old_proc.api, old_proc.parser, old_proc.image_handler, new_opts, cache)
        for creator in creators:
            creator.processor = new_proc
        opts = new_opts

    if opts.cache_chapters:
        source_folder = os.path.join(temp_dir, f"cache_images_{novel_id}")
    else:
        source_folder = os.path.join(temp_dir, f"temp_images_{novel_id}")

    if opts.cache_chapters:
        novel_name = novel_info.get("rus_name") or novel_info.get("name")
        if novel_name:
            cache.save_novel_info(str(novel_info.get("id")), str(novel_name))

    override_folder = None

    if creators:
        _, image_folder = creators[0].processor.file_manager.prepare_dirs(novel_id)
        creators[0].processor.chapter_loader.prepare_chapters(novel_info, chapters_data, selected_branch_id, image_folder)
        novel_info["cover_filename"] = creators[0].processor.chapter_loader.download_cover(novel_info, image_folder)

    if opts.compress_images and (opts.download_images or opts.download_cover) and creators:
        if opts.cache_chapters:
            print("Сжатие изображений...")
            target_folder = os.path.join(temp_dir, f"temp_images_{novel_id}")
            creators[0].processor.image_handler.compress_folder(source_folder, target_folder)
            override_folder = target_folder

    for creator in creators:
        try:
            if override_folder:
                creator.processor.override_image_folder = override_folder

            filename = creator.create(novel_info, chapters_data, selected_branch_id)
            print(f"✅ {creator.format_name} успешно создан: {filename}")
        except OperationCancelledError:
            raise
        except Exception as e:
            print(f"❌ Ошибка при создании {creator.format_name}: {e}")


def _cleanup_temp_folder(novel_id: Any, cache_dir: str):
    """Удаление временной папки текущей сессии и очистка кэшей в памяти."""
    temp_dir = os.path.join(cache_dir, f"temp_images_{novel_id}")
    if os.path.exists(temp_dir):
        print("🧹 Очистка временных файлов...")
        try:
            shutil.rmtree(temp_dir)
        except OSError as e:
            print(f"⚠️ Не удалось удалить {temp_dir}: {e}")

    ContentProcessor.clear_novel_cache(novel_id)

if __name__ == "__main__":
    try:
        use_gui = "--gui" in sys.argv or "-g" in sys.argv
        main(use_gui)
    finally:
        print("═" * 60)
        input("👋 Нажмите Enter для выхода...") 