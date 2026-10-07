"""
Виджет дерева глав для отображения и выбора глав новеллы
"""

from collections import defaultdict
import logging
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from PyQt6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QSignalBlocker,
    QThread,
    QTimer,
    QUrl,
    Qt,
    QVariant,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QCursor,
    QDesktopServices,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QResizeEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QMenu,
    QStyle,
    QStyleOptionViewItem,
    QTreeWidgetItem,
    QTreeWidget,
)

from ..api import RanobeLibAPI
from ..branches import (
    DEFAULT_TEAM_NAME,
    extract_branch_id,
    get_default_branch_chapters,
    parse_volume_number,
)
from ..cache import ChapterCache
from ..creators import CREATORS
from ..download_service import DownloadService
from ..img import ImageHandler
from ..parser import RanobeLibParser
from ..settings import DownloadOptions, settings
from .branch_visual import (
    BranchVisualSpec,
    MarkerDescriptor,
    MarkerState,
    LANE_WIDTH,
    OVERFLOW_WIDTH,
    get_team_group_color,
)
from .chapter_delegate import (
    CHAPTER_KEY_ROLE,
    TRANSLATION_KEY_ROLE,
    MARKER_DESCRIPTORS_ROLE,
    MARKER_STATES_ROLE,
    BRANCH_ID_ROLE,
    BRANCH_SHAPE_ROLE,
    TEAM_COLOR_ROLE,
    TEAM_NAME_ROLE,
    ChapterItemDelegate,
)
from .preview_dialog import PreviewDialog
from .resources import SVG_CACHE_SAVED, get_svg_icon
from .utils import ask_confirmation

logger = logging.getLogger(__name__)


def _pluralize_chapters_deletion(count: int) -> str:
    """Возвращает строку с числом и склонением слова 'глава' в винительном падеже (например, '2 главы', '5 глав')."""
    c = abs(count) % 100
    rem = c % 10
    if 11 <= c <= 19:
        return f"{count} глав"
    if rem == 1:
        return f"{count} главу"
    if 2 <= rem <= 4:
        return f"{count} главы"
    return f"{count} глав"


class _DownloadDialogStub:
    """Маркер обратной совместимости для тестов, мокающих DownloadDialog."""
    pass


DownloadDialog: Any = _DownloadDialogStub


class CacheSaveWorker(QThread):
    """Фоновый рабочий поток для сохранения глав в кэш без модального UI."""

    progress = pyqtSignal(int, int)    # current, total
    result_ready = pyqtSignal(object)  # DownloadResult
    error = pyqtSignal(str)

    def __init__(
        self,
        service: DownloadService,
        novel_info: Mapping[str, Any],
        chapters_payload: Sequence[Mapping[str, Any]],
        options: DownloadOptions,
        save_dir: str,
        all_chapters: Optional[Sequence[Mapping[str, Any]]] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.novel_info = novel_info
        self.chapters_payload = chapters_payload
        self.options = options
        self.save_dir = save_dir
        self.all_chapters = all_chapters

    def cancel(self) -> None:
        """Отмена фоновой операции."""
        if hasattr(self.service, "api") and self.service.api is not None:
            self.service.api.cancel_pending_requests()

    def run(self) -> None:
        try:
            def _on_chapter_progress(current: int, total: int, *args: Any) -> None:
                self.progress.emit(current, total)

            result = self.service.execute_cache_only(
                novel_info=self.novel_info,
                chapters=self.chapters_payload,
                options=self.options,
                save_dir=self.save_dir,
                all_chapters=self.all_chapters,
                on_chapter_progress=_on_chapter_progress,
            )
            self.result_ready.emit(result)
        except Exception as exc:
            logger.error("Ошибка сохранения глав в кэш: %s", exc, exc_info=True)
            self.error.emit(str(exc))


class ChapterTree(QTreeWidget):
    """Виджет дерева глав для отображения и выбора глав новеллы"""

    stats_changed = pyqtSignal(int, int, int)

    def __init__(self, cache: ChapterCache, parent=None):
        super().__init__(parent)
        self.cache = cache
        self.chapters_state: Dict[Tuple[str, str, str], Qt.CheckState] = {}
        self.chapters_data: Optional[List[Dict[str, Any]]] = None
        self._cached_chapters: Set[Tuple[str, str, str]] = set()
        self._cache_loaded: bool = False
        self._expanded_state: Dict[Tuple[str, ...], bool] = {}
        self._last_branch_priority_order: List[str] = []

        self._branch_specs: Dict[str, BranchVisualSpec] = {}
        self._ordered_branch_specs: List[BranchVisualSpec] = []
        self._branch_lane_indices: Dict[str, int] = {}
        self._visible_lane_count: int = -1

        self._leaf_by_translation_key: Dict[Tuple[str, str, str], QTreeWidgetItem] = {}
        self._compact_rows_by_translation_key: Dict[Tuple[str, str, str], List[QTreeWidgetItem]] = defaultdict(list)
        self._chapter_items_map: Dict[Tuple[str, str], QTreeWidgetItem] = {}
        self._hovered_indicator_index: Optional[QPersistentModelIndex] = None

        self._stats_update_timer = QTimer(self)
        self._stats_update_timer.setSingleShot(True)
        self._stats_update_timer.timeout.connect(self._update_stats)

        self.api: Optional[RanobeLibAPI] = None
        self.parser: Optional[RanobeLibParser] = None
        self.image_handler: Optional[ImageHandler] = None
        self.novel_info: Optional[Dict[str, Any]] = None
        self.settings_widget: Optional[Any] = None
        self._cache_save_workers: Set[CacheSaveWorker] = set()

        self._setup_ui()

    def set_chapters_data(self, chapters_data: Optional[List[Dict[str, Any]]]):
        """Сохраняет полный список данных о главах новеллы."""
        self.chapters_data = chapters_data
        self._hovered_indicator_index = None

    def clear_chapters_data(self):
        """Сбрасывает сохраненный список данных о главах, состояние чекбоксов и раскрытия."""
        self.clear()
        self.chapters_data = None
        self.chapters_state.clear()
        self._cached_chapters.clear()
        self._cache_loaded = False
        self._expanded_state.clear()
        self._last_branch_priority_order.clear()
        self._branch_specs.clear()
        self._ordered_branch_specs.clear()
        self._branch_lane_indices.clear()
        self._leaf_by_translation_key.clear()
        self._compact_rows_by_translation_key.clear()
        self._chapter_items_map.clear()
        self._hovered_indicator_index = None
        self.delegate.set_branch_specs([])
        self._recalculate_visible_lanes(force=True)
        self._update_stats()

    def cancel_cache_workers(self, timeout_ms: int = 2000) -> None:
        """Отменяет все активные фоновые операции кэширования и ожидает их завершения."""
        for worker in list(self._cache_save_workers):
            worker.cancel()
            worker.wait(timeout_ms)
        self._cache_save_workers.clear()

    def set_branch_priority_order(self, order: Sequence[str]) -> None:
        """Устанавливает актуальный порядок приоритета веток."""
        self._last_branch_priority_order = [str(bid) for bid in order]

    def set_branch_specs(self, specs: Sequence[BranchVisualSpec]):
        """Устанавливает визуальные спецификации веток в порядке колонок."""
        self._ordered_branch_specs = list(specs)
        self._branch_specs = {s.branch_id: s for s in specs}
        self._branch_lane_indices = {s.branch_id: i for i, s in enumerate(specs)}
        if not self._last_branch_priority_order:
            self._last_branch_priority_order = [s.branch_id for s in specs]
        self.delegate.set_branch_specs(self._ordered_branch_specs)
        self._recalculate_visible_lanes(force=True)

    def _capture_expanded_state(self) -> None:
        """Сохраняет состояние раскрытия томов и глав перед перестройкой."""
        state: Dict[Tuple[str, ...], bool] = {}
        for i in range(self.topLevelItemCount()):
            volume_item = self.topLevelItem(i)
            if volume_item is None:
                continue
            volume_key = ("volume", volume_item.text(0))
            state[volume_key] = volume_item.isExpanded()

            for j in range(volume_item.childCount()):
                chapter_item = volume_item.child(j)
                if chapter_item is None or chapter_item.childCount() == 0:
                    continue
                ch_key = chapter_item.data(0, CHAPTER_KEY_ROLE)
                if ch_key:
                    vol, num = ch_key
                    state[("chapter", str(vol), str(num))] = chapter_item.isExpanded()
                else:
                    ch_data = chapter_item.data(0, Qt.ItemDataRole.UserRole)
                    if ch_data:
                        state[("chapter", str(ch_data.get("volume", "0")), str(ch_data.get("number", "0")))] = chapter_item.isExpanded()
        self._expanded_state.update(state)

    def _setup_ui(self):
        """Настройка интерфейса виджета"""
        self.setObjectName("chapterTree")
        self.setHeaderHidden(True)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.setAllColumnsShowFocus(True)
        self.itemChanged.connect(self._on_item_changed)

        self.delegate = ChapterItemDelegate(self)
        self.setItemDelegate(self.delegate)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.cache_icon = get_svg_icon(SVG_CACHE_SAVED)

        if sb := self.verticalScrollBar():
            sb.rangeChanged.connect(self._on_scrollbar_changed)

        if vp := self.viewport():
            vp.setMouseTracking(True)

    def _on_scrollbar_changed(self, _min: int, _max: int) -> None:
        """Обработка изменения диапазона полосы прокрутки для пересчета колонок."""
        self._recalculate_visible_lanes()

    def resizeEvent(self, event: QResizeEvent):
        """Обработка изменения размера виджета с пересчетом видимых колонок маркеров."""
        super().resizeEvent(event)
        self._recalculate_visible_lanes()

    def _update_hovered_indicator(self, pos: Optional[QPoint]) -> None:
        """Обновляет состояние наведения курсора мыши непосредственно на индикатор чекбокса."""
        new_index: Optional[QPersistentModelIndex] = None
        if pos is not None:
            index = self.indexAt(pos)
            if index.isValid() and index.column() == 0:
                opt = QStyleOptionViewItem()
                delegate = self.itemDelegateForIndex(index) or self.itemDelegate()
                if delegate:
                    delegate.initStyleOption(opt, index)
                opt.rect = self.visualRect(index)
                style = self.style() or QApplication.style()
                check_rect = style.subElementRect(
                    QStyle.SubElement.SE_ItemViewItemCheckIndicator,
                    opt,
                    self,
                )
                if check_rect.contains(pos):
                    new_index = QPersistentModelIndex(index)

        old_index = self._hovered_indicator_index
        if old_index != new_index:
            self._hovered_indicator_index = new_index
            if old_index and old_index.isValid():
                self.update(QModelIndex(old_index))
            if new_index and new_index.isValid():
                self.update(QModelIndex(new_index))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Отслеживает перемещение мыши для точечного ховера чекбоксов."""
        super().mouseMoveEvent(event)
        self._update_hovered_indicator(event.pos())

    def viewportEvent(self, event: QEvent) -> bool:
        """Обработка событий viewport (включая уход курсора за пределы области прокрутки)."""
        if event.type() in (QEvent.Type.Leave, QEvent.Type.HoverLeave):
            self._update_hovered_indicator(None)
        return super().viewportEvent(event)

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        """Пересчитывает ховер индикатора при прокрутке содержимого дерева."""
        super().scrollContentsBy(dx, dy)
        vp = self.viewport()
        pos = vp.mapFromGlobal(QCursor.pos()) if vp and vp.underMouse() else None
        self._update_hovered_indicator(pos)

    def _recalculate_visible_lanes(self, force: bool = False) -> None:
        """Рассчитывает максимально возможное число видимых колонок маркеров."""
        viewport_width = self.viewport().width() if self.viewport() else self.width()
        max_lanes = len(self._ordered_branch_specs)
        if max_lanes == 0:
            lane_count = 0
        else:
            available_no_overflow = max(0, viewport_width - 40 - 30)
            if max_lanes * LANE_WIDTH <= available_no_overflow:
                lane_count = max_lanes
            else:
                available_with_overflow = max(0, viewport_width - 40 - 30 - OVERFLOW_WIDTH)
                lane_count = min(max_lanes, max(0, available_with_overflow // LANE_WIDTH))

        if force or lane_count != self._visible_lane_count or self.delegate.visible_lane_count != lane_count:
            self._visible_lane_count = lane_count
            self.delegate.set_visible_lane_count(lane_count)
            if viewport := self.viewport():
                viewport.update()

    def set_api_components(
        self,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        novel_info: Dict[str, Any],
    ):
        """Устанавливает компоненты API для работы с предпросмотром"""
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.novel_info = novel_info

    def set_settings_widget(self, settings_widget: Any) -> None:
        """Устанавливает ссылку на виджет настроек."""
        self.settings_widget = settings_widget

    def set_novel_info(self, novel_info: Optional[Dict[str, Any]]) -> None:
        """Устанавливает информацию о текущей новелле."""
        self.novel_info = novel_info

    def set_team_colors(self, colors: Dict[str, str]):
        """Установка словаря цветов для команд."""
        self.delegate.set_team_colors(colors)

    def set_cached_chapters(self, cached_chapters: Set[Tuple[str, str, str]]):
        """
        Устанавливает множество кэшированных глав и обновляет иконки/маркеры
        по симметрической разности без полного перебора дерева.
        """
        new_cached = set(cached_chapters)
        diff = self._cached_chapters ^ new_cached
        self._cached_chapters = new_cached
        self._cache_loaded = True

        empty_icon = QIcon()
        with QSignalBlocker(self):
            for key in diff:
                bid, vol, num = key
                trans_key = (str(vol), str(num), str(bid))
                leaf = self._leaf_by_translation_key.get(trans_key)
                if leaf is not None:
                    is_in_cache = key in self._cached_chapters
                    leaf.setIcon(0, self.cache_icon if is_in_cache else empty_icon)
                    leaf.setToolTip(0, "Сохранено в кэш" if is_in_cache else "")

                for row in self._compact_rows_by_translation_key.get(trans_key, ()):
                    self._sync_marker_states_for_row(row)

        if viewport := self.viewport():
            viewport.update()

    def refresh_cached_chapters(self):
        """Перечитывает кэшированные главы из базы и обновляет иконки в дереве."""
        if self.novel_info:
            novel_id = str(self.novel_info.get("id", ""))
            try:
                cached = self.cache.get_cached_chapters(novel_id) if novel_id else set()
            except Exception:
                cached = set()
            self.set_cached_chapters(cached)

    def _sync_marker_states_for_row(self, compact_item: QTreeWidgetItem) -> None:
        """Синхронизирует словарь состояний маркеров для компактной строки главы."""
        descriptors: Optional[List[MarkerDescriptor]] = compact_item.data(0, MARKER_DESCRIPTORS_ROLE)
        if not descriptors:
            return

        states: Dict[Tuple[str, str, str], MarkerState] = {}
        for desc in descriptors:
            t_key = desc.translation_key
            leaf = self._leaf_by_translation_key.get(t_key)
            if leaf is not None:
                is_checked = (leaf.checkState(0) == Qt.CheckState.Checked)
            else:
                is_checked = (self.chapters_state.get(t_key, Qt.CheckState.Checked) == Qt.CheckState.Checked)

            cache_key = (str(t_key[2]), str(t_key[0]), str(t_key[1]))
            is_cached = cache_key in self._cached_chapters
            states[t_key] = MarkerState(checked=is_checked, cached=is_cached)

        with QSignalBlocker(self):
            compact_item.setData(0, MARKER_STATES_ROLE, states)


    def update_chapters_tree(
        self,
        volumes_data: Dict[str, List[tuple]],
        chapters_state: Optional[Dict[tuple, Qt.CheckState]] = None,
        cached_chapters: Optional[Set[Tuple[str, str, str]]] = None,
    ):
        """Обновление дерева глав на основе данных о томах и главах."""
        self._capture_expanded_state()

        if chapters_state:
            self.chapters_state.update(chapters_state)

        if cached_chapters is not None:
            self._cached_chapters = set(cached_chapters)
            self._cache_loaded = True
        elif not self._cache_loaded and self.novel_info:
            try:
                novel_id = str(self.novel_info.get("id", ""))
                self._cached_chapters = self.cache.get_cached_chapters(novel_id) if novel_id else set()
            except Exception:
                self._cached_chapters = set()
            self._cache_loaded = True

        prev_updates = self.updatesEnabled()
        self.setUpdatesEnabled(False)
        try:
            with QSignalBlocker(self):
                self.clear()
                self._leaf_by_translation_key.clear()
                self._compact_rows_by_translation_key.clear()
                self._chapter_items_map.clear()
                top_level_items = []

                for vol_num in sorted(volumes_data.keys(), key=parse_volume_number):
                    vol_name = f"Том {vol_num}" if vol_num != "0" else "Том не указан"
                    vol_item = QTreeWidgetItem([vol_name])

                    font = vol_item.font(0)
                    font.setBold(True)
                    vol_item.setFont(0, font)

                    vol_item.setFlags(
                        vol_item.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable
                    )
                    vol_item.setCheckState(0, Qt.CheckState.Checked)

                    for chapter_info in volumes_data[vol_num]:
                        chapter, translations = chapter_info

                        vol = str(chapter.get("volume", "0"))
                        num = str(chapter.get("number", "0"))
                        ch_key = (vol, num)
                        ch_name = str(chapter.get("name", "") or "").strip()
                        chapter_title = f"Глава {num} - {ch_name}" if ch_name else f"Глава {num}"

                        seen_branch_ids: Set[str] = set()
                        unique_translations: List[Dict[str, Any]] = []
                        for t in translations:
                            bid = str(t.get("id", ""))
                            if bid not in seen_branch_ids:
                                seen_branch_ids.add(bid)
                                unique_translations.append(t)

                        unique_translations.sort(
                            key=lambda tr: self._branch_lane_indices.get(str(tr.get("id")), 9999)
                        )

                        descriptors: List[MarkerDescriptor] = []
                        for tr in unique_translations:
                            bid = str(tr.get("id", ""))
                            teams = tr.get("teams", [])
                            team_display = ", ".join(teams) if teams else DEFAULT_TEAM_NAME
                            primary_team = teams[0] if teams else team_display
                            spec = self._branch_specs.get(bid)
                            shape = spec.shape if spec else "circle"
                            branch_name = spec.branch_name if spec else (tr.get("branch_name") or f"Ветка {bid}")
                            lane_idx = self._branch_lane_indices.get(bid, 0)
                            color_hex = get_team_group_color(primary_team, self.delegate.team_colors)
                            t_key = (vol, num, bid)
                            descriptors.append(
                                MarkerDescriptor(
                                    branch_id=bid,
                                    lane_index=lane_idx,
                                    shape=shape,
                                    color_key=color_hex,
                                    team_display_name=team_display,
                                    branch_name=branch_name,
                                    translation_key=t_key,
                                    team_group=tuple(sorted(teams)),
                                )
                            )

                        if len(unique_translations) == 1:
                            tr = unique_translations[0]
                            bid = str(tr.get("id", ""))
                            teams = tr.get("teams", [])
                            team_display = ", ".join(teams) if teams else DEFAULT_TEAM_NAME
                            primary_team = teams[0] if teams else team_display
                            spec = self._branch_specs.get(bid)
                            shape = spec.shape if spec else "circle"
                            color_hex = get_team_group_color(primary_team, self.delegate.team_colors)
                            t_key = (vol, num, bid)

                            ch_item = QTreeWidgetItem([chapter_title])
                            ch_item.setFlags(ch_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                            ch_item.setData(0, CHAPTER_KEY_ROLE, ch_key)
                            ch_item.setData(0, TRANSLATION_KEY_ROLE, t_key)
                            ch_item.setData(0, BRANCH_ID_ROLE, bid)
                            ch_item.setData(0, BRANCH_SHAPE_ROLE, shape)
                            ch_item.setData(0, TEAM_COLOR_ROLE, color_hex)
                            ch_item.setData(0, TEAM_NAME_ROLE, primary_team)
                            ch_item.setData(0, Qt.ItemDataRole.UserRole, QVariant(chapter))
                            ch_item.setData(1, Qt.ItemDataRole.UserRole, QVariant(bid))
                            ch_item.setData(0, MARKER_DESCRIPTORS_ROLE, descriptors)

                            check_state = self.chapters_state.get(t_key, Qt.CheckState.Checked)
                            ch_item.setCheckState(0, check_state)
                            self.chapters_state[t_key] = check_state

                            cache_key = (bid, vol, num)
                            is_cached = cache_key in self._cached_chapters
                            if is_cached:
                                ch_item.setIcon(0, self.cache_icon)
                                ch_item.setToolTip(0, "Сохранено в кэш")
                            marker_states = {t_key: MarkerState(checked=(check_state == Qt.CheckState.Checked), cached=is_cached)}
                            ch_item.setData(0, MARKER_STATES_ROLE, marker_states)

                            self._leaf_by_translation_key[t_key] = ch_item
                            if ch_item not in self._compact_rows_by_translation_key[t_key]:
                                self._compact_rows_by_translation_key[t_key].append(ch_item)
                            self._chapter_items_map[ch_key] = ch_item
                            vol_item.addChild(ch_item)
                        else:
                            ch_item = QTreeWidgetItem([chapter_title])
                            ch_item.setFlags(
                                ch_item.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable
                            )
                            ch_item.setData(0, CHAPTER_KEY_ROLE, ch_key)
                            ch_item.setData(0, MARKER_DESCRIPTORS_ROLE, descriptors)
                            ch_item.setData(0, Qt.ItemDataRole.UserRole, QVariant(chapter))
                            self._chapter_items_map[ch_key] = ch_item

                            for tr in unique_translations:
                                bid = str(tr.get("id", ""))
                                teams = tr.get("teams", [])
                                team_display = ", ".join(teams) if teams else DEFAULT_TEAM_NAME
                                primary_team = teams[0] if teams else team_display
                                spec = self._branch_specs.get(bid)
                                shape = spec.shape if spec else "circle"
                                color_hex = get_team_group_color(primary_team, self.delegate.team_colors)
                                t_key = (vol, num, bid)

                                child_item = QTreeWidgetItem([team_display])
                                child_item.setFlags(child_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                                child_item.setData(0, TRANSLATION_KEY_ROLE, t_key)
                                child_item.setData(0, BRANCH_ID_ROLE, bid)
                                child_item.setData(0, BRANCH_SHAPE_ROLE, shape)
                                child_item.setData(0, TEAM_COLOR_ROLE, color_hex)
                                child_item.setData(0, TEAM_NAME_ROLE, primary_team)
                                child_item.setData(0, Qt.ItemDataRole.UserRole, QVariant(chapter))
                                child_item.setData(1, Qt.ItemDataRole.UserRole, QVariant(bid))

                                check_state = self.chapters_state.get(t_key, Qt.CheckState.Checked)
                                child_item.setCheckState(0, check_state)
                                self.chapters_state[t_key] = check_state

                                cache_key = (bid, vol, num)
                                if cache_key in self._cached_chapters:
                                    child_item.setIcon(0, self.cache_icon)
                                    child_item.setToolTip(0, "Сохранено в кэш")

                                self._leaf_by_translation_key[t_key] = child_item
                                if ch_item not in self._compact_rows_by_translation_key[t_key]:
                                    self._compact_rows_by_translation_key[t_key].append(ch_item)
                                ch_item.addChild(child_item)

                            self._sync_marker_states_for_row(ch_item)
                            vol_item.addChild(ch_item)

                    top_level_items.append(vol_item)

                self.addTopLevelItems(top_level_items)

                for vol_item in top_level_items:
                    volume_key = ("volume", vol_item.text(0))
                    vol_item.setExpanded(self._expanded_state.get(volume_key, True))

                    for i in range(vol_item.childCount()):
                        chapter_item = vol_item.child(i)
                        if chapter_item is None or chapter_item.childCount() == 0:
                            continue
                        ch_key = chapter_item.data(0, CHAPTER_KEY_ROLE)
                        chapter_expanded_key = ("chapter", str(ch_key[0]), str(ch_key[1])) if ch_key else None
                        chapter_item.setExpanded(
                            self._expanded_state.get(chapter_expanded_key, False) if chapter_expanded_key else False
                        )
        finally:
            self.setUpdatesEnabled(prev_updates)

        self._recalculate_visible_lanes()
        self._update_stats()

    def _sync_volume_check_state(self, vol_item: Optional[QTreeWidgetItem]) -> None:
        """Синхронизирует состояние чекбокса тома на основе состояний его глав."""
        if vol_item is None or vol_item.childCount() == 0:
            return
        ch_states = [vol_item.child(j).checkState(0) for j in range(vol_item.childCount()) if vol_item.child(j)]
        if not ch_states:
            return
        if all(s == Qt.CheckState.Checked for s in ch_states):
            vol_item.setCheckState(0, Qt.CheckState.Checked)
        elif all(s == Qt.CheckState.Unchecked for s in ch_states):
            vol_item.setCheckState(0, Qt.CheckState.Unchecked)
        else:
            vol_item.setCheckState(0, Qt.CheckState.PartiallyChecked)

    def cycle_volume_checkbox(self, vol_item: QTreeWidgetItem) -> bool:
        """
        Циклирует состояние чекбокса тома:
        Ничего -> Перевод по умолчанию в каждой главе -> Все переводы тома -> Ничего.
        """
        if vol_item is None or vol_item.childCount() == 0:
            return False

        current_state = vol_item.checkState(0)
        with QSignalBlocker(self):
            if current_state == Qt.CheckState.Unchecked:
                for j in range(vol_item.childCount()):
                    ch_item = vol_item.child(j)
                    if ch_item is None:
                        continue
                    if ch_item.childCount() == 0:
                        t_key = ch_item.data(0, TRANSLATION_KEY_ROLE)
                        ch_item.setCheckState(0, Qt.CheckState.Checked)
                        if t_key:
                            self.chapters_state[t_key] = Qt.CheckState.Checked
                    else:
                        canonical_key = self._get_canonical_translation_key_for_chapter(ch_item)
                        for k in range(ch_item.childCount()):
                            child = ch_item.child(k)
                            if child is None:
                                continue
                            t_key = child.data(0, TRANSLATION_KEY_ROLE)
                            st = Qt.CheckState.Checked if t_key == canonical_key else Qt.CheckState.Unchecked
                            child.setCheckState(0, st)
                            if t_key:
                                self.chapters_state[t_key] = st
                        ch_item.setCheckState(0, Qt.CheckState.PartiallyChecked)
                    self._sync_marker_states_for_row(ch_item)
            elif current_state == Qt.CheckState.PartiallyChecked:
                for j in range(vol_item.childCount()):
                    ch_item = vol_item.child(j)
                    if ch_item is None:
                        continue
                    if ch_item.childCount() == 0:
                        t_key = ch_item.data(0, TRANSLATION_KEY_ROLE)
                        ch_item.setCheckState(0, Qt.CheckState.Checked)
                        if t_key:
                            self.chapters_state[t_key] = Qt.CheckState.Checked
                    else:
                        for k in range(ch_item.childCount()):
                            child = ch_item.child(k)
                            if child is None:
                                continue
                            t_key = child.data(0, TRANSLATION_KEY_ROLE)
                            child.setCheckState(0, Qt.CheckState.Checked)
                            if t_key:
                                self.chapters_state[t_key] = Qt.CheckState.Checked
                        ch_item.setCheckState(0, Qt.CheckState.Checked)
                    self._sync_marker_states_for_row(ch_item)
            else:
                for j in range(vol_item.childCount()):
                    ch_item = vol_item.child(j)
                    if ch_item is None:
                        continue
                    if ch_item.childCount() == 0:
                        t_key = ch_item.data(0, TRANSLATION_KEY_ROLE)
                        ch_item.setCheckState(0, Qt.CheckState.Unchecked)
                        if t_key:
                            self.chapters_state[t_key] = Qt.CheckState.Unchecked
                    else:
                        for k in range(ch_item.childCount()):
                            child = ch_item.child(k)
                            if child is None:
                                continue
                            t_key = child.data(0, TRANSLATION_KEY_ROLE)
                            child.setCheckState(0, Qt.CheckState.Unchecked)
                            if t_key:
                                self.chapters_state[t_key] = Qt.CheckState.Unchecked
                        ch_item.setCheckState(0, Qt.CheckState.Unchecked)
                    self._sync_marker_states_for_row(ch_item)

            self._sync_volume_check_state(vol_item)

        self._stats_update_timer.start(75)
        if viewport := self.viewport():
            viewport.update()
        return True

    def cycle_chapter_checkbox(self, item: QTreeWidgetItem) -> bool:
        """Циклирует состояние чекбокса главы: Ничего -> Перевод по умолчанию -> Все -> Ничего."""
        if item is None or item.parent() is None:
            return False

        if item.childCount() == 0:
            t_key = item.data(0, TRANSLATION_KEY_ROLE)
            new_st = Qt.CheckState.Unchecked if item.checkState(0) == Qt.CheckState.Checked else Qt.CheckState.Checked
            with QSignalBlocker(self):
                item.setCheckState(0, new_st)
                if t_key:
                    self.chapters_state[t_key] = new_st
                self._sync_marker_states_for_row(item)
                if item.parent():
                    self._sync_volume_check_state(item.parent())
            self._stats_update_timer.start(75)
            if viewport := self.viewport():
                viewport.update()
            return True

        current_state = item.checkState(0)
        children = [item.child(i) for i in range(item.childCount()) if item.child(i) is not None]
        if not children:
            return False

        with QSignalBlocker(self):
            if current_state == Qt.CheckState.Unchecked:
                canonical_key = self._get_canonical_translation_key_for_chapter(item)
                for child in children:
                    t_key = child.data(0, TRANSLATION_KEY_ROLE)
                    state = Qt.CheckState.Checked if t_key == canonical_key else Qt.CheckState.Unchecked
                    child.setCheckState(0, state)
                    if t_key:
                        self.chapters_state[t_key] = state
                item.setCheckState(0, Qt.CheckState.PartiallyChecked)
            elif current_state == Qt.CheckState.PartiallyChecked:
                for child in children:
                    t_key = child.data(0, TRANSLATION_KEY_ROLE)
                    child.setCheckState(0, Qt.CheckState.Checked)
                    if t_key:
                        self.chapters_state[t_key] = Qt.CheckState.Checked
                item.setCheckState(0, Qt.CheckState.Checked)
            else:
                for child in children:
                    t_key = child.data(0, TRANSLATION_KEY_ROLE)
                    child.setCheckState(0, Qt.CheckState.Unchecked)
                    if t_key:
                        self.chapters_state[t_key] = Qt.CheckState.Unchecked
                item.setCheckState(0, Qt.CheckState.Unchecked)

            self._sync_marker_states_for_row(item)
            if item.parent():
                self._sync_volume_check_state(item.parent())

        self._stats_update_timer.start(75)
        if viewport := self.viewport():
            viewport.update()
        return True

    def _get_canonical_translation_key_for_chapter(
        self, item: QTreeWidgetItem
    ) -> Optional[Tuple[str, str, str]]:
        """Находит канонический ключ перевода для узла главы."""
        children = [item.child(i) for i in range(item.childCount()) if item.child(i) is not None]
        if not children:
            return None

        available_bids: Dict[str, Tuple[str, str, str]] = {}
        chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
        for child in children:
            bid = str(child.data(0, BRANCH_ID_ROLE) or child.data(1, Qt.ItemDataRole.UserRole) or "")
            t_key = child.data(0, TRANSLATION_KEY_ROLE)
            if bid and t_key:
                available_bids[bid] = t_key

        if not available_bids:
            return children[0].data(0, TRANSLATION_KEY_ROLE)

        priority_order = self._last_branch_priority_order or [s.branch_id for s in self._ordered_branch_specs]

        for p_bid in priority_order:
            p_str = str(p_bid)
            if p_str in available_bids:
                return available_bids[p_str]

        if chapter_data:
            vol = str(chapter_data.get("volume", "0"))
            num = str(chapter_data.get("number", "0"))
            ch_key = (vol, num)
            allowed = {ch_key: set(available_bids.keys())}
            defaults = get_default_branch_chapters(
                [chapter_data],
                allowed_branch_ids=allowed,
                branch_priority_order=priority_order,
            )
            if defaults and isinstance(defaults[0], dict) and "branch" in defaults[0]:
                target_bid = extract_branch_id(defaults[0]["branch"])
                if target_bid in available_bids:
                    return available_bids[target_bid]

        return children[0].data(0, TRANSLATION_KEY_ROLE)

    def toggle_translation(self, trans_key: Tuple[str, str, str]) -> None:
        """Точечно инвертирует выбор конкретного перевода по клику на маркер ветки."""
        leaf = self._leaf_by_translation_key.get(trans_key)
        if leaf is None:
            return

        old_state = leaf.checkState(0)
        new_state = Qt.CheckState.Unchecked if old_state == Qt.CheckState.Checked else Qt.CheckState.Checked

        with QSignalBlocker(self):
            leaf.setCheckState(0, new_state)
            self.chapters_state[trans_key] = new_state

            parent = leaf.parent()
            if parent is not None and parent.childCount() > 0:
                child_states = [parent.child(i).checkState(0) for i in range(parent.childCount()) if parent.child(i)]
                all_checked = all(s == Qt.CheckState.Checked for s in child_states)
                all_unchecked = all(s == Qt.CheckState.Unchecked for s in child_states)
                if all_checked:
                    parent.setCheckState(0, Qt.CheckState.Checked)
                elif all_unchecked:
                    parent.setCheckState(0, Qt.CheckState.Unchecked)
                else:
                    parent.setCheckState(0, Qt.CheckState.PartiallyChecked)
                if parent.parent():
                    self._sync_volume_check_state(parent.parent())
            elif parent is not None and parent.parent() is None:
                self._sync_volume_check_state(parent)

        for row in self._compact_rows_by_translation_key.get(trans_key, ()):
            self._sync_marker_states_for_row(row)

        self._stats_update_timer.start(75)
        if viewport := self.viewport():
            viewport.update()

    def keyPressEvent(self, event: QKeyEvent):
        """Перехват нажатия Space для циклирования чекбокса главы или тома."""
        if event.key() == Qt.Key.Key_Space:
            item = self.currentItem()
            if item is not None:
                if item.parent() is None:
                    if self.cycle_volume_checkbox(item):
                        event.accept()
                        return
                elif item.childCount() > 0 or item.parent() is not None:
                    if self.cycle_chapter_checkbox(item):
                        event.accept()
                        return
        super().keyPressEvent(event)

    def save_chapters_state(self) -> Dict[Tuple[str, str, str], Qt.CheckState]:
        """Возвращает текущее состояние (выбрано/не выбрано) всех глав-переводов из словаря."""
        return dict(self.chapters_state)

    def get_selected_chapters(self) -> List[Dict[str, Any]]:
        """Возвращает список выбранных для скачивания глав-переводов с сохранением порядка дерева."""
        selected_chapters = []

        for i in range(self.topLevelItemCount()):
            vol_item = self.topLevelItem(i)
            if vol_item is None:
                continue

            for j in range(vol_item.childCount()):
                ch_item = vol_item.child(j)
                if ch_item is None:
                    continue

                if ch_item.childCount() == 0:
                    if ch_item.checkState(0) == Qt.CheckState.Checked:
                        chapter_data = ch_item.data(0, Qt.ItemDataRole.UserRole)
                        branch_id = ch_item.data(1, Qt.ItemDataRole.UserRole)
                        if chapter_data and branch_id is not None:
                            selected_chapters.append(
                                {"chapter": chapter_data, "branch_ids": [branch_id]}
                            )
                else:
                    for k in range(ch_item.childCount()):
                        child = ch_item.child(k)
                        if child is None:
                            continue

                        if child.checkState(0) == Qt.CheckState.Checked:
                            chapter_data = child.data(0, Qt.ItemDataRole.UserRole)
                            branch_id = child.data(1, Qt.ItemDataRole.UserRole)
                            if chapter_data and branch_id is not None:
                                selected_chapters.append(
                                    {"chapter": chapter_data, "branch_ids": [branch_id]}
                                )

        return selected_chapters

    def set_check_state_for_all_items(self, state: Qt.CheckState):
        """Устанавливает состояние чекбокса для всех элементов в дереве"""
        with QSignalBlocker(self):
            for trans_key, leaf in self._leaf_by_translation_key.items():
                leaf.setCheckState(0, state)
                self.chapters_state[trans_key] = state

            for i in range(self.topLevelItemCount()):
                vol_item = self.topLevelItem(i)
                if vol_item:
                    vol_item.setCheckState(0, state)
                    for j in range(vol_item.childCount()):
                        ch_item = vol_item.child(j)
                        if ch_item:
                            ch_item.setCheckState(0, state)
                            self._sync_marker_states_for_row(ch_item)

        self._update_stats()

    def select_default_chapters(
        self, branch_priority_order: Optional[Sequence[str]] = None
    ):
        """Выбирает по одному переводу для каждой главы по умолчанию с учетом порядка приоритета веток."""
        if branch_priority_order is not None:
            self._last_branch_priority_order = list(branch_priority_order)
        else:
            branch_priority_order = self._last_branch_priority_order or [s.branch_id for s in self._ordered_branch_specs]

        allowed_branch_ids: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
        fallback_chapters_map: Dict[Tuple[str, str], Dict[str, Any]] = {}

        for (vol, num, bid), leaf in self._leaf_by_translation_key.items():
            ch_key = (vol, num)
            allowed_branch_ids[ch_key].add(bid)
            if ch_key not in fallback_chapters_map:
                ch_data = leaf.data(0, Qt.ItemDataRole.UserRole)
                if ch_data:
                    fallback_chapters_map[ch_key] = ch_data

        if not self._leaf_by_translation_key:
            self._update_stats()
            return

        source_chapters = (
            self.chapters_data
            if self.chapters_data is not None
            else list(fallback_chapters_map.values())
        )

        default_chapters = get_default_branch_chapters(
            source_chapters,
            allowed_branch_ids=allowed_branch_ids,
            branch_priority_order=branch_priority_order,
        )

        canonical_selected_keys = set()
        for item in default_chapters:
            if isinstance(item, dict) and "chapter" in item and "branch" in item:
                ch = item["chapter"]
                br = item["branch"]
                vol = str(ch.get("volume", "0"))
                num = str(ch.get("number", "0"))
                bid = extract_branch_id(br)
                canonical_selected_keys.add((vol, num, bid))

        with QSignalBlocker(self):
            for item_key, leaf in self._leaf_by_translation_key.items():
                state = (
                    Qt.CheckState.Checked
                    if item_key in canonical_selected_keys
                    else Qt.CheckState.Unchecked
                )
                leaf.setCheckState(0, state)
                self.chapters_state[item_key] = state

            for i in range(self.topLevelItemCount()):
                vol_item = self.topLevelItem(i)
                if vol_item:
                    for j in range(vol_item.childCount()):
                        ch_item = vol_item.child(j)
                        if ch_item:
                            if ch_item.childCount() > 0:
                                child_states = [ch_item.child(k).checkState(0) for k in range(ch_item.childCount()) if ch_item.child(k)]
                                all_checked = all(s == Qt.CheckState.Checked for s in child_states)
                                all_unchecked = all(s == Qt.CheckState.Unchecked for s in child_states)
                                if all_checked:
                                    ch_item.setCheckState(0, Qt.CheckState.Checked)
                                elif all_unchecked:
                                    ch_item.setCheckState(0, Qt.CheckState.Unchecked)
                                else:
                                    ch_item.setCheckState(0, Qt.CheckState.PartiallyChecked)
                            self._sync_marker_states_for_row(ch_item)

        self._update_stats()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int):
        """Обновляет состояние чекбокса в словаре и запускает таймер пересчета статистики"""
        if column == 0:
            trans_key = item.data(0, TRANSLATION_KEY_ROLE)
            if trans_key:
                self.chapters_state[trans_key] = item.checkState(0)
                for row in self._compact_rows_by_translation_key.get(trans_key, ()):
                    self._sync_marker_states_for_row(row)
            elif item.childCount() > 0 and item.parent() is not None:
                self._sync_marker_states_for_row(item)

            if item.parent() is not None:
                if item.parent().parent() is None:
                    self._sync_volume_check_state(item.parent())
                else:
                    self._sync_volume_check_state(item.parent().parent())

            self._stats_update_timer.start(75)

    def flush_stats_updates(self) -> None:
        """Принудительно завершает отложенное обновление статистики глав."""
        if self._stats_update_timer.isActive():
            self._update_stats()

    def _update_stats(self):
        """Обновляет статистику глав: (всего глав, всего переводов, отмечено переводов)."""
        self._stats_update_timer.stop()
        total_chapters = 0
        total_translations = 0
        selected_translations = 0

        for i in range(self.topLevelItemCount()):
            vol_item = self.topLevelItem(i)
            if vol_item is None:
                continue

            for j in range(vol_item.childCount()):
                ch_item = vol_item.child(j)
                if ch_item is None:
                    continue

                total_chapters += 1
                if ch_item.childCount() == 0:
                    if ch_item.data(0, TRANSLATION_KEY_ROLE) is not None:
                        total_translations += 1
                        if ch_item.checkState(0) == Qt.CheckState.Checked:
                            selected_translations += 1
                else:
                    for k in range(ch_item.childCount()):
                        child = ch_item.child(k)
                        if child is None:
                            continue

                        total_translations += 1
                        if child.checkState(0) == Qt.CheckState.Checked:
                            selected_translations += 1

        self.stats_changed.emit(total_chapters, total_translations, selected_translations)

        if viewport := self.viewport():
            viewport.update()

    def _on_item_double_clicked(self, item: QTreeWidgetItem, column: int):
        """Обработка двойного клика по элементу"""
        self._open_preview(item)

    def _get_leaf_items(self, items: Sequence[QTreeWidgetItem]) -> List[QTreeWidgetItem]:
        """Рекурсивно собирает уникальные листовые элементы (переводы) из переданных узлов."""
        leaves: List[QTreeWidgetItem] = []
        seen_keys: Set[Tuple[str, str, str]] = set()

        def collect(it: QTreeWidgetItem):
            if it.childCount() == 0:
                key = self._get_leaf_key(it)
                if key is not None and key not in seen_keys:
                    seen_keys.add(key)
                    leaves.append(it)
            else:
                for i in range(it.childCount()):
                    child = it.child(i)
                    if child is not None:
                        collect(child)

        for item in items:
            if item is not None:
                collect(item)
        return leaves

    def _get_leaf_key(self, leaf: QTreeWidgetItem) -> Optional[Tuple[str, str, str]]:
        """Возвращает ключ кэша (branch_id, volume, number) для листового элемента."""
        trans_key = leaf.data(0, TRANSLATION_KEY_ROLE)
        if trans_key:
            vol, num, bid = trans_key
            return (str(bid), str(vol), str(num))
        ch_data = leaf.data(0, Qt.ItemDataRole.UserRole)
        b_id = leaf.data(1, Qt.ItemDataRole.UserRole)
        if ch_data is None or b_id is None:
            return None
        return (
            str(b_id),
            str(ch_data.get("volume", "0")),
            str(ch_data.get("number", "0")),
        )

    def _get_chapter_title(self, chapter_data: Optional[Dict[str, Any]]) -> str:
        """Формирует название главы для отображения и буфера обмена."""
        if not chapter_data:
            return ""
        ch_name = str(chapter_data.get("name", "") or "").strip()
        ch_number = str(chapter_data.get("number", "?"))
        return f"Глава {ch_number} - {ch_name}" if ch_name else f"Глава {ch_number}"

    def _get_chapter_url(self, item: QTreeWidgetItem) -> Optional[str]:
        """Формирует ссылку на главу на сайте ranobelib.me."""
        if not self.novel_info:
            return None
        chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
        branch_id = item.data(1, Qt.ItemDataRole.UserRole) or item.data(0, BRANCH_ID_ROLE)
        if not chapter_data:
            return None

        slug = (
            self.novel_info.get("slug_url")
            or (
                f"{self.novel_info.get('id')}--{self.novel_info.get('slug')}"
                if self.novel_info.get("id") and self.novel_info.get("slug")
                else (self.novel_info.get("slug") or str(self.novel_info.get("id", "")))
            )
        )
        if not slug:
            return None

        site_url = self.api.site_url if self.api and getattr(self.api, "site_url", None) else "https://ranobelib.me"
        site_url = site_url.rstrip("/")
        vol = chapter_data.get("volume", "0")
        num = chapter_data.get("number", "0")
        url = f"{site_url}/ru/{slug}/read/v{vol}/c{num}"
        if branch_id is not None and str(branch_id) not in ("0", "default", ""):
            url += f"?bid={branch_id}"
        return url

    def _copy_to_clipboard(self, text: str) -> None:
        """Копирует текст в системный буфер обмена."""
        if text:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)

    def _open_url(self, url: str) -> None:
        """Открывает URL в браузере по умолчанию."""
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _open_preview(self, item: QTreeWidgetItem) -> None:
        """Открывает диалог предпросмотра главы."""
        if not self.api or not self.parser or not self.image_handler or not self.novel_info:
            return

        chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
        branch_id = item.data(1, Qt.ItemDataRole.UserRole) or item.data(0, BRANCH_ID_ROLE)

        if not chapter_data or branch_id is None:
            return

        try:
            preview_dialog = PreviewDialog(
                novel_info=self.novel_info,
                chapter_info=chapter_data,
                branch_id=str(branch_id),
                api=self.api,
                parser=self.parser,
                image_handler=self.image_handler,
                cache=self.cache,
                parent=self.window(),
            )

            preview_dialog.chapter_cached.connect(lambda *_: self.refresh_cached_chapters())
            preview_dialog.show()
        except Exception as e:
            logger.error("Ошибка при открытии предпросмотра: %s", e, exc_info=True)

    def _is_cache_enabled(self) -> bool:
        """Проверяет, включена ли опция использования локального кэша."""
        if self.settings_widget is not None and hasattr(self.settings_widget, "option_checkboxes"):
            chk = self.settings_widget.option_checkboxes.get("cache_chapters")
            if chk is not None:
                return chk.isChecked()
        return bool(settings.get("cache_chapters"))

    def _enable_cache_setting(self) -> None:
        """Включает опцию использования локального кэша в настройках и UI."""
        if self.settings_widget is not None and hasattr(self.settings_widget, "option_checkboxes"):
            chk = self.settings_widget.option_checkboxes.get("cache_chapters")
            if chk is not None:
                chk.setChecked(True)
                return
        settings.update("cache_chapters", True)
        settings.save()

    def _get_save_directory(self) -> str:
        """Возвращает каталог сохранения."""
        if self.settings_widget is not None and hasattr(self.settings_widget, "get_save_directory"):
            return self.settings_widget.get_save_directory()
        return str(settings.get("save_directory") or "downloads")

    def _get_download_options(self) -> Dict[str, bool]:
        """Возвращает словарь опций для сохранения глав."""
        if self.settings_widget is not None and hasattr(self.settings_widget, "get_options"):
            opts = dict(self.settings_widget.get_options())
        else:
            opts = {
                "cache_chapters": True,
                "download_cover": bool(settings.get("download_cover")),
                "download_images": bool(settings.get("download_images")),
                "compress_images": bool(settings.get("compress_images")),
                "add_translator": bool(settings.get("add_translator")),
                "group_by_volumes": bool(settings.get("group_by_volumes")),
            }
        opts["cache_chapters"] = True
        return opts

    def _save_leaves_to_cache(self, leaves: Sequence[QTreeWidgetItem]) -> None:
        """Сохраняет переданные листовые главы в кэш через DownloadService в фоновом потоке."""
        if not leaves or not self.novel_info or not self.api:
            return

        if not self._is_cache_enabled():
            confirmed = ask_confirmation(
                self.window(),
                "Использовать локальный кэш",
                "Опция «Использовать локальный кэш» отключена. Включить её для сохранения в кэш?",
                default_no=True,
            )
            if not confirmed:
                return
            self._enable_cache_setting()

        save_chapters_payload: List[Dict[str, Any]] = []
        for leaf in leaves:
            ch_data = leaf.data(0, Qt.ItemDataRole.UserRole)
            b_id = leaf.data(1, Qt.ItemDataRole.UserRole) or leaf.data(0, BRANCH_ID_ROLE)
            if ch_data and b_id is not None:
                save_chapters_payload.append({
                    "chapter": ch_data,
                    "branch_ids": [str(b_id)],
                })

        if not save_chapters_payload:
            return

        save_dir = self._get_save_directory()
        options = self._get_download_options()

        if DownloadDialog is not _DownloadDialogStub:
            dialog = DownloadDialog(
                novel_info=self.novel_info,
                selected_chapters=save_chapters_payload,
                selected_formats=[],
                api=self.api,
                parser=self.parser,
                image_handler=self.image_handler,
                save_dir=save_dir,
                options=options,
                cache=self.cache,
                all_chapters=self.chapters_data,
                parent=self.window(),
            )
            if hasattr(dialog, "exec"):
                dialog.exec()
            self.refresh_cached_chapters()
            return

        service = DownloadService(
            self.api,
            self.parser if self.parser is not None else RanobeLibParser(),
            self.image_handler if self.image_handler is not None else ImageHandler(),
            self.cache,
            CREATORS,
        )

        download_options = settings.snapshot(**options)

        worker = CacheSaveWorker(
            service=service,
            novel_info=self.novel_info,
            chapters_payload=save_chapters_payload,
            options=download_options,
            save_dir=save_dir,
            all_chapters=self.chapters_data,
            parent=None,
        )

        statusbar = getattr(self.window(), "statusbar", None)
        if statusbar is None and hasattr(self.window(), "statusBar"):
            try:
                statusbar = self.window().statusBar()
            except Exception:
                statusbar = None

        total_to_save = len(save_chapters_payload)
        if statusbar is not None:
            statusbar.showMessage(f"Сохранение глав в кэш: 0/{total_to_save}...")

        def _on_progress(current: int, total: int) -> None:
            if statusbar is not None:
                statusbar.showMessage(f"Сохранение глав в кэш: {current}/{total}...")

        def _on_result_ready(result: Any) -> None:
            self.refresh_cached_chapters()
            if statusbar is not None:
                if getattr(result, "cancelled", False):
                    statusbar.showMessage("Сохранение в кэш отменено", 3000)
                else:
                    statusbar.showMessage("✅ Главы успешно сохранены в кэш", 4000)

        def _on_error(err_msg: str) -> None:
            self.refresh_cached_chapters()
            if statusbar is not None:
                statusbar.showMessage(f"⚠️ Ошибка сохранения в кэш: {err_msg}", 5000)

        def _on_worker_finished() -> None:
            self._cache_save_workers.discard(worker)
            worker.deleteLater()

        worker.progress.connect(_on_progress)
        worker.result_ready.connect(_on_result_ready)
        worker.error.connect(_on_error)
        worker.finished.connect(_on_worker_finished)

        self._cache_save_workers.add(worker)
        worker.start()

    def _delete_leaves_from_cache(
        self, leaves: Sequence[QTreeWidgetItem], action_title: str
    ) -> None:
        """Удаляет указанные главы из кэша после подтверждения пользователем."""
        if not leaves or not self.novel_info:
            return

        novel_id = str(self.novel_info.get("id", ""))
        if not novel_id:
            return

        count = len(leaves)
        if count == 1:
            ch_data = leaves[0].data(0, Qt.ItemDataRole.UserRole)
            ch_title = self._get_chapter_title(ch_data) if ch_data else leaves[0].text(0)
            message = f"Удалить из кэша «{ch_title}»?"
        else:
            chapters_word = _pluralize_chapters_deletion(count)
            message = f"Удалить из кэша {chapters_word}?"

        if not ask_confirmation(self.window(), action_title, message, default_no=True):
            return

        keys_to_delete: List[Tuple[str, str, str]] = []
        for leaf in leaves:
            key = self._get_leaf_key(leaf)
            if key:
                keys_to_delete.append(key)

        self.cache.delete_chapters(novel_id, keys_to_delete)
        self.refresh_cached_chapters()

    def _set_leaves_checked(
        self, leaves: Sequence[QTreeWidgetItem], state: Qt.CheckState
    ) -> None:
        """Устанавливает состояние выбора для списка листовых элементов."""
        with QSignalBlocker(self):
            for leaf in leaves:
                leaf.setCheckState(0, state)
                t_key = leaf.data(0, TRANSLATION_KEY_ROLE)
                if t_key:
                    self.chapters_state[t_key] = state
                    for row in self._compact_rows_by_translation_key.get(t_key, ()):
                        self._sync_marker_states_for_row(row)
        self._update_stats()

    def _create_context_menu(self, position: QPoint) -> QMenu:
        """Создает и настраивает контекстное меню в зависимости от выбранного элемента."""
        menu = QMenu(self)

        item = self.itemAt(position)
        selected_items = self.selectedItems()

        if item is not None and len(selected_items) >= 2 and item in selected_items:
            self._build_multi_selection_menu(menu, selected_items)
        elif item is not None:
            if item.parent() is None:
                self._build_volume_menu(menu, item)
            elif item.childCount() > 0:
                self._build_multi_translation_chapter_menu(menu, item)
            else:
                self._build_single_chapter_menu(menu, item)
        else:
            self._build_empty_space_menu(menu)

        return menu

    def _build_empty_space_menu(self, menu: QMenu) -> None:
        """Строит контекстное меню для свободного пространства."""
        menu.addAction("Развернуть все", self.expandAll)
        menu.addAction("Свернуть все", self.collapseAll)

    def _build_volume_menu(self, menu: QMenu, item: QTreeWidgetItem) -> None:
        """Строит контекстное меню при клике на том."""
        can_cache = bool(self.novel_info and self.novel_info.get("id") and self.api)
        can_delete = bool(self.novel_info and self.novel_info.get("id"))

        leaves = self._get_leaf_items([item])
        uncached = [l for l in leaves if self._get_leaf_key(l) not in self._cached_chapters]
        cached = [l for l in leaves if self._get_leaf_key(l) in self._cached_chapters]

        has_cache_actions = False
        if uncached and can_cache:
            menu.addAction("Сохранить том в кэш", lambda: self._save_leaves_to_cache(uncached))
            has_cache_actions = True
        if cached and can_delete:
            menu.addAction("Очистить кэш тома", lambda: self._delete_leaves_from_cache(cached, "Очистить кэш тома"))
            has_cache_actions = True

        if has_cache_actions:
            menu.addSeparator()

        menu.addAction("Развернуть все", self.expandAll)
        menu.addAction("Свернуть все", self.collapseAll)

    def _build_multi_translation_chapter_menu(self, menu: QMenu, item: QTreeWidgetItem) -> None:
        """Строит контекстное меню для узла главы с несколькими переводами."""
        can_cache = bool(self.novel_info and self.novel_info.get("id") and self.api)
        can_delete = bool(self.novel_info and self.novel_info.get("id"))

        leaves = self._get_leaf_items([item])
        uncached = [l for l in leaves if self._get_leaf_key(l) not in self._cached_chapters]
        cached = [l for l in leaves if self._get_leaf_key(l) in self._cached_chapters]

        has_cache_actions = False
        if uncached and can_cache:
            menu.addAction(f"Сохранить в кэш ({len(uncached)})", lambda: self._save_leaves_to_cache(uncached))
            has_cache_actions = True
        if cached and can_delete:
            menu.addAction(f"Удалить из кэша ({len(cached)})", lambda: self._delete_leaves_from_cache(cached, "Удалить переводы главы"))
            has_cache_actions = True

        if has_cache_actions:
            menu.addSeparator()

        copy_menu = menu.addMenu("Копировать")
        first_child_data = leaves[0].data(0, Qt.ItemDataRole.UserRole) if leaves else item.data(0, Qt.ItemDataRole.UserRole)
        ch_title = self._get_chapter_title(first_child_data) if first_child_data else item.text(0)
        copy_menu.addAction("Название главы", lambda: self._copy_to_clipboard(ch_title))

        menu.addSeparator()
        menu.addAction("Развернуть все", self.expandAll)
        menu.addAction("Свернуть все", self.collapseAll)

    def _build_single_chapter_menu(self, menu: QMenu, item: QTreeWidgetItem) -> None:
        """Строит контекстное меню для одиночной главы или перевода."""
        can_cache = bool(self.novel_info and self.novel_info.get("id") and self.api)
        can_delete = bool(self.novel_info and self.novel_info.get("id"))

        ch_data = item.data(0, Qt.ItemDataRole.UserRole)
        b_id = item.data(1, Qt.ItemDataRole.UserRole) or item.data(0, BRANCH_ID_ROLE)
        key = self._get_leaf_key(item)
        is_cached = key in self._cached_chapters if key else False

        ch_title = self._get_chapter_title(ch_data) if ch_data else item.text(0)
        chapter_url = self._get_chapter_url(item)

        has_preview = bool(self.api and self.parser and self.image_handler and self.novel_info and ch_data and b_id is not None)
        if has_preview:
            menu.addAction("Читать / Предпросмотр", lambda: self._open_preview(item))

        if chapter_url:
            menu.addAction("Открыть главу на сайте", lambda: self._open_url(chapter_url))

        if has_preview or chapter_url:
            menu.addSeparator()

        has_cache_action = False
        if not is_cached:
            if can_cache:
                menu.addAction("Сохранить в кэш", lambda: self._save_leaves_to_cache([item]))
                has_cache_action = True
        else:
            if can_delete:
                menu.addAction("Удалить из кэша", lambda: self._delete_leaves_from_cache([item], "Удалить главу"))
                has_cache_action = True

        if has_cache_action:
            menu.addSeparator()

        copy_menu = menu.addMenu("Копировать")
        copy_menu.addAction("Название главы", lambda: self._copy_to_clipboard(ch_title))
        if chapter_url:
            copy_menu.addAction("Ссылку на главу", lambda: self._copy_to_clipboard(chapter_url))

        menu.addSeparator()
        menu.addAction("Развернуть все", self.expandAll)
        menu.addAction("Свернуть все", self.collapseAll)

    def _build_multi_selection_menu(self, menu: QMenu, selected_items: Sequence[QTreeWidgetItem]) -> None:
        """Строит контекстное меню при множественном выделении строк."""
        can_cache = bool(self.novel_info and self.novel_info.get("id") and self.api)
        can_delete = bool(self.novel_info and self.novel_info.get("id"))

        leaves = self._get_leaf_items(selected_items)
        if not leaves:
            self._build_empty_space_menu(menu)
            return

        has_unchecked = any(leaf.checkState(0) != Qt.CheckState.Checked for leaf in leaves)
        has_checked = any(leaf.checkState(0) == Qt.CheckState.Checked for leaf in leaves)

        has_check_actions = False
        if has_unchecked:
            menu.addAction("Отметить выделенные", lambda: self._set_leaves_checked(leaves, Qt.CheckState.Checked))
            has_check_actions = True
        if has_checked:
            menu.addAction("Снять отметку с выделенных", lambda: self._set_leaves_checked(leaves, Qt.CheckState.Unchecked))
            has_check_actions = True

        if has_check_actions:
            menu.addSeparator()

        uncached = [l for l in leaves if self._get_leaf_key(l) not in self._cached_chapters]
        cached = [l for l in leaves if self._get_leaf_key(l) in self._cached_chapters]

        has_cache_actions = False
        if uncached and can_cache:
            menu.addAction("Сохранить выделенные в кэш", lambda: self._save_leaves_to_cache(uncached))
            has_cache_actions = True
        if cached and can_delete:
            menu.addAction("Удалить выделенные из кэша", lambda: self._delete_leaves_from_cache(cached, "Удалить выделенные главы"))
            has_cache_actions = True

        if has_cache_actions:
            menu.addSeparator()

        menu.addAction("Развернуть все", self.expandAll)
        menu.addAction("Свернуть все", self.collapseAll)

    def _adjust_selection_for_context_menu(self, position: QPoint) -> None:
        """Нормализует выделение элементов перед показом контекстного меню."""
        item = self.itemAt(position)
        selected_items = self.selectedItems()

        if item is not None and len(selected_items) >= 2 and item in selected_items:
            pass
        elif item is not None:
            self.clearSelection()
            item.setSelected(True)
            self.setCurrentItem(item)
        else:
            self.clearSelection()

    def _show_context_menu(self, position: QPoint):
        """Показывает контекстное меню для дерева глав."""
        self._adjust_selection_for_context_menu(position)

        menu = self._create_context_menu(position)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        try:
            viewport = self.viewport()
            global_pos = (
                viewport.mapToGlobal(position) if viewport is not None else self.mapToGlobal(position)
            )
            menu.exec(global_pos)
        finally:
            menu.deleteLater()
