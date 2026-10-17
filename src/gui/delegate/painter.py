"""
Отрисовка элементов строк дерева: индикаторы чекбоксов, бейджи, маркеры и заголовки.
"""

from typing import TYPE_CHECKING, Any, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from ..branch_visual import (
    BADGE_PAD_H,
    BADGE_SHAPE_PREFIX,
    BADGE_SLACK,
    draw_cache_badge,
    draw_shape,
    draw_team_badge,
)
from ..resources import (
    SVG_CHECKBOX_CHECKED,
    SVG_CHECKBOX_INDETERMINATE,
    get_svg_pixmap,
)
from ..theme import get_current_tokens
from .geometry import (
    BRANCH_SHAPE_ROLE,
    MARKER_DESCRIPTORS_ROLE,
    MARKER_STATES_ROLE,
    TEAM_COLOR_ROLE,
    RowGeometry,
)

if TYPE_CHECKING:
    from .item_delegate import ChapterItemDelegate


def _get_elide_mode(options: QStyleOptionViewItem) -> Qt.TextElideMode:
    """Возвращает режим сокращения текста с подстановкой ElideRight вместо ElideNone."""
    return (
        options.textElideMode
        if options.textElideMode != Qt.TextElideMode.ElideNone
        else Qt.TextElideMode.ElideRight
    )


def draw_indicator_glyph(
    painter: Optional[QPainter],
    option: QStyleOptionViewItem,
    index: Any,
    widget: Optional[QWidget] = None,
    delegate: Optional[QStyledItemDelegate] = None,
) -> None:
    """Отрисовка SVG-глифа (галочки или полоски) поверх квадрата чекбокса."""
    if not painter or not painter.isActive() or index.column() != 0:
        return

    raw_state = index.data(Qt.ItemDataRole.CheckStateRole)
    if raw_state is None:
        raw_state = option.checkState
    try:
        check_state = Qt.CheckState(raw_state)
    except (ValueError, TypeError):
        return

    if check_state not in (Qt.CheckState.Checked, Qt.CheckState.PartiallyChecked):
        return

    target_widget = widget or option.widget
    if target_widget is None and delegate is not None and isinstance(delegate.parent(), QWidget):
        target_widget = delegate.parent()

    style = target_widget.style() if target_widget else QApplication.style()
    if not style:
        return

    opt = QStyleOptionViewItem(option)
    if delegate is not None:
        delegate.initStyleOption(opt, index)
    if opt.widget is None:
        opt.widget = target_widget

    if not (opt.features & QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator):
        return

    check_rect = style.subElementRect(
        QStyle.SubElement.SE_ItemViewItemCheckIndicator,
        opt,
        target_widget,
    )
    if check_rect.isEmpty() or check_rect.width() <= 0 or check_rect.height() <= 0:
        return

    svg_str = (
        SVG_CHECKBOX_CHECKED
        if check_state == Qt.CheckState.Checked
        else SVG_CHECKBOX_INDETERMINATE
    )
    pixmap = get_svg_pixmap(svg_str, width=11, height=11)
    if pixmap.isNull():
        return

    dpr = pixmap.devicePixelRatio() or 1.0
    w = pixmap.width() / dpr
    h = pixmap.height() / dpr
    gx = check_rect.x() + (check_rect.width() - w) / 2.0
    gy = check_rect.y() + (check_rect.height() - h) / 2.0

    painter.save()
    if not (opt.state & QStyle.StateFlag.State_Enabled):
        painter.setOpacity(0.6)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawPixmap(QPointF(gx, gy), pixmap)
    painter.restore()


def paint_delegate_row(
    painter: Optional[QPainter],
    option: QStyleOptionViewItem,
    index: Any,
    geom: RowGeometry,
    delegate: "ChapterItemDelegate",
    widget: Optional[QWidget] = None,
) -> None:
    """Отрисовка компактной строки главы или подробной дочерней строки."""
    target_widget = widget or option.widget
    if target_widget is None and isinstance(delegate.parent(), QWidget):
        target_widget = delegate.parent()

    if not geom.is_compact_row and not geom.is_child_leaf:
        option_vol = QStyleOptionViewItem(option)
        option_vol.showDecorationSelected = True
        w = option_vol.widget or target_widget
        if delegate._is_indicator_hovered(w, option_vol, index):
            option_vol.state |= QStyle.StateFlag.State_MouseOver
        else:
            option_vol.state &= ~QStyle.StateFlag.State_MouseOver
        QStyledItemDelegate.paint(delegate, painter, option_vol, index)
        draw_indicator_glyph(painter, option, index, widget=target_widget, delegate=delegate)
        return

    options = QStyleOptionViewItem(option)
    delegate.initStyleOption(options, index)
    options.showDecorationSelected = True

    style = target_widget.style() if target_widget else QApplication.style()

    options_no_text = QStyleOptionViewItem(options)
    options_no_text.text = ""
    options_no_text.showDecorationSelected = True
    options_no_text.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDisplay

    is_sel = bool(options.state & QStyle.StateFlag.State_Selected)
    if is_sel and painter:
        painter.fillRect(option.rect, options.palette.color(QPalette.ColorRole.Highlight))

    if delegate._is_indicator_hovered(target_widget, options_no_text, index):
        options_no_text.state |= QStyle.StateFlag.State_MouseOver
    else:
        options_no_text.state &= ~QStyle.StateFlag.State_MouseOver

    if style:
        style.drawControl(
            QStyle.ControlElement.CE_ItemViewItem,
            options_no_text,
            painter,
            target_widget,
        )

    draw_indicator_glyph(painter, options, index, widget=target_widget, delegate=delegate)

    if not painter:
        return

    painter.save()
    elide_mode = _get_elide_mode(options)
    draw_alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

    if geom.is_compact_row:
        if geom.title_rect and geom.title_rect.width() > 0:
            fm = painter.fontMetrics()
            elided_title = fm.elidedText(geom.title_text, elide_mode, int(geom.title_rect.width()))
            painter.setPen(options.palette.color(QPalette.ColorRole.Text))
            painter.drawText(geom.title_rect, draw_alignment, elided_title)

        if geom.team_rect and geom.team_text and geom.team_color and geom.team_rect.width() > 0:
            is_dark = True
            try:
                is_dark = get_current_tokens().is_dark
            except Exception:
                pass
            team_font, _ = delegate._get_cached_team_font_and_metrics(painter.font())
            marker_shape = None
            if not delegate.branch_checkboxes_visible:
                descriptors = index.data(MARKER_DESCRIPTORS_ROLE) or []
                if len(descriptors) == 1:
                    marker_shape = descriptors[0].shape
            draw_team_badge(
                painter=painter,
                badge_rect=geom.team_rect,
                text=geom.team_text,
                base_color=geom.team_color,
                is_dark=is_dark,
                font=team_font,
                alignment=Qt.AlignmentFlag.AlignCenter,
                marker_shape=marker_shape,
            )

        descriptors = index.data(MARKER_DESCRIPTORS_ROLE) or []
        states = index.data(MARKER_STATES_ROLE) or {}
        for desc in descriptors:
            if desc.lane_index in geom.lane_rects:
                lane_r = geom.lane_rects[desc.lane_index]
                st = states.get(desc.translation_key)
                is_checked = st.checked if st else True
                is_cached = st.cached if st else False
                color = QColor(desc.color_key)
                draw_shape(
                    painter,
                    shape=desc.shape,
                    target_rect=lane_r,
                    color=color,
                    is_filled=is_checked,
                    is_muted=False,
                    stroke_width=1.3,
                )
                if is_cached:
                    draw_cache_badge(painter, lane_r)

        if geom.overflow_rect and geom.hidden_count > 0:
            f = painter.font()
            f.setBold(True)
            painter.setFont(f)
            overflow_color = options.palette.color(QPalette.ColorRole.Highlight)
            try:
                overflow_color = QColor(get_current_tokens().accent)
            except Exception:
                pass
            painter.setPen(overflow_color)
            painter.drawText(
                geom.overflow_rect, Qt.AlignmentFlag.AlignCenter, f"+{geom.hidden_count}"
            )

    elif geom.is_child_leaf:
        color_hex = index.data(TEAM_COLOR_ROLE) or delegate.team_colors.get(
            options.text, "#e0e0e0"
        )
        color = QColor(color_hex)
        is_dark = True
        try:
            is_dark = get_current_tokens().is_dark
        except Exception:
            pass

        marker_shape = None
        if not delegate.branch_checkboxes_visible:
            marker_shape = index.data(BRANCH_SHAPE_ROLE)

        shape_prefix = float(BADGE_SHAPE_PREFIX) if marker_shape else 0.0

        team_font, fm_team = delegate._get_cached_team_font_and_metrics(painter.font())
        badge_pad_total = 2.0 * BADGE_PAD_H
        avail_w = max(0.0, geom.text_rect.width())
        inner_w = max(0.0, avail_w - badge_pad_total - BADGE_SLACK - shape_prefix)
        elided = fm_team.elidedText(options.text, elide_mode, max(0, int(inner_w)))
        badge_w = min(
            avail_w, fm_team.horizontalAdvance(elided) + badge_pad_total + BADGE_SLACK + shape_prefix
        )

        badge_rect = QRectF(
            geom.text_rect.left(),
            geom.text_rect.top(),
            badge_w,
            geom.text_rect.height(),
        )
        draw_team_badge(
            painter=painter,
            badge_rect=badge_rect,
            text=elided,
            base_color=color,
            is_dark=is_dark,
            font=team_font,
            alignment=Qt.AlignmentFlag.AlignCenter,
            marker_shape=marker_shape,
        )

    painter.restore()
