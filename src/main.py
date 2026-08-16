"""
Главная точка входа приложения RanobeLIB Downloader.
"""

import sys
from typing import Any

from .cli.models import OutputMode, OutputSelection
from .cli.runner import run_cli


def main(use_gui: bool = False) -> Any:
    """Основная функция программы: диспетчеризация между GUI и CLI."""
    if use_gui:
        try:
            from .gui.app import run_gui
        except ImportError as e:
            print(f"⚠️ Ошибка запуска графического интерфейса: {e}")
            print("ℹ️ Запускаю консольную версию...")
            return run_cli()

        return run_gui()

    return run_cli()


if __name__ == "__main__":
    try:
        is_gui = "--gui" in sys.argv or "-g" in sys.argv
        main(is_gui)
    finally:
        print("═" * 60)
        try:
            input("👋 Нажмите Enter для выхода...")
        except (KeyboardInterrupt, EOFError):
            pass