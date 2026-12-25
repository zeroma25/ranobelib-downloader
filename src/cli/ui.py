"""
Модуль консольного интерфейса (UI): чистый ввод-вывод без бизнес-логики.
"""

from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from ..branches import (
    format_chapter_count,
    get_branch_info_for_display,
    get_unique_chapters_count,
)
from ..settings import (
    IMAGE_DIMENSION_LIMIT,
    IMAGE_OPTIMIZATION_MODES,
    MAX_CHAPTER_DOWNLOAD_THREADS,
    MAX_IMAGE_JPEG_QUALITY,
    MIN_IMAGE_JPEG_QUALITY,
    format_image_optimization_parameters,
    get_image_optimization_mode,
    normalize_chapter_download_threads,
    normalize_image_jpeg_quality,
    normalize_image_max_dimension,
)
from .models import OutputMode, OutputSelection, SettingsChanges

BOOL_SETTINGS: List[tuple[str, str, str]] = [
    ("cache_chapters", "Использовать локальный кэш", "Использовать локальный кэш?"),
    ("download_cover", "Скачивать обложку", "Скачивать обложку?"),
    ("download_images", "Скачивать изображения", "Скачивать изображения из глав?"),
    ("add_translator", "Указывать переводчика", "Указывать переводчика?"),
    ("group_by_volumes", "Группировать по томам", "Группировать главы по томам?"),
    ("split_by_volumes", "Каждый том в отдельный файл", "Сохранять каждый том в отдельный файл?"),
]

AFFIRMATIVE_ANSWERS = {"y", "yes", "да", "д", "1"}


def print_header(version: str) -> None:
    """Печать заголовка программы."""
    print("═" * 60)
    print(f"📚 RanobeLIB Downloader v{version} 📚".center(60))
    print("═" * 60)


def print_divider(char: str = "─", length: int = 60) -> None:
    """Печать разделительной линии."""
    print(char * length)


def print_status(message: str) -> None:
    """Печать информационного статусного сообщения."""
    print(message)


def print_error(message: str) -> None:
    """Печать сообщения об ошибке."""
    print(f"❌ {message}")


def print_auth_success(username: str) -> None:
    """Печать сообщения об успешной аутентификации."""
    print(f"🔑 Выполнен вход как: {username}")


def print_auth_invalid() -> None:
    """Печать сообщения о недействительном токене."""
    print("⚠️ Сохранённый токен недействителен")


def print_auth_server_unavailable() -> None:
    """Печать сообщения о недоступности сервера авторизации."""
    print("⚠️ Сервер авторизации временно недоступен.")


def print_auth_declined() -> None:
    """Печать сообщения об отказе от авторизации."""
    print("ℹ️ Продолжаем без авторизации (часть контента может быть недоступна)")


def print_auth_cancelled() -> None:
    """Печать сообщения об отмене авторизации."""
    print("ℹ️ Авторизация отменена.")


def print_auth_failed(message: Optional[str] = None) -> None:
    """Печать сообщения об ошибке авторизации."""
    if message:
        print(f"❌ Ошибка авторизации: {message}")
    else:
        print("❌ Ошибка авторизации")


def prompt_auth_choice() -> bool:
    """Запрос у пользователя желания авторизоваться на сайте."""
    choice = input("🔑 Пройти авторизацию на сайте? (y/n): ").strip().lower()
    return choice in AFFIRMATIVE_ANSWERS


def show_auth_instructions(challenge_url: str) -> None:
    """Отображение инструкций для авторизации через консоль."""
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


def prompt_auth_credentials() -> str:
    """Запрос у пользователя токена или ссылки с кодом."""
    return input("🔗 Вставьте токен ИЛИ ссылку с кодом: ").strip()


def show_settings(current_settings: Mapping[str, Any]) -> None:
    """Отображение текущих настроек."""
    print("⚙️ Текущие настройки:")
    threads = normalize_chapter_download_threads(current_settings.get("chapter_download_threads"))
    print(f"  • Параллельная загрузка глав: {threads}")
    for key, display_name, _ in BOOL_SETTINGS:
        print(f"  • {display_name}: {'✅' if current_settings.get(key) else '❌'}")
        if key == "download_images":
            enabled = bool(current_settings.get("compress_images"))
            dimension = normalize_image_max_dimension(current_settings.get("image_max_dimension"))
            quality = normalize_image_jpeg_quality(current_settings.get("image_jpeg_quality"))
            convert = current_settings.get("image_convert_png_to_jpeg") is True
            mode = get_image_optimization_mode(enabled, dimension, quality, convert)
            print(f"  • Оптимизация изображений: {IMAGE_OPTIMIZATION_MODES[mode][0]}")
            parameters = format_image_optimization_parameters(enabled, dimension, quality, convert)
            print(f"  • Параметры оптимизации: {parameters}")
    print(f"  • Папка сохранения: {current_settings.get('save_directory')}")


def ask_change_settings() -> bool:
    """Запрос у пользователя желания изменить настройки."""
    choice = input("🛠️ Изменить настройки? (y/n): ").strip().lower()
    return choice in AFFIRMATIVE_ANSWERS


def prompt_change_settings(current_settings: Mapping[str, Any]) -> SettingsChanges:
    """Сбор изменений настроек от пользователя (без применения побочных эффектов)."""
    print("⚙️ Изменение настроек:")
    bool_changes: Dict[str, bool] = {}
    clear_cache = False
    image_optimization_mode = None
    image_max_dimension = None
    image_jpeg_quality = None
    image_convert_png_to_jpeg = None

    current_threads = normalize_chapter_download_threads(current_settings.get("chapter_download_threads"))
    download_threads = None
    while True:
        choice = input(
            f"  Параллельная загрузка глав (1-{MAX_CHAPTER_DOWNLOAD_THREADS}) [{current_threads}]: "
        ).strip()
        if not choice:
            break
        try:
            value = int(choice)
        except ValueError:
            value = 0
        if 1 <= value <= MAX_CHAPTER_DOWNLOAD_THREADS:
            download_threads = value
            break
        print_error(f"Введите целое число от 1 до {MAX_CHAPTER_DOWNLOAD_THREADS}.")

    for key, _, prompt in BOOL_SETTINGS:
        current_val = bool(current_settings.get(key))
        choice = input(f"  {prompt} (y/n) [{('y' if current_val else 'n')}]: ").strip().lower()
        if choice:
            bool_changes[key] = choice in AFFIRMATIVE_ANSWERS

        if key == "cache_chapters":
            clear_choice = input("  Очистить весь кэш загрузок прямо сейчас? (y/n) [n]: ").strip().lower()
            if clear_choice in AFFIRMATIVE_ANSWERS:
                clear_cache = True

        if key == "download_images" and any(
            bool_changes.get(flag, current_settings.get(flag))
            for flag in ("download_cover", "download_images")
        ):
            current_dimension = normalize_image_max_dimension(current_settings.get("image_max_dimension"))
            current_quality = normalize_image_jpeg_quality(current_settings.get("image_jpeg_quality"))
            current_convert = current_settings.get("image_convert_png_to_jpeg") is True
            current_mode = get_image_optimization_mode(
                bool(current_settings.get("compress_images")), current_dimension, current_quality,
                current_convert,
            )
            modes = tuple(IMAGE_OPTIMIZATION_MODES)
            default_option = modes.index(current_mode) + 1
            print("  Оптимизация изображений:")
            for index, (mode, (name, dimension, quality, convert)) in enumerate(IMAGE_OPTIMIZATION_MODES.items(), 1):
                if mode == "custom" and current_mode == "custom":
                    dimension, quality = current_dimension, current_quality
                    convert = current_convert
                parameters = (
                    f": {format_image_optimization_parameters(True, dimension, quality, convert)}"
                    if dimension is not None and quality is not None else ""
                )
                print(f"  {index}. {name}{parameters}")

            while True:
                choice = input(f"  Режим оптимизации (1-{len(modes)}) [{default_option}]: ").strip()
                if not choice:
                    break
                try:
                    value = int(choice)
                except ValueError:
                    value = 0
                if 1 <= value <= len(modes):
                    image_optimization_mode = modes[value - 1]
                    break
                print_error(f"Введите номер режима от 1 до {len(modes)}.")

            if image_optimization_mode == "custom":
                custom_values = []
                for name, current_value, minimum, maximum in (
                    ("Максимальная длина стороны, px", current_dimension, 1, IMAGE_DIMENSION_LIMIT),
                    ("Качество JPEG", current_quality, MIN_IMAGE_JPEG_QUALITY, MAX_IMAGE_JPEG_QUALITY),
                ):
                    while True:
                        choice = input(f"  {name} ({minimum}-{maximum}) [{current_value}]: ").strip()
                        if not choice:
                            custom_values.append(current_value)
                            break
                        try:
                            value = int(choice)
                        except ValueError:
                            value = minimum - 1
                        if minimum <= value <= maximum:
                            custom_values.append(value)
                            break
                        print_error(f"Введите целое число от {minimum} до {maximum}.")
                image_max_dimension, image_jpeg_quality = custom_values
                choice = input(
                    "  Конвертировать непрозрачные PNG в JPEG с потерями качества при экономии от 10% "
                    f"(y/n) [{'y' if current_convert else 'n'}]: "
                ).strip().lower()
                if choice:
                    image_convert_png_to_jpeg = choice in AFFIRMATIVE_ANSWERS

    current_dir = str(current_settings.get("save_directory") or "")
    new_dir_input = input(f"  Папка сохранения [{current_dir}]: ").strip()
    new_dir = new_dir_input if new_dir_input else None

    return SettingsChanges(
        bool_settings=bool_changes,
        clear_cache=clear_cache,
        save_directory=new_dir,
        chapter_download_threads=download_threads,
        image_optimization_mode=image_optimization_mode,
        image_max_dimension=image_max_dimension,
        image_jpeg_quality=image_jpeg_quality,
        image_convert_png_to_jpeg=image_convert_png_to_jpeg,
    )


def prompt_novel_slug(slug_extractor: Callable[[str], Optional[str]]) -> str:
    """Запрос ссылки на новеллу и валидация через функцию извлечения slug."""
    while True:
        novel_url = input("🔗 Введите ссылку на новеллу: ")
        slug = slug_extractor(novel_url)
        if slug:
            return slug
        print("⚠️ Неверный формат ссылки. Пример: https://ranobelib.me/ru/book/11407--solo-leveling")


def prompt_select_branch(
    branches: Dict[str, Any],
    chapters_data: List[Dict[str, Any]],
) -> Optional[str]:
    """Отображение доступных веток перевода и выбор одной из них."""
    if not branches:
        print("❌ Не найдено ни одной ветки перевода с главами.")
        return None

    if len(branches) == 1:
        branch_id = next(iter(branches))
        print(f"💬 Перевод: {get_branch_info_for_display(branches[branch_id])}")
        return branch_id

    print_divider()
    print("📊 Доступные переводы:")

    display_options: List[tuple[str, str]] = []

    default_option = (
        "default",
        f"По умолчанию [Автовыбор] ({format_chapter_count(get_unique_chapters_count(chapters_data))})",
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


def prompt_select_output_formats(
    creators: Sequence[Any],
    cache_enabled: bool = True,
) -> OutputSelection:
    """Выбор форматов для сохранения книги."""
    if not creators:
        raise ValueError("Список доступных создателей форматов не может быть пустым.")

    options = {f"{i+1}": creator for i, creator in enumerate(creators)}
    has_all_option = len(creators) > 1
    all_option_num = str(len(creators) + 1) if has_all_option else None

    while True:
        print_divider()
        print("⚙️ Доступные для сохранения форматы:")
        if cache_enabled:
            print("  0. Только кэш (без создания книг)")
        for i, creator in enumerate(creators):
            print(f"  {i+1}. {creator.format_name}")
        if has_all_option:
            print(f"  {all_option_num}. Все форматы")

        prompt = "📑 Выберите форматы (номера через запятую): "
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
