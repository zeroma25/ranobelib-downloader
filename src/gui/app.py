"""
Точка входа для запуска GUI приложения
"""

import logging
import sys
import traceback

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

from ..cache import build_migration_notice
from .main import MainWindow
from .main.shutdown import PHASE_FINALIZED
from .resources import clear_resources_cache
from .theme import init_theme

logger = logging.getLogger(__name__)

def _global_exception_handler(exc_type, exc_value, exc_traceback):
    """Глобальный обработчик неперехваченных исключений."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return

    print("Неперехваченное исключение:", file=sys.stderr)
    traceback.print_exception(exc_type, exc_value, exc_traceback)

    try:
        if QApplication.instance():
            error_msg = f"{exc_type.__name__}: {exc_value}"
            QMessageBox.critical(None, "Критическая ошибка", f"Произошла непредвиденная ошибка:\n\n{error_msg}")
    except Exception:
        pass



def _show_migration_notice(main_window, archive_path: str) -> None:
    """Стандартное информационное окно об успешной архивной миграции кэша."""
    box = QMessageBox(main_window)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle("Кэш обновлён")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.setText(build_migration_notice(archive_path))
    box.exec()


def _notify_migration_result(main_window) -> None:
    """Показывает уведомление о выполненной миграции; ошибка показа не прерывает запуск."""
    cache = getattr(main_window, "cache", None)
    archive_path = getattr(cache, "_migration_archive_path", None)
    if not archive_path:
        return
    try:
        _show_migration_notice(main_window, archive_path)
    except Exception:
        logger.error(
            "Не удалось показать уведомление о миграции кэша; архив: %s",
            archive_path,
            exc_info=True,
        )


def run_gui():
    """Запуск графического интерфейса"""
    try:
        import PyQt6.QtWebEngineWidgets
    except ImportError:
        pass

    app = QApplication(sys.argv)
    app.setApplicationName("RanobeLIB Downloader")
    app.setOrganizationName("RanobeLIB")

    sys.excepthook = _global_exception_handler

    init_theme(app)

    main_window = MainWindow()
    main_window.show()

    _notify_migration_result(main_window)

    result = app.exec()
    try:
        main_window.api.close_thread_session()
    finally:
        if main_window._get_shutdown_controller().phase == PHASE_FINALIZED:
            main_window.deleteLater()
            app.sendPostedEvents(main_window, QEvent.Type.DeferredDelete)
            clear_resources_cache()
    return result
