"""
Виджет журнала операций для процесса загрузки.
"""

import re
from contextlib import contextmanager
from typing import Iterator, Optional

from PyQt6.QtCore import QEvent, QPoint
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QResizeEvent,
    QShowEvent,
    QSyntaxHighlighter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextOption,
)
from PyQt6.QtWidgets import QApplication, QSizePolicy, QTextEdit, QWidget

from ..scrollbar import apply_custom_scrollbars_floating
from ..theme import ThemeTokens, get_theme_manager

_PREFERRED_FIXED_FAMILIES = ("Consolas", "Cascadia Mono")


def _preferred_fixed_font() -> QFont:
    available_families = {
        family.casefold(): family for family in QFontDatabase.families()
    }
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    for preferred_family in _PREFERRED_FIXED_FAMILIES:
        installed_family = available_families.get(preferred_family.casefold())
        if installed_family is not None:
            font = QFont(installed_family)
            break
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setFixedPitch(True)
    return font


class _LogTagHighlighter(QSyntaxHighlighter):
    _TAG_TOKENS = {
        "[ИНФО]": "text_secondary",
        "[КЭШ]": "success",
        "[СЕТЬ]": "accent",
        "[ПОВТОР]": "accent",
        "[ПРЕД]": "warning",
        "[ОШИБКА]": "error",
        "[ФАЙЛ]": "accent",
        "[ИТОГ]": "text_secondary",
        "[ГОТОВО]": "success",
        "[ОТМЕНА]": "warning",
    }
    _TAG_PATTERN = re.compile(
        r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9] ("
        + "|".join(re.escape(tag) for tag in _TAG_TOKENS)
        + r")(?= |$)"
    )

    def __init__(self, document: QTextDocument, tokens: ThemeTokens) -> None:
        super().__init__(document)
        self.set_tokens(tokens)

    def set_tokens(self, tokens: ThemeTokens) -> None:
        self._formats = {}
        for tag, token in self._TAG_TOKENS.items():
            char_format = QTextCharFormat()
            char_format.setForeground(QColor(getattr(tokens, token)))
            self._formats[tag] = char_format
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        match = self._TAG_PATTERN.match(text)
        if match is not None:
            tag = match.group(1)
            self.setFormat(match.start(1), len(tag), self._formats[tag])


_LOG_PREFIX_PATTERN = re.compile(
    r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9] (?:"
    + "|".join(re.escape(tag) for tag in _LogTagHighlighter._TAG_TOKENS)
    + r") +"
)


class LogViewer(QTextEdit):
    """Виджет для отображения журнала операций с автоматической прокруткой."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._auto_scroll = True
        self._view_update_depth = 0
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setAcceptRichText(False)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        font = _preferred_fixed_font()
        app_font = QApplication.font()
        if app_font.pointSizeF() > 0:
            font.setPointSizeF(app_font.pointSizeF())
        elif app_font.pixelSize() > 0:
            font.setPixelSize(app_font.pixelSize())
        self.setFont(font)
        self.setMinimumHeight(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        apply_custom_scrollbars_floating(self)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        self.verticalScrollBar().actionTriggered.connect(self._on_scroll_action)
        manager = get_theme_manager()
        self._highlighter = _LogTagHighlighter(self.document(), manager.current_tokens)
        manager.theme_changed.connect(self._on_theme_changed)

    @contextmanager
    def _preserve_view(self) -> Iterator[None]:
        scrollbar = self.verticalScrollBar()
        auto_scroll = self._auto_scroll
        selection = self.textCursor()
        position, selection_anchor = selection.position(), selection.anchor()
        view_cursor = self.cursorForPosition(QPoint(0, 0))
        view_anchor = view_cursor.position()
        view_anchor_y = self.cursorRect(view_cursor).top()
        self._view_update_depth += 1
        try:
            yield
        finally:
            try:
                document_end = max(0, self.document().characterCount() - 1)
                selection = QTextCursor(self.document())
                selection.setPosition(min(selection_anchor, document_end))
                selection.setPosition(
                    min(position, document_end), QTextCursor.MoveMode.KeepAnchor
                )
                self.setTextCursor(selection)
                if auto_scroll:
                    self._scroll_to_bottom()
                else:
                    anchor_cursor = QTextCursor(self.document())
                    anchor_cursor.setPosition(min(view_anchor, document_end))
                    delta = self.cursorRect(anchor_cursor).top() - view_anchor_y
                    scrollbar.setValue(scrollbar.value() + delta)
                self._auto_scroll = auto_scroll
            finally:
                self._view_update_depth -= 1

    def _on_scroll_changed(self, value: int) -> None:
        """Отслеживание ручной прокрутки: если пользователь отмотал вверх, автоскролл приостанавливается."""
        if self._view_update_depth:
            return
        scrollbar = self.verticalScrollBar()
        self._auto_scroll = value >= scrollbar.maximum()

    def _on_scroll_action(self, action: int) -> None:
        self._on_scroll_changed(self.verticalScrollBar().sliderPosition())

    def _scroll_to_bottom(self) -> None:
        """Принудительная прокрутка к концу содержимого."""
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _block_format(self, text: str) -> QTextBlockFormat:
        block_format = QTextBlockFormat()
        match = _LOG_PREFIX_PATTERN.match(text)
        if match is not None:
            prefix_width = self.fontMetrics().horizontalAdvance(match.group(0))
            block_format.setLeftMargin(prefix_width)
            block_format.setTextIndent(-prefix_width)
        return block_format

    def _refresh_block_indents(self) -> None:
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        block = self.document().firstBlock()
        while block.isValid():
            cursor.setPosition(block.position())
            cursor.setBlockFormat(self._block_format(block.text()))
            block = block.next()
        cursor.endEditBlock()

    def appendPlainText(self, text: str) -> None:
        with self._preserve_view():
            lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            cursor = QTextCursor(self.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            document_is_empty = self.document().isEmpty()
            cursor.beginEditBlock()
            for index, line in enumerate(lines):
                block_format = self._block_format(line)
                if document_is_empty and index == 0:
                    cursor.setBlockFormat(block_format)
                else:
                    cursor.insertBlock(block_format)
                cursor.insertText(line)
                document_is_empty = False
            cursor.endEditBlock()

    def resizeEvent(self, event: QResizeEvent) -> None:
        with self._preserve_view():
            super().resizeEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        with self._preserve_view():
            super().showEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        with self._preserve_view():
            super().changeEvent(event)
            if event.type() in (QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange):
                self._refresh_block_indents()

    def _on_theme_changed(
        self, user_mode: str, effective_theme: str, tokens: ThemeTokens
    ) -> None:
        with self._preserve_view():
            self._highlighter.set_tokens(tokens)
