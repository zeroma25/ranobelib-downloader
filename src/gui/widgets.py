"""
Общие переиспользуемые виджеты и UI-фабрики приложения.
"""

import time
from typing import List, Optional

from PyQt6.QtCore import QByteArray, QEvent, QPoint, QPointF, QRect, QRectF, QSize, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import (
    QEnterEvent,
    QFontMetrics,
    QIcon,
    QMouseEvent,
    QPaintEvent,
    QPainter,
    QPalette,
    QResizeEvent,
)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFrame,
    QLabel,
    QLayout,
    QLayoutItem,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyleOptionButton,
    QStyleOptionSpinBox,
    QToolButton,
    QWidget,
)

from .resources import (
    SVG_BROWSE_FOLDER,
    SVG_CHECKBOX_CHECKED,
    SVG_CHECKBOX_INDETERMINATE,
    SVG_CHEVRON_DOWN,
    SVG_CHEVRON_UP,
    SVG_HOURGLASS,
    SVG_URL_CANCEL,
    SVG_URL_GLOBE,
    SVG_URL_LOAD,
    SVG_URL_SPINNER,
    get_svg_icon,
    get_svg_pixmap,
    resolve_themed_svg,
)

QWIDGETSIZE_MAX = 16777215
PANEL_BAR_HEIGHT = 34
CHEVRON_ICON_SIZE = 10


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
            natural_w = metrics.horizontalAdvance(self._full_text) + margins.left() + margins.right() + 2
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


class HourglassWidget(QWidget):
    """Тематические SVG-часы с анимацией Qt."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("hourglassIndicator")
        self.setFixedSize(15, 15)
        self._running = False
        self._started_at = 0.0
        self._svg = ""
        self._renderer = QSvgRenderer(self)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self.update)

    def set_running(self, running: bool) -> None:
        if self._running == running:
            return
        self._running = running
        self._started_at = time.monotonic()
        if running and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._running:
            self._timer.start()

    def paintEvent(self, event) -> None:
        themed_svg = resolve_themed_svg(SVG_HOURGLASS)
        if self._svg != themed_svg:
            self._svg = themed_svg
            self._renderer.load(QByteArray(themed_svg.encode("utf-8")))
        if not self._renderer.isValid():
            return

        phase = (time.monotonic() - self._started_at) % 2.0 if self._running else 0.0
        sand = min(phase / 1.5, 1.0)
        turn = max(0.0, (phase - 1.5) / 0.5)
        angle = 180.0 * turn * turn * (3.0 - 2.0 * turn)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(self.width() / 24.0, self.height() / 24.0)
        painter.translate(12.0, 12.0)
        painter.rotate(angle)
        painter.translate(-12.0, -12.0)
        for element, opacity in (("upper", 1.0 - sand), ("lower", sand), ("frame", 1.0)):
            painter.setOpacity(opacity)
            self._renderer.render(painter, element, self._renderer.boundsOnElement(element))


class _UrlIndicatorWidget(QWidget):
    """Встроенный индикатор: SVG-глобус в idle, вращающийся SVG-спиннер в loading/cancelling."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._state: str = "idle"
        self._angle: float = 0.0
        self._renderers: dict[str, QSvgRenderer] = {}

        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._on_timer_tick)

    def _get_renderer(self, raw_svg: str) -> QSvgRenderer:
        themed_svg = resolve_themed_svg(raw_svg)
        renderer = self._renderers.get(themed_svg)
        if renderer is None or not renderer.isValid():
            renderer = QSvgRenderer(QByteArray(themed_svg.encode("utf-8")))
            self._renderers[themed_svg] = renderer
        return renderer

    def mousePressEvent(self, event: Optional[QMouseEvent]) -> None:
        parent = self.parent()
        if isinstance(parent, QLineEdit) and not parent.isReadOnly():
            parent.setFocus()
            parent.setCursorPosition(0)
        if event is not None:
            event.accept()

    def _on_timer_tick(self) -> None:
        self._angle = (self._angle + 20.0) % 360.0
        self.update()

    def set_state(self, state: str) -> None:
        if self._state == state:
            return
        self._state = state
        if state in ("loading", "cancelling"):
            if not self._timer.isActive():
                self._timer.start()
        else:
            if self._timer.isActive():
                self._timer.stop()
            self._angle = 0.0
        self.update()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self._timer.isActive():
            self._timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._state in ("loading", "cancelling") and not self._timer.isActive():
            self._timer.start()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())

        if self._state in ("loading", "cancelling"):
            renderer = self._get_renderer(SVG_URL_SPINNER)
            if renderer.isValid():
                painter.save()
                painter.translate(w / 2.0, h / 2.0)
                painter.rotate(self._angle)
                renderer.render(painter, QRectF(-w / 2.0, -h / 2.0, w, h))
                painter.restore()
        else:
            renderer = self._get_renderer(SVG_URL_GLOBE)
            if renderer.isValid():
                renderer.render(painter, QRectF(0.0, 0.0, w, h))


def update_line_edit_cursor(
    line_edit: QLineEdit,
    x: float,
    text_start_x: float,
    text_end_x: float,
) -> None:
    """Переключает форму курсора QLineEdit: ArrowCursor над иконками/отступами, IBeamCursor над текстом."""
    if not line_edit.isEnabled() or line_edit.isReadOnly():
        if line_edit.cursor().shape() != Qt.CursorShape.ArrowCursor:
            line_edit.setCursor(Qt.CursorShape.ArrowCursor)
        return

    if x < text_start_x or x >= text_end_x:
        if line_edit.cursor().shape() != Qt.CursorShape.ArrowCursor:
            line_edit.setCursor(Qt.CursorShape.ArrowCursor)
    else:
        if line_edit.cursor().shape() != Qt.CursorShape.IBeamCursor:
            line_edit.setCursor(Qt.CursorShape.IBeamCursor)


class CursorAdaptiveLineEdit(QLineEdit):
    """Базовое поле ввода с адаптивной формой курсора мыши над иконками, кнопками и текстом."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)

    def _get_text_start_x(self) -> float:
        """Координата X фактического начала области ввода текста."""
        left = float(self.textMargins().left())
        for child in self.children():
            if isinstance(child, QWidget) and (child.isVisible() or child.isVisibleTo(self)):
                geom = child.geometry()
                if geom.center().x() < self.width() / 2:
                    left = max(left, float(geom.right() + 1))
        return left

    def _get_text_end_x(self) -> float:
        """Координата X фактического конца области ввода текста."""
        right = float(self.width() - self.textMargins().right())
        for child in self.children():
            if isinstance(child, QWidget) and (child.isVisible() or child.isVisibleTo(self)):
                geom = child.geometry()
                if geom.center().x() >= self.width() / 2:
                    right = min(right, float(geom.left()))
        return right

    _leading_boundary_x = _get_text_start_x
    _trailing_boundary_x = _get_text_end_x

    def _update_mouse_cursor(self, x: float) -> None:
        """Обновление формы курсора мыши."""
        update_line_edit_cursor(self, x, self._get_text_start_x(), self._get_text_end_x())

    def mouseMoveEvent(self, event: Optional[QMouseEvent]) -> None:
        if event is not None:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                self._update_mouse_cursor(event.position().x())
            super().mouseMoveEvent(event)

    def enterEvent(self, event: Optional[QEnterEvent]) -> None:
        if event is not None:
            self._update_mouse_cursor(event.position().x())
            super().enterEvent(event)

    def leaveEvent(self, event: Optional[QEvent]) -> None:
        if self.isEnabled() and not self.isReadOnly():
            self.setCursor(Qt.CursorShape.IBeamCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        if event is not None:
            super().leaveEvent(event)

    def changeEvent(self, event: Optional[QEvent]) -> None:
        super().changeEvent(event)
        if event is not None and event.type() == QEvent.Type.EnabledChange:
            if not self.isEnabled():
                self.setCursor(Qt.CursorShape.ArrowCursor)
            else:
                self.setCursor(Qt.CursorShape.IBeamCursor)

    def mousePressEvent(self, event: Optional[QMouseEvent]) -> None:
        if not self.isEnabled():
            super().mousePressEvent(event)
            return

        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            if x < self._get_text_start_x():
                if not self.isReadOnly():
                    self.setFocus()
                    self.setCursorPosition(0)
                event.accept()
                return
            if x >= self._get_text_end_x():
                event.accept()
                return
        super().mousePressEvent(event)


class UrlLineEdit(CursorAdaptiveLineEdit):
    """Поле ввода URL со встроенным индикатором состояния и кнопкой действия."""

    TEXT_MARGIN_LEFT: int = 19
    TEXT_MARGIN_RIGHT: int = 26

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText("https://ranobelib.me/ru/book/...")
        self._state: str = "idle"

        self.indicator = _UrlIndicatorWidget(self)

        self.load_button = QToolButton(self)
        self.load_button.setIcon(get_svg_icon(SVG_URL_LOAD))
        self.load_button.setObjectName("loadButton")
        self.load_button.setToolTip("Открыть новеллу")
        self.load_button.setAccessibleName("Открыть новеллу")
        self.load_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.load_button.setVisible(False)
        self.load_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.load_button.setFixedSize(22, 22)

        self.setTextMargins(self.TEXT_MARGIN_LEFT, 0, self.TEXT_MARGIN_RIGHT, 0)
        self.textChanged.connect(self._on_text_changed)

    def _get_text_start_x(self) -> float:
        """Координата X фактического начала области ввода текста."""
        return float(self.indicator.x() + self.indicator.width() + 2)

    def _get_text_end_x(self) -> float:
        """Координата X фактического конца области ввода текста."""
        return float(self.width() - self.TEXT_MARGIN_RIGHT)

    @property
    def state(self) -> str:
        """Текущее состояние поля: idle, loading, cancelling."""
        return self._state

    def set_state(self, state: str) -> None:
        """Переключение состояния URL-поля: idle, loading, cancelling."""
        if state not in ("idle", "loading", "cancelling"):
            raise ValueError(f"Unknown UrlLineEdit state: {state}")

        self._state = state
        self.indicator.set_state(state)

        if state == "idle":
            self.setReadOnly(False)
            self.load_button.setEnabled(True)
            self.load_button.setIcon(get_svg_icon(SVG_URL_LOAD))
            self.load_button.setToolTip("Открыть новеллу")
            self.load_button.setAccessibleName("Открыть новеллу")
            self.load_button.setVisible(bool(self.text().strip()))
        elif state == "loading":
            self.setReadOnly(True)
            self.load_button.setEnabled(True)
            self.load_button.setIcon(get_svg_icon(SVG_URL_CANCEL))
            self.load_button.setToolTip("Отменить загрузку")
            self.load_button.setAccessibleName("Отменить загрузку")
            self.load_button.setVisible(True)
        elif state == "cancelling":
            self.setReadOnly(True)
            self.load_button.setEnabled(False)
            self.load_button.setIcon(get_svg_icon(SVG_URL_CANCEL))
            self.load_button.setToolTip("Отмена загрузки...")
            self.load_button.setAccessibleName("Отмена загрузки...")
            self.load_button.setVisible(True)

    def _on_text_changed(self, text: str) -> None:
        if self._state == "idle":
            self.load_button.setVisible(bool(text.strip()))

    def resizeEvent(self, event: Optional[QResizeEvent]) -> None:
        super().resizeEvent(event)
        indicator_y = (self.height() - self.indicator.height()) // 2
        indicator_x = 6
        self.indicator.move(indicator_x, indicator_y)

        button_y = (self.height() - self.load_button.height()) // 2
        button_x = self.width() - self.load_button.width() - 3
        self.load_button.move(button_x, button_y)


class PathLineEdit(CursorAdaptiveLineEdit):
    """Немое readonly-поле пути со встроенной кнопкой выбора каталога."""

    TEXT_MARGIN_RIGHT: int = 26

    browse_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setAccessibleName("Папка сохранения")

        self.browse_button = QToolButton(self)
        self.browse_button.setIcon(get_svg_icon(SVG_BROWSE_FOLDER))
        self.browse_button.setIconSize(QSize(18, 18))
        self.browse_button.setObjectName("browseButton")
        self.browse_button.setToolTip("Выбрать папку сохранения")
        self.browse_button.setAccessibleName("Выбрать папку сохранения")
        self.browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.browse_button.setFixedSize(22, 22)
        self.browse_button.clicked.connect(self.browse_requested)

        self.setTextMargins(0, 0, self.TEXT_MARGIN_RIGHT, 0)

    def _get_text_end_x(self) -> float:
        """Координата X фактического конца области ввода текста."""
        return float(self.width() - self.TEXT_MARGIN_RIGHT)

    def resizeEvent(self, event: Optional[QResizeEvent]) -> None:
        super().resizeEvent(event)
        button_y = (self.height() - self.browse_button.height()) // 2
        button_x = self.width() - self.browse_button.width() - 3
        self.browse_button.move(button_x, button_y)


class FlowLayout(QLayout):
    """Компоновщик с автоматическим переносом виджетов по строкам (Flow / Wrap)."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        margin: int = 0,
        h_spacing: int = 4,
        v_spacing: int = 4,
    ) -> None:
        super().__init__(parent)
        self._item_list: List[QLayoutItem] = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item: QLayoutItem) -> None:
        self._item_list.append(item)

    def horizontalSpacing(self) -> int:
        return self._h_spacing

    def verticalSpacing(self) -> int:
        return self._v_spacing

    def count(self) -> int:
        return len(self._item_list)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._item_list):
            return self._item_list[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._item_list):
            return self._item_list.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._item_list:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective_rect = rect.adjusted(
            margins.left(), margins.top(), -margins.right(), -margins.bottom()
        )
        x = effective_rect.x()
        y = effective_rect.y()
        line_height = 0

        for item in self._item_list:
            space_x = self.horizontalSpacing()
            space_y = self.verticalSpacing()
            item_hint = item.sizeHint()
            next_x = x + item_hint.width() + space_x
            if next_x - space_x > effective_rect.right() and line_height > 0:
                x = effective_rect.x()
                y = y + line_height + space_y
                next_x = x + item_hint.width() + space_x
                line_height = 0

            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item_hint))

            x = next_x
            line_height = max(line_height, item_hint.height())

        return y + line_height - rect.y() + margins.bottom()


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


class GlyphCheckBox(QCheckBox):
    """QCheckBox с белым SVG-глифом поверх акцентного квадрата (единый вид с деревом)."""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)

    def paintEvent(self, event) -> None:
        """Отрисовка чекбокса: стандартный рендер QSS плюс наложение SVG-глифа."""
        super().paintEvent(event)

        state = self.checkState()
        if state == Qt.CheckState.Unchecked:
            return

        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        rect = self.style().subElementRect(
            QStyle.SubElement.SE_CheckBoxIndicator, opt, self
        )
        if rect.isEmpty() or rect.width() <= 0 or rect.height() <= 0:
            return

        svg = (
            SVG_CHECKBOX_CHECKED
            if state == Qt.CheckState.Checked
            else SVG_CHECKBOX_INDETERMINATE
        )
        pm = get_svg_pixmap(svg, width=11, height=11)
        if pm.isNull():
            return

        dpr = pm.devicePixelRatio() or 1.0
        w, h = pm.width() / dpr, pm.height() / dpr
        gx = rect.x() + (rect.width() - w) / 2.0
        gy = rect.y() + (rect.height() - h) / 2.0

        p = QPainter(self)
        if not p.isActive():
            return
        try:
            if not self.isEnabled():
                p.setOpacity(0.6)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawPixmap(QPointF(gx, gy), pm)
        finally:
            p.end()


class ThemedComboBox(QComboBox):
    """QComboBox со встроенной векторной стрелкой-шевроном из ресурсов под активную тему."""

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)

        if self.width() < 16 or self.height() < 10:
            return

        painter = QPainter(self)
        if not painter.isActive():
            return
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            icon = get_svg_icon(SVG_CHEVRON_DOWN)
            mode = QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled
            cx = self.width() - 10
            cy = self.height() // 2
            target = QRect(cx - CHEVRON_ICON_SIZE // 2, cy - CHEVRON_ICON_SIZE // 2, CHEVRON_ICON_SIZE, CHEVRON_ICON_SIZE)
            icon.paint(painter, target, Qt.AlignmentFlag.AlignCenter, mode)
        finally:
            painter.end()


class ThemedSpinBox(QSpinBox):
    """QSpinBox с тематическими SVG-стрелками без изменения стандартного ввода."""

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        painter = QPainter(self)
        if not painter.isActive():
            return
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            for control, flag, svg in (
                (QStyle.SubControl.SC_SpinBoxUp, QAbstractSpinBox.StepEnabledFlag.StepUpEnabled, SVG_CHEVRON_UP),
                (QStyle.SubControl.SC_SpinBoxDown, QAbstractSpinBox.StepEnabledFlag.StepDownEnabled, SVG_CHEVRON_DOWN),
            ):
                button_rect = self.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option, control, self)
                size = min(CHEVRON_ICON_SIZE, button_rect.width() - 2, button_rect.height() - 2)
                if size <= 0:
                    continue
                target = QRect(0, 0, size, size)
                target.moveCenter(button_rect.center())
                enabled = self.isEnabled() and bool(option.stepEnabled & flag)
                mode = QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled
                get_svg_icon(svg).paint(painter, target, Qt.AlignmentFlag.AlignCenter, mode)
        finally:
            painter.end()
