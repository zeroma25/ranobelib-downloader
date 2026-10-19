"""
Виджет журнала операций для процесса загрузки.
"""

from typing import Optional

from PyQt6.QtWidgets import QPlainTextEdit, QSizePolicy, QWidget

from ..scrollbar import apply_custom_scrollbars_floating


class LogViewer(QPlainTextEdit):
    """Виджет для отображения журнала операций с автоматической прокруткой."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setMinimumHeight(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._auto_scroll = True
        apply_custom_scrollbars_floating(self)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)

    def _on_scroll_changed(self, value: int) -> None:
        """Отслеживание ручной прокрутки: если пользователь отмотал вверх, автоскролл приостанавливается."""
        scrollbar = self.verticalScrollBar()
        self._auto_scroll = value >= (scrollbar.maximum() - 4)

    def _scroll_to_bottom(self) -> None:
        """Принудительная прокрутка к концу содержимого."""
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def appendPlainText(self, text: str) -> None:
        super().appendPlainText(text)
        if self._auto_scroll:
            self._scroll_to_bottom()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._auto_scroll:
            self._scroll_to_bottom()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._auto_scroll:
            self._scroll_to_bottom()
