"""
Делегат для отрисовки элементов глав с цветным и курсивным текстом
"""

import re
from typing import Dict, Tuple

from PyQt6.QtCore import QEvent, QRect, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
)

SINGLE_LINE_ITEM_ROLE = Qt.ItemDataRole.UserRole + 1
TEAM_NAME_ROLE = Qt.ItemDataRole.UserRole + 2

MIN_CHAPTER_TITLE_RATIO = 0.6
MIN_TEAM_SUFFIX_WIDTH = 50
SINGLE_LINE_RE = re.compile(r"(.*) (\[.*\])")


def split_and_elide_single_line(
    text: str,
    total_w: int,
    fm: QFontMetrics,
    fm_italic: QFontMetrics,
    elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
) -> Tuple[str, str, int]:
    """Разделяет строку 'Название главы [Команда]' и элидирует обе части с приоритетом названию главы."""
    match = SINGLE_LINE_RE.match(text) if text else None
    if not match:
        elided = fm.elidedText(text or "", elide_mode, max(0, total_w))
        return elided, "", fm.horizontalAdvance(elided)

    part1, part2 = match.groups()
    team_str = "    " + part2
    part1_w = fm.horizontalAdvance(part1)
    team_w = fm_italic.horizontalAdvance(team_str)

    if part1_w + team_w <= total_w:
        return part1, team_str, part1_w

    min_chapter_w = int(total_w * MIN_CHAPTER_TITLE_RATIO)
    max_team_space = max(0, total_w - min_chapter_w)
    available_team_space = max(total_w - part1_w, max_team_space)

    if available_team_space >= MIN_TEAM_SUFFIX_WIDTH:
        team_elided = fm_italic.elidedText(team_str, elide_mode, available_team_space)
        actual_team_w = fm_italic.horizontalAdvance(team_elided)
        part1_space = max(0, total_w - actual_team_w)
        part1_elided = fm.elidedText(part1, elide_mode, part1_space)
        return part1_elided, team_elided, fm.horizontalAdvance(part1_elided)

    part1_elided = fm.elidedText(part1, elide_mode, max(0, total_w))
    return part1_elided, "", fm.horizontalAdvance(part1_elided)


def _get_elide_mode(options: QStyleOptionViewItem) -> Qt.TextElideMode:
    """Возвращает режим сокращения текста с подстановкой ElideRight вместо ElideNone."""
    return (
        options.textElideMode
        if options.textElideMode != Qt.TextElideMode.ElideNone
        else Qt.TextElideMode.ElideRight
    )


class ChapterItemDelegate(QStyledItemDelegate):
    """Делегат для отрисовки элементов глав с цветным и курсивным текстом."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.team_colors = {}

    def set_team_colors(self, colors: Dict[str, str]):
        """Установка словаря цветов для команд."""
        self.team_colors = colors

    def helpEvent(self, event, view, option, index) -> bool:
        """Показ всплывающей подсказки: полное название главы и/или статус кэша при сокращении."""
        if not event or not view or not index.isValid():
            return False

        if event.type() == QEvent.Type.ToolTip:
            options = QStyleOptionViewItem(option)
            self.initStyleOption(options, index)

            style = options.widget.style() if options.widget else QApplication.style()
            text_rect = (
                style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, options, options.widget)
                if style
                else options.rect
            )
            available_w = text_rect.width()

            text = options.text
            cache_status = index.data(Qt.ItemDataRole.ToolTipRole) or ""

            is_single_line = index.data(SINGLE_LINE_ITEM_ROLE)
            team_name = index.data(TEAM_NAME_ROLE)
            is_elided = False

            if available_w > 0 and text:
                if is_single_line:
                    font = QFont(options.font)
                    font.setItalic(False)
                    fm = QFontMetrics(font, view)

                    font_italic = QFont(options.font)
                    font_italic.setItalic(True)
                    fm_italic = QFontMetrics(font_italic, view)

                    elide_mode = _get_elide_mode(options)
                    part1_e, team_e, _ = split_and_elide_single_line(
                        text, available_w, fm, fm_italic, elide_mode
                    )
                    m = SINGLE_LINE_RE.match(text)
                    expected = (m.group(1), "    " + m.group(2)) if m else (text, "")
                    is_elided = (part1_e, team_e) != expected
                else:
                    font = QFont(options.font)
                    if team_name:
                        font.setItalic(True)
                    fm = QFontMetrics(font, view)
                    is_elided = fm.horizontalAdvance(text) > available_w

            tooltip_parts = []
            if is_elided and text:
                tooltip_parts.append(text)
            if cache_status:
                tooltip_parts.append(cache_status)

            if tooltip_parts:
                full_tooltip = "\n".join(tooltip_parts)
                cell_rect = view.visualRect(index) if hasattr(view, "visualRect") else options.rect
                QToolTip.showText(event.globalPos(), full_tooltip, view, cell_rect)
                return True

            QToolTip.hideText()
            event.ignore()
            return False

        return super().helpEvent(event, view, option, index)

    def paint(self, painter, option, index):
        is_single_line = index.data(SINGLE_LINE_ITEM_ROLE)
        team_name = index.data(TEAM_NAME_ROLE)

        if not is_single_line and not team_name:
            super().paint(painter, option, index)
            return

        options = QStyleOptionViewItem(option)
        self.initStyleOption(options, index)

        if options.state & QStyle.StateFlag.State_Selected:
            options.palette.setColor(QPalette.ColorRole.Highlight, QColor("#314d68"))

        style = options.widget.style() if options.widget else QApplication.style()
        
        text_rect = (
            style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, options, options.widget)
            if style
            else options.rect
        )
        
        text = options.text
        options.text = ""
        
        if style:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, options, painter)

        default_color = options.palette.color(QPalette.ColorRole.Text)
        team_color_hex = self.team_colors.get(team_name)
        team_qcolor = QColor(team_color_hex) if team_color_hex else default_color

        if painter:
            painter.save()
            original_font = options.font
            total_w = text_rect.width()
            if total_w <= 0:
                painter.restore()
                return

            elide_mode = _get_elide_mode(options)
            draw_alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

            if is_single_line:
                font = QFont(original_font)
                font.setItalic(False)
                painter.setFont(font)
                fm = painter.fontMetrics()

                font_italic = QFont(original_font)
                font_italic.setItalic(True)
                fm_italic = QFontMetrics(font_italic, painter.device())

                part1_elided, team_elided, part1_w = split_and_elide_single_line(
                    text, total_w, fm, fm_italic, elide_mode
                )

                painter.setPen(default_color)
                painter.drawText(text_rect, draw_alignment, part1_elided)

                if team_elided:
                    team_rect = QRect(text_rect)
                    team_rect.setLeft(team_rect.left() + part1_w)
                    painter.setFont(font_italic)
                    painter.setPen(team_qcolor)
                    painter.drawText(team_rect, draw_alignment, team_elided)

            elif team_name:
                font = QFont(original_font)
                font.setItalic(True)
                painter.setFont(font)
                painter.setPen(team_qcolor)
                elided_text = painter.fontMetrics().elidedText(
                    text, elide_mode, total_w
                )
                painter.drawText(text_rect, options.displayAlignment, elided_text)

            painter.restore() 