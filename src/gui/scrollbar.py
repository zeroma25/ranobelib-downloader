"""
Кастомный оверлей-скроллбар с плавающей компоновкой.
"""

from functools import partial
from typing import Any, Optional, Tuple

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QTimer,
    Qt,
    pyqtProperty,
)
from PyQt6.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QScrollBar,
    QWidget,
)

from .theme import get_current_tokens, get_theme_manager


class CustomScrollBar(QScrollBar):
    """Тонкий полупрозрачный скроллбар, разворачивающийся при наведении."""

    THIN_WIDTH = 2
    THICK_WIDTH = 6
    TRACK_SIZE = 12
    ARROW_BUTTON_LEN = 14
    ARROW_ICON_SCALE = 0.26
    ARROW_ICON_RADIUS = 1.2
    ARROW_ACTIVE_SCALE = 1.2
    MIN_HANDLE_LEN = 30

    HIDE_DELAY_MS = 2000
    FADE_MS = 180
    EXPAND_MS = 120
    REPEAT_DELAY_MS = 350
    REPEAT_INTERVAL_MS = 60

    def __init__(
        self,
        orientation: Qt.Orientation,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(orientation, parent)
        self.setObjectName("customOverlayScrollBar")

        tokens = get_current_tokens()
        self._color_normal = QColor(tokens.scrollbar_handle)
        self._color_pressed = QColor(tokens.scrollbar_handle_pressed)
        self._color_bg = QColor(tokens.scrollbar_track_bg)

        try:
            tm = get_theme_manager()
            tm.theme_changed.connect(self._on_theme_changed)

            def _safe_disconnect(*_args: Any) -> None:
                try:
                    tm.theme_changed.disconnect(self._on_theme_changed)
                except (RuntimeError, TypeError):
                    pass

            self.destroyed.connect(_safe_disconnect)
        except Exception:
            pass

        self._opacity = 0.0
        self._expand_progress = 0.0
        self._expanded = False
        self._bar_hovered = False
        self._hovered_arrow = 0
        self._pressed_arrow = 0

        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        if orientation == Qt.Orientation.Vertical:
            self.setMinimumWidth(self.TRACK_SIZE)
            self.resize(self.TRACK_SIZE, 100)
        else:
            self.setMinimumHeight(self.TRACK_SIZE)
            self.resize(100, self.TRACK_SIZE)

        self._opacity_anim = QPropertyAnimation(self, b"barOpacity", self)
        self._opacity_anim.setDuration(self.FADE_MS)
        self._opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._expand_anim = QPropertyAnimation(self, b"expandProgress", self)
        self._expand_anim.setDuration(self.EXPAND_MS)
        self._expand_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._on_hide_timeout)

        self._sub_rect = QRectF()
        self._add_rect = QRectF()

        self._repeat_direction = 0
        self._repeat_amount = 0
        self._repeat_page = False
        self._repeat_first = True
        self._repeat_timer = QTimer(self)
        self._repeat_timer.timeout.connect(self._on_repeat)

        self._dragging = False
        self._drag_offset_in_handle = 0.0
        self._page_direction = 0
        self._page_target = 0.0
        self._repositioning = False
        self._real_scrollbar: Optional[QScrollBar] = None

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.valueChanged.connect(lambda _: self.notify_activity())

    def _on_theme_changed(self, user_mode: str, effective_theme: str, tokens: Any) -> None:
        """Слот динамического обновления цветов при переключении темы."""
        self._color_normal = QColor(tokens.scrollbar_handle)
        self._color_pressed = QColor(tokens.scrollbar_handle_pressed)
        self._color_bg = QColor(tokens.scrollbar_track_bg)
        self.update()

    def hideEvent(self, event) -> None:
        """Сброс состояния перетаскивания и остановка таймеров при скрытии виджета."""
        self._dragging = False
        self.setSliderDown(False)
        self._repeat_timer.stop()
        self._hide_timer.stop()
        self._expand_anim.stop()
        self._pressed_arrow = 0
        self._page_direction = 0
        self._bar_hovered = False
        self._expanded = False
        self._expand_progress = 0.0
        super().hideEvent(event)

    def setSliderDown(self, down: bool) -> None:
        super().setSliderDown(down)
        if self._real_scrollbar is not None:
            try:
                self._real_scrollbar.setSliderDown(down)
            except RuntimeError:
                pass

    def wheelEvent(self, event) -> None:
        """Проброс колеса мыши в родительский viewport для единообразного масштабирования и скролла."""
        parent = self.parentWidget()
        if parent is not None:
            QApplication.sendEvent(parent, event)
            return
        super().wheelEvent(event)

    def pageStep(self) -> int:
        if self._real_scrollbar is not None:
            try:
                ps = self._real_scrollbar.pageStep()
                if ps > 0:
                    return ps
            except RuntimeError:
                pass
        return super().pageStep()

    def singleStep(self) -> int:
        if self._real_scrollbar is not None:
            try:
                ss = self._real_scrollbar.singleStep()
                if ss > 0:
                    return ss
            except RuntimeError:
                pass
        return super().singleStep()

    def maximum(self) -> int:
        if self._real_scrollbar is not None:
            try:
                return self._real_scrollbar.maximum()
            except RuntimeError:
                pass
        return super().maximum()

    def minimum(self) -> int:
        if self._real_scrollbar is not None:
            try:
                return self._real_scrollbar.minimum()
            except RuntimeError:
                pass
        return super().minimum()

    def moveEvent(self, event) -> None:
        """Защита от смещения при вызове QWidget::scroll родителем."""
        super().moveEvent(event)
        if getattr(self, "_repositioning", False):
            return
        parent = self.parentWidget()
        if parent is None:
            return
        track = self.TRACK_SIZE
        if self.orientation() == Qt.Orientation.Vertical:
            target_x = parent.width() - track
            target_y = 0
        else:
            target_x = 0
            target_y = parent.height() - track

        if self.x() != target_x or self.y() != target_y:
            self._repositioning = True
            try:
                self.move(target_x, target_y)
            finally:
                self._repositioning = False

    def _get_opacity(self) -> float:
        return self._opacity

    def _set_opacity(self, value: float) -> None:
        self._opacity = value
        invisible = value < 0.5
        if invisible != self.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents):
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, invisible)
            if invisible:
                self._bar_hovered = False
                self._set_expanded(False)
            else:
                cursor_pos = self.mapFromGlobal(QCursor.pos())
                if self.rect().contains(cursor_pos):
                    self._bar_hovered = True
                    self._set_expanded(True)
                    self._hide_timer.stop()
        self.update()

    barOpacity = pyqtProperty(float, _get_opacity, _set_opacity)

    def _get_expand_progress(self) -> float:
        return self._expand_progress

    def _set_expand_progress(self, value: float) -> None:
        self._expand_progress = value
        self.update()

    expandProgress = pyqtProperty(float, _get_expand_progress, _set_expand_progress)

    def _set_expanded(self, expand: bool) -> None:
        if self._expanded == expand:
            return
        self._expanded = expand
        self._animate(self._expand_anim, self._expand_progress, 1.0 if expand else 0.0)

    def _animate(self, anim: QPropertyAnimation, current: float, target: float) -> None:
        anim.stop()
        anim.setStartValue(float(current))
        anim.setEndValue(float(target))
        anim.start()

    def notify_activity(self) -> None:
        """Вызывать при наведении/движении/скролле над областью прокрутки."""
        if not self.isVisible():
            return
        if self._opacity_anim.state() == QPropertyAnimation.State.Running:
            if self._opacity_anim.endValue() != 1.0:
                self._animate(self._opacity_anim, self._opacity, 1.0)
        elif self._opacity < 1.0:
            self._animate(self._opacity_anim, self._opacity, 1.0)
        self._schedule_hide()

    def _schedule_hide(self) -> None:
        self._hide_timer.stop()
        if not (self._bar_hovered or self.isSliderDown() or self._pressed_arrow):
            self._hide_timer.start(self.HIDE_DELAY_MS)

    def _on_hide_timeout(self) -> None:
        if not (self._bar_hovered or self.isSliderDown() or self._pressed_arrow):
            self._animate(self._opacity_anim, self._opacity, 0.0)

    def hide_overlay(self) -> None:
        """Принудительно свернуть и скрыть бар."""
        self._bar_hovered = False
        self._set_expanded(False)
        self._hide_timer.stop()
        self._repeat_timer.stop()
        self._dragging = False
        self.setSliderDown(False)
        self._pressed_arrow = 0
        self._page_direction = 0
        if self._opacity > 0.003:
            self._animate(self._opacity_anim, self._opacity, 0.0)

    def enterEvent(self, event) -> None:
        self._bar_hovered = True
        self._hide_timer.stop()
        self._animate(self._opacity_anim, self._opacity, 1.0)
        self._set_expanded(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._bar_hovered = False
        self._hovered_arrow = 0
        if not self.isSliderDown():
            self._set_expanded(False)
            self._schedule_hide()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._drag_to(event.position())
            event.accept()
            return
        if self._page_direction != 0:
            self._page_target = self._pos_along(event.position())

        pos = event.position()
        if self._pressed_arrow != 0:
            super().mouseMoveEvent(event)
            return

        hovered = (-1 if self._sub_rect.contains(pos)
                   else 1 if self._add_rect.contains(pos) else 0) if self._expanded else 0
        if hovered != self._hovered_arrow:
            self._hovered_arrow = hovered
            self.update()
        self.notify_activity()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        pos = event.position()

        if not self._sub_rect.isEmpty() and not self._add_rect.isEmpty():
            for rect, direction in ((self._sub_rect, -1), (self._add_rect, 1)):
                if rect.contains(pos):
                    self._set_expanded(True)
                    self._pressed_arrow = direction
                    self._hide_timer.stop()
                    self._advance(direction, self.singleStep())
                    self._start_repeat(direction, self.singleStep(), page=False)
                    self.update()
                    event.accept()
                    return

        if self._handle_hit_rect().contains(pos):
            metrics = self._metrics()
            if metrics is not None:
                _arrow, _available, handle_pos, _handle_len = metrics
                self._drag_offset_in_handle = self._pos_along(pos) - handle_pos
            else:
                self._drag_offset_in_handle = 0.0
            self._dragging = True
            self.setSliderDown(True)
            self._hide_timer.stop()
            self.update()
            event.accept()
            return

        metrics = self._metrics()
        if metrics is not None:
            _arrow, _available, handle_pos, handle_len = metrics
            along = self._pos_along(pos)
            direction = -1 if along < handle_pos else 1
            self._page_direction = direction
            self._page_target = along
            self._hide_timer.stop()
            self._advance(direction, self.pageStep())
            self._start_repeat(direction, self.pageStep(), page=True)
            self.update()
            event.accept()
            return

        super().mousePressEvent(event)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        self._repeat_timer.stop()
        if self._dragging:
            self._dragging = False
            self.setSliderDown(False)
        self._pressed_arrow = 0
        self._page_direction = 0
        self.update()
        if not self.underMouse():
            self._bar_hovered = False
            self._set_expanded(False)
        self._schedule_hide()
        event.accept()

    def _drag_to(self, point) -> None:
        metrics = self._metrics()
        if metrics is None:
            return
        arrow, available, _handle_pos, handle_len = metrics
        pos_range = available - handle_len
        span = self.maximum() - self.minimum()
        if pos_range <= 0 or span <= 0:
            return
        new_handle_pos = self._pos_along(point) - self._drag_offset_in_handle - arrow
        ratio = max(0.0, min(1.0, new_handle_pos / pos_range))
        self.setValue(self.minimum() + round(ratio * span))

    def _advance(self, direction: int, amount: int) -> None:
        self.setValue(self.value() + direction * amount)

    def _start_repeat(self, direction: int, amount: int, page: bool) -> None:
        self._repeat_direction = direction
        self._repeat_amount = amount
        self._repeat_page = page
        self._repeat_first = True
        self._repeat_timer.start(self.REPEAT_DELAY_MS)

    def _on_repeat(self) -> None:
        if self._pressed_arrow != 0:
            rect = self._sub_rect if self._pressed_arrow < 0 else self._add_rect
            cursor_pos = QPointF(self.mapFromGlobal(QCursor.pos()))
            if not rect.contains(cursor_pos):
                return

        if self._repeat_page and self._page_reached():
            self._repeat_timer.stop()
            return
        if self._repeat_first:
            self._repeat_first = False
            self._repeat_timer.start(self.REPEAT_INTERVAL_MS)
        self._advance(self._repeat_direction, self._repeat_amount)

    def _page_reached(self) -> bool:
        metrics = self._metrics()
        if metrics is None:
            return True
        _arrow, _available, handle_pos, handle_len = metrics
        if self._page_direction < 0:
            return handle_pos <= self._page_target
        return self._page_target <= handle_pos + handle_len

    def _pos_along(self, point) -> float:
        return point.y() if self.orientation() == Qt.Orientation.Vertical else point.x()

    def _metrics(self) -> Optional[Tuple[float, float, float, float]]:
        """Общая геометрия для paint, захвата и пейджинга."""
        vertical = self.orientation() == Qt.Orientation.Vertical
        total = self.height() if vertical else self.width()
        arrow = self.ARROW_BUTTON_LEN
        available = total - 2 * arrow
        page_step = self.pageStep()
        value_range = self.maximum() - self.minimum() + page_step
        if value_range <= 0 or available <= 0:
            return None
        handle_len = max(int(available * page_step / value_range), self.MIN_HANDLE_LEN)
        handle_len = min(handle_len, available)
        pos_range = available - handle_len
        span = self.maximum() - self.minimum()
        offset = 0.0 if span == 0 else pos_range * (self.value() - self.minimum()) / span
        return arrow, available, arrow + offset, handle_len

    def _handle_rect(self) -> QRectF:
        """Видимый прямоугольник ползунка с плавной интерполяцией толщины."""
        metrics = self._metrics()
        if metrics is None:
            return QRectF()
        _arrow, _available, handle_pos, handle_len = metrics
        thickness = self.THIN_WIDTH + (self.THICK_WIDTH - self.THIN_WIDTH) * self._expand_progress
        handle_offset = (self.TRACK_SIZE + self.THICK_WIDTH) / 2 - thickness
        if self.orientation() == Qt.Orientation.Vertical:
            return QRectF(handle_offset, handle_pos, thickness, handle_len)
        return QRectF(handle_pos, handle_offset, handle_len, thickness)

    def _handle_hit_rect(self) -> QRectF:
        """Зона захвата: вся ширина колонки на длине ползунка."""
        metrics = self._metrics()
        if metrics is None:
            return QRectF()
        _arrow, _available, handle_pos, handle_len = metrics
        if self.orientation() == Qt.Orientation.Vertical:
            return QRectF(0, handle_pos, self.width(), handle_len)
        return QRectF(handle_pos, 0, handle_len, self.height())

    def _update_arrow_rects(self) -> None:
        """Прямоугольники кнопок-стрелок с защитой от малых размеров вьюпорта."""
        vertical = self.orientation() == Qt.Orientation.Vertical
        total = self.height() if vertical else self.width()
        arrow = self.ARROW_BUTTON_LEN
        if total < 2 * arrow:
            self._sub_rect = QRectF()
            self._add_rect = QRectF()
            return

        if vertical:
            self._sub_rect = QRectF(0, 0, self.TRACK_SIZE, arrow)
            self._add_rect = QRectF(0, total - arrow, self.TRACK_SIZE, arrow)
        else:
            self._sub_rect = QRectF(0, 0, arrow, self.TRACK_SIZE)
            self._add_rect = QRectF(total - arrow, 0, arrow, self.TRACK_SIZE)

    def resizeEvent(self, event) -> None:
        self._update_arrow_rects()
        super().resizeEvent(event)

    def _draw_arrow(self, painter: QPainter, rect: QRectF, sign: int) -> None:
        """Треугольная стрелка внутри rect с учетом прогресса раскрытия."""
        if rect.isEmpty() or self._expand_progress <= 0.003:
            return
        pressed = self._pressed_arrow == sign
        color = QColor(self._color_pressed if pressed else self._color_normal)
        color.setAlphaF(color.alphaF() * self._expand_progress)
        s = min(rect.width(), rect.height()) * self.ARROW_ICON_SCALE
        if pressed:
            s /= self.ARROW_ACTIVE_SCALE
        elif self._hovered_arrow == sign:
            s *= self.ARROW_ACTIVE_SCALE
        painter.save()
        painter.translate(rect.center())
        if self.orientation() == Qt.Orientation.Horizontal:
            painter.rotate(-90)
        if sign > 0:
            painter.rotate(180)
        path = QPainterPath()
        path.moveTo(-s, s * 0.6)
        path.lineTo(s, s * 0.6)
        path.lineTo(0, -s * 0.6)
        path.closeSubpath()
        pen = QPen(color, self.ARROW_ICON_RADIUS)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(color)
        painter.drawPath(path)
        painter.restore()

    def paintEvent(self, event) -> None:
        vertical = self.orientation() == Qt.Orientation.Vertical
        total = self.height() if vertical else self.width()

        if self._opacity <= 0.003:
            return

        handle_rect = self._handle_rect()
        if handle_rect.isNull():
            return

        handle_color = QColor(self._color_pressed if self.isSliderDown() else self._color_normal)
        thickness = handle_rect.width() if vertical else handle_rect.height()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._opacity)

        if self._expand_progress > 0.003:
            bg_rect = QRectF(self.rect())
            bg_color = QColor(self._color_bg)
            bg_color.setAlphaF(bg_color.alphaF() * self._expand_progress)
            painter.fillRect(bg_rect, bg_color)

        path = QPainterPath()
        path.addRoundedRect(handle_rect, thickness / 2, thickness / 2)
        painter.fillPath(path, handle_color)

        if self._expand_progress > 0.003:
            self._draw_arrow(painter, self._sub_rect, -1)
            self._draw_arrow(painter, self._add_rect, +1)


class _FloatingScrollSync(QObject):
    """Двусторонняя связь floating-баров со скрытыми нативными скроллбарами."""

    _ACTIVITY_EVENTS = (
        QEvent.Type.Enter,
        QEvent.Type.MouseMove,
        QEvent.Type.HoverMove,
        QEvent.Type.Wheel,
    )

    def __init__(
        self,
        scroll_area: QAbstractScrollArea,
        v_overlay: CustomScrollBar,
        h_overlay: CustomScrollBar,
    ) -> None:
        super().__init__(scroll_area)
        self._area = scroll_area
        self._v = v_overlay
        self._h = h_overlay
        self._real_v = scroll_area.verticalScrollBar()
        self._real_h = scroll_area.horizontalScrollBar()
        self._v._real_scrollbar = self._real_v
        self._h._real_scrollbar = self._real_h
        self._guard = False

        for real, overlay in ((self._real_v, self._v), (self._real_h, self._h)):
            real.rangeChanged.connect(partial(self._pull_range, overlay, real))
            real.valueChanged.connect(partial(self._pull_value, overlay, real))
            overlay.valueChanged.connect(partial(self._push, real))

        viewport = scroll_area.viewport()
        viewport.installEventFilter(self)
        viewport.setMouseTracking(True)
        viewport.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

        self._pull_range(self._v, self._real_v)
        self._pull_range(self._h, self._real_h)

    def _pull_range(self, overlay: CustomScrollBar, real: QScrollBar, *_args: Any) -> None:
        """Синхронизация диапазона/шага/видимости и пересчёт геометрии."""
        if self._guard:
            return
        self._guard = True
        try:
            super(CustomScrollBar, overlay).setRange(real.minimum(), real.maximum())
            super(CustomScrollBar, overlay).setPageStep(real.pageStep())
            super(CustomScrollBar, overlay).setSingleStep(real.singleStep())
            if not overlay.isSliderDown():
                overlay.setValue(real.value())
        finally:
            self._guard = False

        visible = real.maximum() > real.minimum()
        overlay.setVisible(visible)
        if not visible:
            overlay._opacity_anim.stop()
            overlay._expand_anim.stop()
            overlay._hide_timer.stop()
            overlay._opacity = 0.0
            overlay._expand_progress = 0.0
            overlay._bar_hovered = False
            overlay._expanded = False
            overlay.update()
        self.reposition(sync=True)

    def _pull_value(self, overlay: CustomScrollBar, real: QScrollBar, *_args: Any) -> None:
        """Синхронизация значения при скролле контента с фиксацией положения оверлея."""
        if self._guard:
            return
        self._guard = True
        try:
            if not overlay.isSliderDown():
                overlay.setValue(real.value())
        finally:
            self._guard = False
        self.reposition(sync=False)

    def _push(self, real: QScrollBar, value: int) -> None:
        if not self._guard:
            self._guard = True
            try:
                real.setValue(value)
            finally:
                self._guard = False
            self.reposition(sync=False)

    def _sync_from_real(self) -> None:
        """Синхронизация диапазона, шага и видимости из реального скроллбара."""
        if self._guard:
            return
        for real, overlay in ((self._real_v, self._v), (self._real_h, self._h)):
            cur_ps = super(CustomScrollBar, overlay).pageStep()
            if cur_ps != real.pageStep():
                super(CustomScrollBar, overlay).setPageStep(real.pageStep())
            cur_ss = super(CustomScrollBar, overlay).singleStep()
            if cur_ss != real.singleStep():
                super(CustomScrollBar, overlay).setSingleStep(real.singleStep())
            if (
                super(CustomScrollBar, overlay).minimum() != real.minimum()
                or super(CustomScrollBar, overlay).maximum() != real.maximum()
            ):
                super(CustomScrollBar, overlay).setRange(real.minimum(), real.maximum())
            visible = real.maximum() > real.minimum()
            if overlay.isVisible() != visible:
                overlay.setVisible(visible)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        try:
            ev_type = event.type()
            if ev_type in self._ACTIVITY_EVENTS:
                self._sync_from_real()
                for bar in (self._v, self._h):
                    bar.notify_activity()
            elif ev_type in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest) and obj is self._area.viewport():
                self.reposition(sync=True)
        except RuntimeError:
            pass
        return False

    def reposition(self, sync: bool = True) -> None:
        if sync:
            self._sync_from_real()
        viewport = self._area.viewport()
        track = CustomScrollBar.TRACK_SIZE
        self._v._repositioning = True
        self._h._repositioning = True
        try:
            self._v.setGeometry(
                viewport.width() - track, 0, track + 1,
                viewport.height() - (track if self._h.isVisible() else 0),
            )
            self._h.setGeometry(
                0, viewport.height() - track,
                viewport.width() - (track if self._v.isVisible() else 0), track + 1,
            )
        finally:
            self._v._repositioning = False
            self._h._repositioning = False
        if sync:
            self._v.raise_()
            self._h.raise_()


def apply_custom_scrollbars_floating(
    scroll_area: QAbstractScrollArea,
) -> Tuple[CustomScrollBar, CustomScrollBar]:
    """Floating-оверлей: контент на всю ширину, бар всплывает сверху."""
    existing = getattr(scroll_area, "_custom_scrollbars", None)
    if existing is not None:
        try:
            existing[0].isVisible()
            return existing
        except RuntimeError:
            pass

    scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    v_bar = CustomScrollBar(Qt.Orientation.Vertical, scroll_area.viewport())
    h_bar = CustomScrollBar(Qt.Orientation.Horizontal, scroll_area.viewport())
    v_bar.show()
    h_bar.show()

    sync = _FloatingScrollSync(scroll_area, v_bar, h_bar)
    scroll_area._custom_scrollbars = (v_bar, h_bar)
    scroll_area._custom_scroll_sync = sync
    return v_bar, h_bar
