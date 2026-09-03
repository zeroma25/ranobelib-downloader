"""
Точка входа для запуска GUI приложения
"""

import sys
import traceback

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QMessageBox

from .main_window import MainWindow
from .utils import load_stylesheet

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

    app.setStyle("Fusion")

    dark_palette = QPalette()

    dark_color = QColor(45, 45, 45)
    disabled_color = QColor(70, 70, 70)
    text_color = QColor(200, 200, 200)
    highlight_color = QColor(42, 130, 218)

    dark_palette.setColor(QPalette.ColorRole.Window, dark_color)
    dark_palette.setColor(QPalette.ColorRole.WindowText, text_color)
    dark_palette.setColor(QPalette.ColorRole.Base, QColor(25, 25, 25))
    dark_palette.setColor(QPalette.ColorRole.AlternateBase, dark_color)
    dark_palette.setColor(QPalette.ColorRole.ToolTipBase, dark_color)
    dark_palette.setColor(QPalette.ColorRole.ToolTipText, text_color)
    dark_palette.setColor(QPalette.ColorRole.Text, text_color)
    dark_palette.setColor(QPalette.ColorRole.Button, dark_color)
    dark_palette.setColor(QPalette.ColorRole.ButtonText, text_color)
    dark_palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.red)
    dark_palette.setColor(QPalette.ColorRole.Link, highlight_color)
    dark_palette.setColor(QPalette.ColorRole.Highlight, highlight_color)
    dark_palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.black)

    dark_palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_color)
    dark_palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_color)
    dark_palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_color)

    app.setPalette(dark_palette)

    stylesheet = load_stylesheet()
    if stylesheet:
        app.setStyleSheet(stylesheet)

    main_window = MainWindow()
    main_window.show()

    result = app.exec()
    main_window.api.close_thread_session()
    return result 