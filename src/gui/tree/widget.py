"""
Виджет дерева глав для отображения и выбора глав новеллы.
"""

from collections import defaultdict
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from PyQt6.QtCore import (
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QSignalBlocker,
    QTimer,
    Qt,
    QVariant,
    pyqtSignal,
)
from PyQt6.QtGui import QCursor, QIcon, QKeyEvent, QMouseEvent, QResizeEvent
from PyQt6.QtWidgets import (
    QApplication,
    QMenu,
    QStyle,
    QStyleOptionViewItem,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from ...api import RanobeLibAPI
from ...branches import (
    DEFAULT_TEAM_NAME,
    extract_branch_id,
    get_default_branch_chapters,
    parse_volume_number,
)
from ...cache import ChapterCache
from ...img import CoverSource, ImageHandler
from ...parser import RanobeLibParser
from ..branch_visual import (
    BranchVisualSpec,
    MarkerDescriptor,
    MarkerState,
    LANE_WIDTH,
    OVERFLOW_WIDTH,
    get_team_group_color,
)
from ..delegate import (
    CHAPTER_KEY_ROLE,
    TRANSLATION_KEY_ROLE,
    MARKER_DESCRIPTORS_ROLE,
    MARKER_STATES_ROLE,
    SCROLLBAR_RESERVE_WIDTH,
    BRANCH_ID_ROLE,
    BRANCH_SHAPE_ROLE,
    TEAM_COLOR_ROLE,
    ChapterItemDelegate,
)
from ..resources import SVG_CACHE_SAVED, get_svg_icon
from ..scrollbar import apply_custom_scrollbars_floating
from .cache_actions import CacheSaveWorker, ChapterCacheController
from .context_menu import ChapterTreeContextMenuBuilder
from .covers import COVER_KEY_ROLE, COVER_NODE_ROLE, CoverTreeController, is_cover_item
from .selection import (
    cycle_chapter_checkbox,
    cycle_volume_checkbox,
    sync_volume_check_state,
    toggle_translation,
)
from .stats import flush_stats_updates, update_stats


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
        self.empty_state_overlay = None

        self._cache_controller = ChapterCacheController(self)
        self._context_menu_builder = ChapterTreeContextMenuBuilder(self)
        self._shutdown_requested = False

        self._setup_ui()
        self.covers = CoverTreeController(self)

    @property
    def _cache_save_workers(self) -> Set[CacheSaveWorker]:
        """Возвращает множество активных фоновых воркеров сохранения кэша."""
        return self._cache_controller._cache_save_workers

    def request_shutdown(self) -> None:
        """Запрещает новые операции дерева и останавливает его таймеры."""
        self._shutdown_requested = True
        timer = getattr(self, "_stats_update_timer", None)
        if timer is not None:
            timer.stop()
        self._cache_controller.request_shutdown()
        self.covers.request_shutdown()

    def is_shutting_down(self) -> bool:
        """Признак выполненного решения о закрытии."""
        return self._shutdown_requested or self._cache_controller.is_shutting_down()

    def request_cancel_cache_workers(self) -> None:
        """Кооперативная отмена воркеров кэша без ожидания."""
        self._cache_controller.request_cancel_cache_workers()

    def pending_cache_workers(self) -> List[CacheSaveWorker]:
        """Начатые воркеры кэша до их GUI-cleanup."""
        return self._cache_controller.pending_cache_workers()

    def pending_cover_workers(self):
        """Начатые загрузки обложек до обработки finished в GUI."""
        return self.covers.pending_workers()

    def get_cover_source(self) -> Optional[CoverSource]:
        """Выбранная обложка книги, отдельно от серверных метаданных."""
        return self.covers.get_cover_source()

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

    def clear(self) -> None:
        covers = getattr(self, "covers", None)
        if covers is not None:
            covers.detach_items()
        super().clear()

    def cancel_cache_workers(self, timeout_ms: int = 2000) -> None:
        """Отменяет все активные фоновые операции кэширования и ожидает их завершения."""
        self._cache_controller.cancel_cache_workers(timeout_ms)

    def set_branch_priority_order(self, order: Sequence[str]) -> None:
        """Устанавливает актуальный порядок приоритета веток."""
        self._last_branch_priority_order = [str(bid) for bid in order]

    def set_branch_specs(self, specs: Sequence[BranchVisualSpec]):
        """Устанавливает визуальные спецификации веток в порядке приоритета."""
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
            if volume_item is None or is_cover_item(volume_item):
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
        self.setUniformRowHeights(True)
        self.itemChanged.connect(self._on_item_changed)
        self.itemExpanded.connect(self._on_item_expansion_changed)
        self.itemCollapsed.connect(self._on_item_expansion_changed)

        self.delegate = ChapterItemDelegate(self)
        self.setItemDelegate(self.delegate)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.itemClicked.connect(self._on_item_clicked)
        self.cache_icon = get_svg_icon(SVG_CACHE_SAVED)

        if sb := self.verticalScrollBar():
            sb.rangeChanged.connect(self._on_scrollbar_changed)

        apply_custom_scrollbars_floating(self)

        if vp := self.viewport():
            vp.setMouseTracking(True)

    def _on_scrollbar_changed(self, _min: int, _max: int) -> None:
        """Обработка изменения диапазона полосы прокрутки для пересчета вместимости маркеров."""
        self._recalculate_visible_lanes()

    def _on_item_expansion_changed(self, item: QTreeWidgetItem) -> None:
        """Обновляет сводку веток при раскрытии строки, не меняя выбор переводов."""
        if is_cover_item(item):
            self.covers.on_expansion_changed(item)
        QToolTip.hideText()
        self.viewport().update(self.visualItemRect(item))

    def resizeEvent(self, event: QResizeEvent):
        """Обработка изменения размера виджета с пересчетом вместимости ряда маркеров."""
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
            vsb = self.verticalScrollBar()
            sb_reserve = int(SCROLLBAR_RESERVE_WIDTH) if (vsb is not None and vsb.maximum() > vsb.minimum()) else 0
            available_no_overflow = max(0, viewport_width - 40 - 30 - sb_reserve)
            if max_lanes * LANE_WIDTH <= available_no_overflow:
                lane_count = max_lanes
            else:
                available_with_overflow = max(0, viewport_width - 40 - 30 - OVERFLOW_WIDTH - sb_reserve)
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
        self.set_novel_info(novel_info)

    def set_settings_widget(self, settings_widget: Any) -> None:
        """Устанавливает ссылку на виджет настроек."""
        if self.settings_widget is not None:
            previous = self.settings_widget.option_checkboxes.get("download_cover")
            if previous is not None:
                previous.toggled.disconnect(self.covers.set_enabled)
        self.settings_widget = settings_widget
        checkbox = settings_widget.option_checkboxes.get("download_cover")
        if checkbox is not None:
            checkbox.toggled.connect(self.covers.set_enabled)
            self.covers.set_enabled(checkbox.isChecked())

    def set_novel_info(self, novel_info: Optional[Dict[str, Any]]) -> None:
        """Устанавливает информацию о текущей новелле."""
        self.novel_info = novel_info
        self.covers.set_novel_info(novel_info)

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
        if self.is_shutting_down():
            return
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
        for _ in self.iter_update_chapters_tree(volumes_data, chapters_state, cached_chapters):
            pass

    def iter_update_chapters_tree(
        self,
        volumes_data: Dict[str, List[tuple]],
        chapters_state: Optional[Dict[tuple, Qt.CheckState]] = None,
        cached_chapters: Optional[Set[Tuple[str, str, str]]] = None,
    ) -> Iterator[None]:
        """Создаёт элементы по одной главе, позволяя возвращать управление циклу событий Qt."""
        self._stats_update_timer.stop()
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
                self.covers.attach_items()
                self._leaf_by_translation_key.clear()
                self._compact_rows_by_translation_key.clear()
                self._chapter_items_map.clear()
                top_level_items = []

                for vol_num in sorted(volumes_data.keys(), key=parse_volume_number):
                    has_volume = any(
                        chapter.get("volume") is not None and str(chapter["volume"]).strip()
                        for chapter, _ in volumes_data[vol_num]
                    )
                    vol_name = f"Том {vol_num}" if has_volume else "Том не указан"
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

                        yield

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
                        yield
        finally:
            self.setUpdatesEnabled(prev_updates)

        self._recalculate_visible_lanes()
        self._update_stats()

    def _sync_volume_check_state(self, vol_item: Optional[QTreeWidgetItem]) -> None:
        """Синхронизирует состояние чекбокса тома на основе состояний его глав."""
        sync_volume_check_state(vol_item)

    def cycle_volume_checkbox(self, vol_item: QTreeWidgetItem) -> bool:
        """
        Циклирует состояние чекбокса тома:
        Ничего -> Перевод по умолчанию в каждой главе -> Все переводы тома -> Ничего.
        """
        return cycle_volume_checkbox(self, vol_item)

    def cycle_chapter_checkbox(self, item: QTreeWidgetItem) -> bool:
        """Циклирует состояние чекбокса главы: Ничего -> Перевод по умолчанию -> Все -> Ничего."""
        return cycle_chapter_checkbox(self, item)

    def toggle_translation(self, trans_key: Tuple[str, str, str]) -> None:
        """Точечно инвертирует выбор конкретного перевода."""
        toggle_translation(self, trans_key)

    def keyPressEvent(self, event: QKeyEvent):
        """Перехват нажатия Space для циклирования чекбокса главы или тома."""
        if event.key() == Qt.Key.Key_Space:
            item = self.currentItem()
            if item is not None:
                if is_cover_item(item):
                    self.covers.activate_item(item)
                    event.accept()
                    return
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
            if vol_item is None or is_cover_item(vol_item):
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
                if vol_item and not is_cover_item(vol_item):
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
                if vol_item and not is_cover_item(vol_item):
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
        if is_cover_item(item):
            return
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
        flush_stats_updates(self)

    def _update_stats(self):
        """Обновляет статистику глав: (всего глав, всего переводов, отмечено переводов)."""
        update_stats(self)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, column: int):
        """Обработка двойного клика по элементу"""
        if is_cover_item(item):
            if item.data(0, COVER_NODE_ROLE) == "choice":
                self.covers.open_preview(item.data(0, COVER_KEY_ROLE))
            return
        self._open_preview(item)

    def _on_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.data(0, COVER_NODE_ROLE) == "choice":
            self.covers.activate_item(item)

    def _get_leaf_items(self, items: Sequence[QTreeWidgetItem]) -> List[QTreeWidgetItem]:
        """Рекурсивно собирает уникальные листовые элементы (переводы) из переданных узлов."""
        return self._context_menu_builder.get_leaf_items(items)

    def _get_leaf_key(self, leaf: QTreeWidgetItem) -> Optional[Tuple[str, str, str]]:
        """Возвращает ключ кэша (branch_id, volume, number) для листового элемента."""
        return self._context_menu_builder.get_leaf_key(leaf)

    def _get_chapter_title(self, chapter_data: Optional[Dict[str, Any]]) -> str:
        """Формирует название главы для отображения и буфера обмена."""
        return self._context_menu_builder.get_chapter_title(chapter_data)

    def _open_preview(self, item: QTreeWidgetItem) -> None:
        """Открывает диалог предпросмотра главы."""
        self._context_menu_builder.open_preview(item)

    def _save_leaves_to_cache(self, leaves: Sequence[QTreeWidgetItem]) -> None:
        """Сохраняет переданные листовые главы в кэш через DownloadService в фоновом потоке."""
        self._cache_controller.save_leaves_to_cache(leaves)

    def _delete_leaves_from_cache(
        self, leaves: Sequence[QTreeWidgetItem], action_title: str
    ) -> None:
        """Удаляет указанные главы из кэша после подтверждения пользователем."""
        self._cache_controller.delete_leaves_from_cache(leaves, action_title)

    def _set_leaves_checked(
        self, leaves: Sequence[QTreeWidgetItem], state: Qt.CheckState
    ) -> None:
        """Устанавливает состояние выбора для списка листовых элементов."""
        self._cache_controller.set_leaves_checked(leaves, state)

    def has_loaded_novel(self) -> bool:
        """Проверяет, загружена ли новелла."""
        return bool(self.novel_info)

    def is_empty_state_visible(self) -> bool:
        """Проверяет, отображается ли оверлей пустого состояния."""
        overlay = getattr(self, "empty_state_overlay", None)
        if overlay is not None and hasattr(overlay, "isHidden"):
            return not overlay.isHidden()
        vp = self.viewport()
        if vp is not None:
            child = vp.findChild(QWidget, "emptyStateOverlay")
            if child is not None and hasattr(child, "isHidden"):
                return not child.isHidden()
        return False

    def _create_context_menu(self, position: QPoint) -> QMenu:
        """Создает и настраивает контекстное меню в зависимости от выбранного элемента."""
        return self._context_menu_builder.create_context_menu(position)

    def _show_context_menu(self, position: QPoint):
        """Показывает контекстное меню для дерева глав."""
        if not self.has_loaded_novel() or self.is_empty_state_visible():
            return
        self._context_menu_builder.show_context_menu(position)
