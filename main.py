"""
Главная точка входа приложения RanobeLIB Downloader.
"""

import argparse
import sys


def main(use_gui: bool = False) -> int | None:
    """Основная функция программы: диспетчеризация между GUI и CLI."""
    if use_gui:
        try:
            from src.gui.app import run_gui
            return run_gui()
        except Exception as e:
            print(f"Ошибка запуска графического интерфейса: {e}")
            print("Запускаю консольную версию...")

    from src.cli.runner import run_cli
    return run_cli()


def run(argv: list[str] | None = None) -> int:
    """Разбирает режим запуска и управляет завершением выбранного интерфейса."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0].lower() in {"--cli", "--gui"}:
        arguments[0] = arguments[0][2:]

    parser = argparse.ArgumentParser(description="RanobeLIB Downloader", allow_abbrev=False)
    parser.add_argument("mode", type=str.lower, choices=("cli", "gui"), help="interface to start")
    args, _ = parser.parse_known_args(arguments)

    from src.api import OperationCancelledError

    try:
        result = main(use_gui=args.mode == "gui")
        return 0 if result is None else result
    except (KeyboardInterrupt, OperationCancelledError):
        print("\nПрервано пользователем.")
        return 0
    finally:
        if args.mode == "cli":
            print("=" * 60)
            try:
                input("Нажмите Enter для выхода...")
            except (KeyboardInterrupt, EOFError):
                pass


if __name__ == "__main__":
    raise SystemExit(run())
