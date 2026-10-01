"""
Всплывающая боковая панель с информацией о новелле.
"""

import base64
import logging
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QEvent, QEasingCurve, QPoint, QRect, QSignalBlocker, QSize, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QMouseEvent, QPaintEvent, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..novel_service import count_unique_chapters, extract_summary_html, get_novel_title_parts
from .resources import SVG_URL_CANCEL, get_svg_icon
from .utils import repolish

logger = logging.getLogger(__name__)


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


class NovelInfoDrawer(QWidget):
    """Всплывающая поверх окна панель с левой стороны с затемнением фона (Drawer Overlay)."""

    def __init__(self, parent: QWidget, parser: Optional[Any] = None) -> None:
        super().__init__(parent)
        self.parser = parser
        self.setObjectName("novelInfoDrawerOverlay")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._is_open: bool = False
        self._anim_progress: float = 0.0
        self._previous_focused_widget: Optional[QWidget] = None
        self._filter_installed: bool = False

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim_step)
        self._anim.finished.connect(self._on_anim_finished)

        self._cached_thumb_b64: Optional[str] = None
        self._cached_dpr: float = 1.0
        self._cached_pixmap: Optional[QPixmap] = None

        self._setup_ui()
        self.hide()

    @property
    def is_open(self) -> bool:
        """Флаг открытого состояния панели."""
        return self._is_open

    def _calc_drawer_width(self) -> int:
        """Вычисляет адаптивную ширину боковой панели относительно ширины окна."""
        parent_w = self.parentWidget().width() if self.parentWidget() else self.width()
        return min(440, max(320, int(parent_w * 0.42)))

    def _create_meta_item(self, key_text: str, object_name_val: str) -> Tuple[QWidget, QLabel, QLabel]:
        """Создает вертикальный блок метаданных (первая строка - ключ, вторая строка - значение)."""
        item_widget = QWidget()
        layout = QVBoxLayout(item_widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        key_label = QLabel(key_text)
        key_label.setProperty("class", "drawerMetaItemKey")
        key_label.setTextFormat(Qt.TextFormat.PlainText)

        val_label = QLabel()
        val_label.setObjectName(object_name_val)
        val_label.setProperty("class", "drawerMetaItemValue")
        val_label.setTextFormat(Qt.TextFormat.PlainText)
        val_label.setWordWrap(True)

        layout.addWidget(key_label)
        layout.addWidget(val_label)
        return item_widget, key_label, val_label

    @staticmethod
    def _clear_chips(flow_layout: FlowLayout) -> None:
        """Удаляет все виджеты чипов из FlowLayout."""
        while flow_layout.count():
            item = flow_layout.takeAt(0)
            if item is not None:
                w = item.widget()
                if w is not None:
                    w.deleteLater()

    @property
    def age_chip(self) -> Optional[QLabel]:
        """Возвращает чип возрастного ограничения, если он присутствует."""
        if hasattr(self, "genres_flow") and self.genres_flow.count() > 0:
            item = self.genres_flow.itemAt(0)
            if item and isinstance(item.widget(), QLabel):
                w = item.widget()
                if w.property("class") == "drawerChipAge":
                    return w
        return None

    @property
    def genre_chips(self) -> List[QLabel]:
        """Возвращает список виджетов-чипов жанров."""
        result: List[QLabel] = []
        if hasattr(self, "genres_flow"):
            for i in range(self.genres_flow.count()):
                item = self.genres_flow.itemAt(i)
                if item and isinstance(item.widget(), QLabel):
                    w = item.widget()
                    if w.property("class") != "drawerChipAge":
                        result.append(w)
        return result

    @property
    def tag_chips(self) -> List[QLabel]:
        """Возвращает список виджетов-чипов тегов."""
        result: List[QLabel] = []
        if hasattr(self, "tags_flow"):
            for i in range(self.tags_flow.count()):
                item = self.tags_flow.itemAt(i)
                if item and isinstance(item.widget(), QLabel):
                    result.append(item.widget())
        return result

    def _setup_ui(self) -> None:
        """Построение элементов интерфейса всплывающей панели."""
        self.drawer_panel = QFrame(self)
        self.drawer_panel.setObjectName("novelInfoDrawerPanel")

        panel_layout = QVBoxLayout(self.drawer_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)

        header_frame = QFrame()
        header_frame.setObjectName("novelInfoDrawerHeader")
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(14, 10, 10, 10)
        header_layout.setSpacing(8)

        header_title = QLabel("Информация о новелле")
        header_title.setObjectName("drawerTitleLabel")
        header_layout.addWidget(header_title)

        header_layout.addStretch(1)

        self.close_button = QPushButton()
        self.close_button.setObjectName("drawerCloseButton")
        self.close_button.setIcon(get_svg_icon(SVG_URL_CANCEL))
        self.close_button.setIconSize(QSize(16, 16))
        self.close_button.setFixedSize(28, 28)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.close_button.setToolTip("Закрыть (Esc)")
        self.close_button.setAccessibleName("Закрыть информацию о новелле")
        self.close_button.clicked.connect(lambda: self.close_drawer(animated=True))
        header_layout.addWidget(self.close_button)

        panel_layout.addWidget(header_frame)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("drawerScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        content_widget = QWidget()
        content_widget.setObjectName("drawerContentWidget")
        self.content_layout = QVBoxLayout(content_widget)
        self.content_layout.setContentsMargins(16, 14, 16, 16)
        self.content_layout.setSpacing(12)

        self.cover_label = QLabel()
        self.cover_label.setObjectName("drawerCoverLabel")
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setVisible(False)
        self.content_layout.addWidget(self.cover_label)

        self.titles_layout = QVBoxLayout()
        self.titles_layout.setContentsMargins(0, 0, 0, 0)
        self.titles_layout.setSpacing(2)

        self.title_label = QLabel("Название новеллы")
        self.title_label.setObjectName("drawerNovelTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setWordWrap(True)
        self.titles_layout.addWidget(self.title_label)

        self.subtitle_label = QLabel("")
        self.subtitle_label.setObjectName("drawerNovelSubtitle")
        self.subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setVisible(False)
        self.titles_layout.addWidget(self.subtitle_label)

        self.content_layout.addLayout(self.titles_layout)

        self.summary_group = QWidget()
        summary_layout = QVBoxLayout(self.summary_group)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setSpacing(0)
        self.summary_val = QLabel("")
        self.summary_val.setObjectName("drawerSummaryText")
        self.summary_val.setWordWrap(True)
        self.summary_val.setTextFormat(Qt.TextFormat.RichText)
        self.summary_val.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.summary_val.setOpenExternalLinks(True)
        self.summary_val.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        summary_layout.addWidget(self.summary_val)
        self.content_layout.addWidget(self.summary_group)

        self.genres_group = QWidget()
        self.genres_flow = FlowLayout(self.genres_group, margin=0, h_spacing=4, v_spacing=4)
        self.content_layout.addWidget(self.genres_group)

        self.tags_group = QWidget()
        self.tags_flow = FlowLayout(self.tags_group, margin=0, h_spacing=4, v_spacing=4)
        self.content_layout.addWidget(self.tags_group)

        self.meta_card = QFrame()
        self.meta_card.setObjectName("drawerMetaCard")
        meta_layout = QGridLayout(self.meta_card)
        meta_layout.setContentsMargins(0, 0, 0, 0)
        meta_layout.setHorizontalSpacing(16)
        meta_layout.setVerticalSpacing(10)
        meta_layout.setColumnStretch(0, 1)
        meta_layout.setColumnStretch(1, 1)

        self.type_item, _, self.type_val = self._create_meta_item("Тип", "drawerTypeVal")
        meta_layout.addWidget(self.type_item, 0, 0, Qt.AlignmentFlag.AlignTop)

        self.format_item, _, self.format_val = self._create_meta_item("Формат", "drawerFormatVal")
        meta_layout.addWidget(self.format_item, 0, 1, Qt.AlignmentFlag.AlignTop)

        self.release_item, _, self.release_val = self._create_meta_item("Выпуск", "drawerReleaseVal")
        meta_layout.addWidget(self.release_item, 1, 0, Qt.AlignmentFlag.AlignTop)

        self.chapters_item, _, self.chapters_val = self._create_meta_item("Глав", "drawerChaptersVal")
        meta_layout.addWidget(self.chapters_item, 1, 1, Qt.AlignmentFlag.AlignTop)

        self.status_item, _, self.status_val = self._create_meta_item("Статус", "drawerStatusVal")
        meta_layout.addWidget(self.status_item, 2, 0, Qt.AlignmentFlag.AlignTop)

        self.scanlate_item, _, self.scanlate_val = self._create_meta_item("Перевод", "drawerScanlateVal")
        meta_layout.addWidget(self.scanlate_item, 2, 1, Qt.AlignmentFlag.AlignTop)

        self.author_item, _, self.author_val = self._create_meta_item("Автор", "drawerAuthorVal")
        meta_layout.addWidget(self.author_item, 3, 0, Qt.AlignmentFlag.AlignTop)

        self.artist_item, _, self.artist_val = self._create_meta_item("Художник", "drawerArtistVal")
        meta_layout.addWidget(self.artist_item, 3, 1, Qt.AlignmentFlag.AlignTop)

        self.content_layout.addWidget(self.meta_card)

        self.content_layout.addStretch(1)

        self.scroll_area.setWidget(content_widget)
        panel_layout.addWidget(self.scroll_area)

    def set_novel_data(
        self,
        novel_info: Optional[Dict[str, Any]],
        chapters_data: Optional[List[Dict[str, Any]]] = None,
        thumb_b64: Optional[str] = None,
    ) -> None:
        """Заполняет карточку новеллы актуальными данными."""
        if hasattr(self, "scroll_area") and self.scroll_area.verticalScrollBar():
            self.scroll_area.verticalScrollBar().setValue(0)

        if not novel_info:
            self.title_label.setText("Новелла не выбрана")
            self.subtitle_label.setVisible(False)
            self.cover_label.setVisible(False)
            self.type_item.setVisible(False)
            self.format_item.setVisible(False)
            self.release_item.setVisible(False)
            self.chapters_item.setVisible(False)
            self.status_item.setVisible(False)
            self.scanlate_item.setVisible(False)
            self.author_item.setVisible(False)
            self.artist_item.setVisible(False)
            self._clear_chips(self.genres_flow)
            self._clear_chips(self.tags_flow)
            self.genres_group.setVisible(False)
            self.tags_group.setVisible(False)
            self.meta_card.setVisible(False)
            self.summary_val.setText("Информация отсутствует.")
            self.summary_group.setVisible(True)
            return

        main_title, sub_title = get_novel_title_parts(novel_info)
        self.title_label.setText(main_title)
        if sub_title:
            self.subtitle_label.setText(sub_title)
            self.subtitle_label.setVisible(True)
        else:
            self.subtitle_label.setText("")
            self.subtitle_label.setVisible(False)

        if thumb_b64:
            dpr = float(self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else self.devicePixelRatio())
            if (
                thumb_b64 == self._cached_thumb_b64
                and abs(dpr - self._cached_dpr) < 1e-4
                and self._cached_pixmap is not None
            ):
                self.cover_label.setPixmap(self._cached_pixmap)
                self.cover_label.setVisible(True)
            else:
                try:
                    raw_bytes = base64.b64decode(thumb_b64)
                    pm = QPixmap()
                    if pm.loadFromData(raw_bytes):
                        target_width = int(round(170 * dpr))
                        scaled = pm.scaledToWidth(target_width, Qt.TransformationMode.SmoothTransformation)
                        rounded = QPixmap(scaled.size())
                        rounded.fill(Qt.GlobalColor.transparent)
                        p = QPainter(rounded)
                        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                        path = QPainterPath()
                        path.addRoundedRect(0.0, 0.0, float(scaled.width()), float(scaled.height()), 8.0 * dpr, 8.0 * dpr)
                        p.setClipPath(path)
                        p.drawPixmap(0, 0, scaled)
                        p.end()
                        rounded.setDevicePixelRatio(dpr)
                        self._cached_thumb_b64 = thumb_b64
                        self._cached_dpr = dpr
                        self._cached_pixmap = rounded
                        self.cover_label.setPixmap(rounded)
                        self.cover_label.setVisible(True)
                    else:
                        self._cached_thumb_b64 = None
                        self._cached_pixmap = None
                        self.cover_label.setVisible(False)
                except Exception as e:
                    logger.debug("Ошибка декодирования обложки для drawer: %s", e)
                    self._cached_thumb_b64 = None
                    self._cached_pixmap = None
                    self.cover_label.setVisible(False)
        else:
            self._cached_thumb_b64 = None
            self._cached_pixmap = None
            self.cover_label.setVisible(False)

        type_obj = novel_info.get("type")
        type_str = ""
        if isinstance(type_obj, dict):
            type_str = str(type_obj.get("label") or "").strip()

        self.type_val.setText(type_str if type_str else "—")
        self.type_item.setVisible(True)

        format_list = novel_info.get("format")
        format_names = []
        if isinstance(format_list, list):
            for item in format_list:
                if isinstance(item, dict) and item.get("name"):
                    format_names.append(str(item["name"]).strip())

        format_str = "  ".join(format_names)
        self.format_val.setText(format_str if format_str else "—")
        self.format_item.setVisible(True)

        release_raw = novel_info.get("releaseDateString")
        release_str = str(release_raw).strip() if release_raw else ""
        self.release_val.setText(release_str if release_str else "—")
        self.release_item.setVisible(True)

        if chapters_data is not None:
            chapters_cnt = count_unique_chapters(chapters_data)
            self.chapters_val.setText(str(chapters_cnt))
        elif novel_info.get("chapters_count") is not None:
            self.chapters_val.setText(str(novel_info["chapters_count"]))
        else:
            self.chapters_val.setText("—")

        self.chapters_item.setVisible(True)

        status_obj = novel_info.get("status")
        status_str = ""
        if isinstance(status_obj, dict):
            status_str = str(status_obj.get("label") or "").strip()

        self.status_val.setText(status_str if status_str else "—")
        self.status_item.setVisible(True)

        scanlate_obj = novel_info.get("scanlateStatus")
        scanlate_str = ""
        if isinstance(scanlate_obj, dict):
            scanlate_str = str(scanlate_obj.get("label") or "").strip()

        self.scanlate_val.setText(scanlate_str if scanlate_str else "—")
        self.scanlate_item.setVisible(True)

        authors = novel_info.get("authors") or []
        author_names = []
        if isinstance(authors, list):
            for a in authors:
                if isinstance(a, dict) and a.get("name"):
                    author_names.append(str(a["name"]).strip())

        author_str = ", ".join(author_names)
        self.author_val.setText(author_str if author_str else "—")
        self.author_item.setVisible(True)

        artists = novel_info.get("artists") or []
        artist_names = []
        if isinstance(artists, list):
            for a in artists:
                if isinstance(a, dict) and a.get("name"):
                    artist_names.append(str(a["name"]).strip())

        artist_str = ", ".join(artist_names)
        if artist_str:
            self.artist_val.setText(artist_str)
            self.artist_item.setVisible(True)
        else:
            self.artist_item.setVisible(False)

        has_any_meta = any(
            not item.isHidden()
            for item in (
                self.type_item,
                self.format_item,
                self.release_item,
                self.chapters_item,
                self.status_item,
                self.scanlate_item,
                self.author_item,
                self.artist_item,
            )
        )
        self.meta_card.setVisible(has_any_meta)

        self._clear_chips(self.genres_flow)

        age_obj = novel_info.get("ageRestriction")
        age_label = ""
        if isinstance(age_obj, dict):
            age_label = str(age_obj.get("label") or "").strip()

        has_age = bool(age_label)
        if has_age:
            age_chip = QLabel(age_label)
            age_chip.setProperty("class", "drawerChipAge")
            age_chip.setTextFormat(Qt.TextFormat.PlainText)
            self.genres_flow.addWidget(age_chip)

        genres = novel_info.get("genres") or []
        genre_names = sorted([str(g.get("name", "")).strip() for g in genres if isinstance(g, dict) and g.get("name")])
        for name in genre_names:
            chip = QLabel(name)
            chip.setProperty("class", "drawerChip")
            chip.setTextFormat(Qt.TextFormat.PlainText)
            self.genres_flow.addWidget(chip)

        self.genres_group.setVisible(has_age or bool(genre_names))

        self._clear_chips(self.tags_flow)
        tags = novel_info.get("tags") or []
        tag_names = sorted([str(t.get("name", "")).strip() for t in tags if isinstance(t, dict) and t.get("name")])
        if tag_names:
            for name in tag_names:
                cleaned = name.lstrip("#").strip()
                chip = QLabel(f"# {cleaned}")
                chip.setProperty("class", "drawerChip")
                chip.setTextFormat(Qt.TextFormat.PlainText)
                self.tags_flow.addWidget(chip)
            self.tags_group.setVisible(True)
        else:
            self.tags_group.setVisible(False)

        summary_html = extract_summary_html(
            novel_info,
            parser=self.parser,
            default_text="",
        )
        if summary_html.strip():
            summary_clean = summary_html.replace("\n", "<br>")
            summary_clean = summary_clean.replace("<p>", '<p style="margin-top: 0px; margin-bottom: 8px;">')
            self.summary_val.setText(summary_clean)
            self.summary_group.setVisible(True)
        else:
            self.summary_val.setText("")
            self.summary_group.setVisible(False)

    def _get_focusable_widgets(self) -> List[QWidget]:
        """Возвращает упорядоченный список доступных для клавиатурного фокуса виджетов внутри панели."""
        candidates = [
            getattr(self, "close_button", None),
            getattr(self, "scroll_area", None),
        ]
        return [
            w for w in candidates
            if w is not None
            and w.isVisible()
            and w.isEnabled()
            and w.focusPolicy() != Qt.FocusPolicy.NoFocus
        ]

    def focusNextPrevChild(self, forward: bool) -> bool:
        """Ограничивает циклический обход фокуса (Tab/Shift+Tab) содержимым панели."""
        focusable = self._get_focusable_widgets()
        if not focusable:
            return False

        curr = QApplication.focusWidget()
        if curr not in focusable:
            target = focusable[0] if forward else focusable[-1]
            target.setFocus()
            return True

        idx = focusable.index(curr)
        next_idx = (idx + 1) % len(focusable) if forward else (idx - 1) % len(focusable)
        focusable[next_idx].setFocus()
        return True

    def ensure_active(self) -> None:
        """Синхронизирует геометрию, порядок наложения и активность фильтра клавиатуры."""
        self.sync_geometry()
        self.raise_()
        if self._is_open:
            self._install_event_filter()

    def deactivate_filter(self) -> None:
        """Явное снятие глобального фильтра событий клавиатуры."""
        self._uninstall_event_filter()

    def eventFilter(self, watched: Any, event: Any) -> bool:
        """Перехват Escape и удержание клавиатурного фокуса внутри оверлея."""
        if not self._is_open or not self.isVisible():
            return False

        if event.type() == QEvent.Type.KeyPress:
            if QApplication.activePopupWidget() is not None:
                return False

            active_modal = QApplication.activeModalWidget()
            if active_modal is not None and active_modal is not self.window():
                return False

            try:
                if isinstance(watched, QWidget) and watched.window() is not self.window():
                    return False
            except RuntimeError:
                return False

            if event.key() == Qt.Key.Key_Escape:
                self.close_drawer(animated=True)
                return True

            if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                is_backtab = event.key() == Qt.Key.Key_Backtab or bool(
                    event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                )
                return self.focusNextPrevChild(forward=not is_backtab)

        return False

    def showEvent(self, event: Any) -> None:
        """Восстановление фильтра событий при отображении открытого оверлея."""
        super().showEvent(event)
        if self._is_open:
            self._install_event_filter()

    def hideEvent(self, event: Any) -> None:
        """Снятие глобального фильтра событий при скрытии оверлея."""
        super().hideEvent(event)
        self._uninstall_event_filter()

    def _install_event_filter(self) -> None:
        """Установка фильтра клавиатурных событий приложения."""
        app = QApplication.instance()
        if app and not self._filter_installed:
            app.installEventFilter(self)
            self._filter_installed = True

    def _uninstall_event_filter(self) -> None:
        """Снятие фильтра клавиатурных событий приложения."""
        app = QApplication.instance()
        if app and self._filter_installed:
            app.removeEventFilter(self)
            self._filter_installed = False

    def _restore_previous_focus(self) -> None:
        """Восстанавливает фокус на элементе, вызвавшем открытие панели."""
        prev = self._previous_focused_widget
        self._previous_focused_widget = None
        if prev is not None:
            try:
                if not prev.isHidden() and prev.isEnabled():
                    prev.setFocus()
            except Exception:
                pass

    def sync_geometry(self) -> None:
        """Синхронизирует геометрию оверлея и панели с родительским виджетом."""
        if not self.parentWidget():
            return
        self.setGeometry(0, 0, self.parentWidget().width(), self.parentWidget().height())
        panel_w = self._calc_drawer_width()
        is_animating = self._anim.state() == QVariantAnimation.State.Running
        if not is_animating:
            if self._is_open:
                self.drawer_panel.setGeometry(0, 0, panel_w, self.height())
            else:
                self.drawer_panel.setGeometry(-panel_w, 0, panel_w, self.height())

    def open_drawer(self, animated: bool = True) -> None:
        """Открывает боковую панель с затемнением фона и захватом фокуса."""
        prev_focus = QApplication.focusWidget()
        if prev_focus and not self.isAncestorOf(prev_focus) and prev_focus is not self:
            self._previous_focused_widget = prev_focus

        self.sync_geometry()
        self.show()
        self.raise_()
        self._is_open = True
        self._install_event_filter()

        if hasattr(self, "scroll_area") and self.scroll_area.verticalScrollBar():
            self.scroll_area.verticalScrollBar().setValue(0)

        panel_w = self._calc_drawer_width()

        if not animated:
            with QSignalBlocker(self._anim):
                if self._anim.state() == QVariantAnimation.State.Running:
                    self._anim.stop()
            self._anim_progress = 1.0
            self.drawer_panel.setGeometry(0, 0, panel_w, self.height())
            self.update()
            self.close_button.setFocus()
            return

        start_progress = float(self._anim_progress)
        with QSignalBlocker(self._anim):
            if self._anim.state() == QVariantAnimation.State.Running:
                self._anim.stop()
            self._anim.setDuration(100)
            self._anim.setEasingCurve(QEasingCurve.Type.Linear)
            self._anim.setStartValue(start_progress)
            self._anim.setEndValue(1.0)
        self._anim.start()
        self.close_button.setFocus()

    def close_drawer(self, animated: bool = True) -> None:
        """Закрывает боковую панель и освобождает фокус."""
        if not self._is_open and self.isHidden():
            return

        self._is_open = False
        self._uninstall_event_filter()
        self._restore_previous_focus()
        panel_w = self._calc_drawer_width()

        if not animated:
            with QSignalBlocker(self._anim):
                if self._anim.state() == QVariantAnimation.State.Running:
                    self._anim.stop()
            self._anim_progress = 0.0
            self.drawer_panel.setGeometry(-panel_w, 0, panel_w, self.height())
            self.hide()
            return

        start_progress = float(self._anim_progress)
        with QSignalBlocker(self._anim):
            if self._anim.state() == QVariantAnimation.State.Running:
                self._anim.stop()
            self._anim.setDuration(100)
            self._anim.setEasingCurve(QEasingCurve.Type.Linear)
            self._anim.setStartValue(start_progress)
            self._anim.setEndValue(0.0)
        self._anim.start()

    def _on_anim_step(self, val: Any) -> None:
        """Шаг анимации выдвижения панели и изменения прозрачности затемнения."""
        self._anim_progress = float(val)
        panel_w = self._calc_drawer_width()
        x = int(-panel_w * (1.0 - self._anim_progress))
        self.drawer_panel.setGeometry(x, 0, panel_w, self.height())
        self.update()

    def _on_anim_finished(self) -> None:
        """Завершение анимации скрытия панели."""
        if not self._is_open:
            self.hide()

    def update_theme(self) -> None:
        """Обновление ресурсов и иконок при смене темы оформления."""
        self.close_button.setIcon(get_svg_icon(SVG_URL_CANCEL))
        repolish(self.drawer_panel)
        repolish(self)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Отрисовка полупрозрачного слоя затемнения фона остальной части программы."""
        super().paintEvent(event)
        if self._anim_progress > 0:
            painter = QPainter(self)
            dim_alpha = int(140 * min(1.0, max(0.0, self._anim_progress)))
            painter.fillRect(self.rect(), QColor(0, 0, 0, dim_alpha))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Закрытие панели при клике по затемненной области вне самой панели."""
        if event.button() == Qt.MouseButton.LeftButton:
            if not self.drawer_panel.geometry().contains(event.pos()):
                self.close_drawer(animated=True)
                event.accept()
                return
        super().mousePressEvent(event)
