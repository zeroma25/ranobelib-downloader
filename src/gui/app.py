"""
Точка входа для запуска GUI приложения
"""

import logging
import sys
import traceback
from pathlib import Path

from PyQt6.QtCore import QEvent, QStandardPaths, Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

from ..cache import build_migration_notice
from .main import MainWindow
from .main.shutdown import PHASE_FINALIZED
from .resources import clear_resources_cache, get_app_icon
from .theme import init_theme

logger = logging.getLogger(__name__)

APP_ID = "io.github.zeroma25.RanobeLIBDownloader"


def _set_windows_app_id() -> None:
    """Отделяет значок и группу приложения в панели задач от интерпретатора Python."""
    if sys.platform != "win32":
        return

    try:
        import ctypes

        set_app_id = ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes = [ctypes.c_wchar_p]
        set_app_id.restype = ctypes.c_long
        result = set_app_id(APP_ID)
        if result < 0:
            logger.warning("Не удалось задать AppUserModelID: HRESULT %#x", result & 0xffffffff)
    except (AttributeError, OSError):
        logger.warning("Не удалось задать AppUserModelID", exc_info=True)


def _register_linux_desktop_entry(app: QApplication) -> None:
    """Панели Linux/Wayland ищут иконку по desktopFileName, а не в ресурсах Qt."""
    if sys.platform != "linux":
        return

    try:
        data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
        if not data_dir:
            raise OSError("Каталог пользовательских данных Linux недоступен")

        data_path = Path(data_dir)
        icon_path = data_path / APP_ID / "icon.png"
        desktop_path = data_path / "applications" / f"{APP_ID}.desktop"
        icon_path.parent.mkdir(parents=True, exist_ok=True)
        if not app.windowIcon().pixmap(256, 256).save(str(icon_path), "PNG"):
            raise OSError("Не удалось сохранить иконку Linux")

        arguments = (sys.executable, str(Path(__file__).resolve().parents[2] / "main.py"), "gui")
        command = " ".join(
            '"' + argument.replace("\\", "\\\\\\\\").replace('"', '\\\\"')
            .replace("`", "\\\\`").replace("$", "\\\\$").replace("%", "%%")
            .replace("\n", "\\n").replace("\r", "\\r") + '"'
            for argument in arguments
        )
        icon_value = str(icon_path).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
        entry = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={app.applicationName()}\n"
            f"Exec={command}\n"
            f"Icon={icon_value}\n"
            f"StartupWMClass={app.applicationName()}\n"
            "Terminal=false\n"
            "NoDisplay=true\n"
            "X-RanobeLIB-Generated=true\n"
        )
        desktop_path.parent.mkdir(parents=True, exist_ok=True)
        existing = desktop_path.read_text(encoding="utf-8") if desktop_path.exists() else None
        if existing is not None and "X-RanobeLIB-Generated=true\n" not in existing:
            return
        if existing != entry:
            desktop_path.write_text(entry, encoding="utf-8")
    except (OSError, UnicodeError):
        logger.warning("Не удалось зарегистрировать иконку приложения в Linux", exc_info=True)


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
    _set_windows_app_id()

    try:
        import PyQt6.QtWebEngineWidgets
    except ImportError:
        pass

    app = QApplication(sys.argv)
    app.setApplicationName("RanobeLIB Downloader")
    app.setOrganizationName("RanobeLIB")
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(get_app_icon())
    _register_linux_desktop_entry(app)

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
