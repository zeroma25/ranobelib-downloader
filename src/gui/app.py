"""
Точка входа для запуска GUI приложения
"""

import sys
import traceback

from PyQt6.QtWidgets import QApplication, QMessageBox

from .main_window import MainWindow
from .theme import init_theme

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

    result = app.exec()
    main_window.api.close_thread_session()
    return result 