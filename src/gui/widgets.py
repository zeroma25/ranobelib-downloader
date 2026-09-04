"""
Общие переиспользуемые виджеты и UI-фабрики приложения.
"""

from typing import Optional

from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtGui import QFontMetrics, QIcon, QPainter, QPalette, QResizeEvent
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from .resources import SVG_URL_LOAD, get_svg_icon

QWIDGETSIZE_MAX = 16777215


class ElidedLabel(QLabel):
    """QLabel, сокращающий длинный текст с многоточием (ElideMiddle или ElideRight)."""

    def __init__(
        self,
        text: str = "",
        parent: Optional[QWidget] = None,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
    ) -> None:
        super().__init__(text, parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._full_text: str = text
        self._elide_mode: Qt.TextElideMode = elide_mode
        self._custom_tooltip: Optional[str] = None
        self.setAccessibleName(text)
        if text:
            super().setToolTip(text)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(50)

    def setText(self, text: str) -> None:
        """Установка нового текста с обновлением tooltip и доступности."""
        super().setText(text)
        self._full_text = text
        self._custom_tooltip = None
        super().setToolTip(text)
        self.setAccessibleName(text)
        self.update()

    def text(self) -> str:
        """Получение полного (не обрезанного) текста."""
        return self._full_text

    def setToolTip(self, tooltip: str) -> None:
        """Установка пользовательской подсказки."""
        self._custom_tooltip = tooltip if tooltip else None
        super().setToolTip(tooltip)

    @property
    def elide_mode(self) -> Qt.TextElideMode:
        """Режим сокращения текста."""
        return self._elide_mode

    @elide_mode.setter
    def elide_mode(self, mode: Qt.TextElideMode) -> None:
        if self._elide_mode != mode:
            self._elide_mode = mode
            self.update()

    def setElideMode(self, mode: Qt.TextElideMode) -> None:
        """Установка режима сокращения текста (Qt-style setter)."""
        self.elide_mode = mode

    def elided_text(self) -> str:
        """Возвращает текущую элидированную строку с учётом геометрии contentsRect."""
        w = self.contentsRect().width()
        if w <= 0:
            return self._full_text
        return QFontMetrics(self.font()).elidedText(self._full_text, self._elide_mode, w)

    def event(self, event: QEvent) -> bool:
        """Показ tooltip только при реальном сокращении текста (если не задан кастомный tooltip)."""
        if event.type() == QEvent.Type.ToolTip and self._custom_tooltip is None:
            if self.elided_text() == self._full_text:
                event.ignore()
                return False
        return super().event(event)

    def sizeHint(self) -> QSize:
        """Расчёт предпочтительного размера."""
        metrics = QFontMetrics(self.font())
        margins = self.contentsMargins()
        height = metrics.height() + margins.top() + margins.bottom()

        max_w = self.maximumWidth()
        if max_w < QWIDGETSIZE_MAX:
            natural_w = metrics.horizontalAdvance(self._full_text) + margins.left() + margins.right()
            return QSize(max(self.minimumWidth(), min(natural_w, max_w)), height)

        return QSize(self.minimumWidth(), height)

    def minimumSizeHint(self) -> QSize:
        metrics = QFontMetrics(self.font())
        margins = self.contentsMargins()
        height = metrics.height() + margins.top() + margins.bottom()
        return QSize(self.minimumWidth(), height)

    def paintEvent(self, event) -> None:
        """Отрисовка текста с учетом геометрии содержимого contentsRect, палитры и выравнивания."""
        rect = self.contentsRect()
        if rect.width() <= 0:
            return

        painter = QPainter(self)
        color_group = (
            QPalette.ColorGroup.Disabled
            if not self.isEnabled()
            else self.palette().currentColorGroup()
        )
        painter.setPen(self.palette().color(color_group, self.foregroundRole()))
        painter.drawText(rect, int(self.alignment()), self.elided_text())


class UrlLineEdit(QLineEdit):
    """Поле ввода URL со встроенной кнопкой загрузки и корректным расчетом геометрии."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText("https://ranobelib.me/ru/book/...")

        self.load_button = QToolButton(self)
        self.load_button.setIcon(get_svg_icon(SVG_URL_LOAD))
        self.load_button.setObjectName("loadButton")
        self.load_button.setToolTip("Загрузить")
        self.load_button.setVisible(False)
        self.load_button.setCursor(Qt.CursorShape.ArrowCursor)
        self.load_button.setFixedSize(22, 22)

        self.setTextMargins(0, 0, 24, 0)
        self.textChanged.connect(self._on_text_changed)

    def _on_text_changed(self, text: str) -> None:
        self.load_button.setVisible(bool(text.strip()))

    def resizeEvent(self, event: Optional[QResizeEvent]) -> None:
        super().resizeEvent(event)
        button_y = (self.height() - self.load_button.height()) // 2
        button_x = self.width() - self.load_button.width() - 3
        self.load_button.move(button_x, button_y)


def create_horizontal_separator(object_name: str = "menuSeparator") -> QFrame:
    """Создание тонкой горизонтальной линии-разделителя высотой 1px."""
    sep = QFrame()
    sep.setFixedHeight(1)
    if object_name:
        sep.setObjectName(object_name)
    return sep


def create_icon_button(
    icon: QIcon,
    tooltip: str = "",
    *,
    size: int = 16,
    icon_size: Optional[int] = None,
    object_name: Optional[str] = None,
    flat: bool = False,
    pointing_hand: bool = False,
) -> QPushButton:
    """
    Фабрика для создания компактных кнопок с иконками.

    :param icon: Иконка кнопки.
    :param tooltip: Всплывающая подсказка.
    :param size: Размер кнопки (ширина и высота).
    :param icon_size: Размер иконки. Если None, равен size.
    :param object_name: Имя объекта для стилей QSS.
    :param flat: Плоская кнопка без стандартного рельефа.
    :param pointing_hand: Использовать курсор PointingHandCursor при наведении.
    """
    btn = QPushButton()
    btn.setIcon(icon)
    btn.setFixedSize(size, size)
    actual_icon_size = icon_size if icon_size is not None else size
    btn.setIconSize(QSize(actual_icon_size, actual_icon_size))
    if tooltip:
        btn.setToolTip(tooltip)
    if object_name:
        btn.setObjectName(object_name)
    if flat:
        btn.setFlat(True)
    if pointing_hand:
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn
