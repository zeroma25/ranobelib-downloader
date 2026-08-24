"""
Виджет дерева глав для отображения и выбора глав новеллы
"""

from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt6.QtCore import QTimer, Qt, QVariant, pyqtSignal, QSignalBlocker
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import QMenu, QTreeWidgetItem, QTreeWidgetItemIterator, QTreeWidget
import base64

from ..api import RanobeLibAPI
from ..branches import (
    DEFAULT_TEAM_NAME,
    extract_branch_id,
    get_default_branch_chapters,
    parse_volume_number,
)
from ..cache import ChapterCache
from ..img import ImageHandler
from ..parser import RanobeLibParser
from .chapter_delegate import TEAM_NAME_ROLE, SINGLE_LINE_ITEM_ROLE, ChapterItemDelegate
from .preview_dialog import PreviewDialog


class ChapterTree(QTreeWidget):
    """Виджет дерева глав для отображения и выбора глав новеллы"""

    stats_changed = pyqtSignal(int, int)

    def __init__(self, cache: ChapterCache, parent=None):
        super().__init__(parent)
        self.cache = cache
        self.chapters_state: Dict[Tuple[str, str, str], Qt.CheckState] = {}
        self.chapters_data: Optional[List[Dict[str, Any]]] = None
        self._cached_chapters: Set[Tuple[str, str, str]] = set()
        self._cache_loaded: bool = False
        self._expanded_state: Dict[Tuple[str, ...], bool] = {}
        self._stats_update_timer = QTimer(self)
        self._stats_update_timer.setSingleShot(True)
        self._stats_update_timer.timeout.connect(self._update_stats)
        
        self.api: Optional[RanobeLibAPI] = None
        self.parser: Optional[RanobeLibParser] = None
        self.image_handler: Optional[ImageHandler] = None
        self.novel_info: Optional[Dict[str, Any]] = None
        
        self._setup_ui()

    def set_chapters_data(self, chapters_data: Optional[List[Dict[str, Any]]]):
        """Сохраняет полный список данных о главах новеллы."""
        self.chapters_data = chapters_data

    def clear_chapters_data(self):
        """Сбрасывает сохраненный список данных о главах, состояние чекбоксов и раскрытия."""
        self.clear()
        self.chapters_data = None
        self.chapters_state.clear()
        self._cached_chapters.clear()
        self._cache_loaded = False
        self._expanded_state.clear()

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
                chapter_data = chapter_item.child(0).data(0, Qt.ItemDataRole.UserRole)
                if not chapter_data:
                    continue
                chapter_key = (
                    "chapter",
                    str(chapter_data.get("volume", "0")),
                    str(chapter_data.get("number", "0")),
                )
                state[chapter_key] = chapter_item.isExpanded()
        self._expanded_state.update(state)

    def _setup_ui(self):
        """Настройка интерфейса виджета"""
        self.setHeaderHidden(True)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.itemChanged.connect(self._on_item_changed)

        self.delegate = ChapterItemDelegate(self)
        self.setItemDelegate(self.delegate)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        
        self.itemDoubleClicked.connect(self._on_item_double_clicked)
        
        cache_icon_b64 = "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAACXBIWXMAAAsTAAALEwEAmpwYAAACc0lEQVR4nO1WOYgUURBtL0RXVDQZRMU1F1FEUVcQ3dQLj2SFZVFQgw00EWST2XRVzMw8EMxExUAzNfTKPAcWoe223vvdzKDgEahfiqmFoZnZ6Z6dFYR5UMHU+eb/6qofBD308D/Cez+HZInkRpOS6ma9MOvFrgKISfpGMZ3aNnS9cLVaXQbgJoDfAH4BeEJynOQZk3EAT82mPtfTNF3aleIA1pN8C+APgGtRFK1p5RvH8VoAN9SX5BsR6Z9R8TAMVwCokPxG8kjeOOfcMY0B8KFWqy3vmADJ+3ak+1vYh1Wa2QActNg7HRUXkd3WYJda+QB4qTLNH7iiOZxzuwoTIPkAwBe9hk4JRFG0EsBXPcmixZeQ/EHy1nR+7QhYrtskv4tIXxECA3b8w20IvMhBYMRy7chNwDl31IbL3kzBIe/9/AyBV1O/1QbgeCZm0Ajk/ooCTWJBA1M6EdlnuruVSmVhloDqSN5TH/XNnmaWWDsCg1nWOusBTFiyh2EYLiL5XAnEcbwYwCOzTTTuBZsJSmpPbgJpmq62aXYxayNZNnKPddoBeK9j2HTlJv6XNVeSJKtyE1Boc5Gc9N7PCzIgeT67jFSX9dNYkh/1pIKiYH3JaOKRFvZR2w96UqPNfETkhF3LqcIEvPcLbA84EVnXzAfASZUWxftJJgDeNX45hSAiW20gvda+yBunG1P7QwdQkiRbgpnA1WfCTwCfARxo5w/gEADRGJKHg26A5E4AkfXEMwBnnXOb7FlWcs5tBnBOm83u/BOA7UE3ISJ9AMaaPccan2UALuhcCGYL3vu5IrINwGmbCWXtcu2Xf/Iw7aGHoMv4C3o9+FwPrwvXAAAAAElFTkSuQmCC"
        pixmap = QPixmap()
        pixmap.loadFromData(base64.b64decode(cache_icon_b64))
        self.cache_icon = QIcon(pixmap)

    def set_api_components(
        self, 
        api: RanobeLibAPI, 
        parser: RanobeLibParser, 
        image_handler: ImageHandler,
        novel_info: Dict[str, Any]
    ):
        """Устанавливает компоненты API для работы с предпросмотром"""
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.novel_info = novel_info

    def set_team_colors(self, colors: Dict[str, str]):
        """Установка словаря цветов для команд."""
        self.delegate.set_team_colors(colors)

    def set_cached_chapters(self, cached_chapters: Set[Tuple[str, str, str]]):
        """Устанавливает множество кэшированных глав и обновляет иконки в дереве без перестроения."""
        self._cached_chapters = set(cached_chapters)
        self._cache_loaded = True
        self._refresh_cache_icons()

    def refresh_cached_chapters(self):
        """Перечитывает кэшированные главы из базы и обновляет иконки в дереве."""
        if self.novel_info:
            novel_id = str(self.novel_info.get("id", ""))
            try:
                cached = self.cache.get_cached_chapters(novel_id) if novel_id else set()
            except Exception:
                cached = set()
            self.set_cached_chapters(cached)

    def _refresh_cache_icons(self):
        """Обновляет иконки и тултипы кэша для всех существующих элементов дерева."""
        iterator = QTreeWidgetItemIterator(self)
        empty_icon = QIcon()
        while iterator.value():
            item = iterator.value()
            if item:
                chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
                branch_id = item.data(1, Qt.ItemDataRole.UserRole)
                if chapter_data and branch_id is not None:
                    key = (
                        str(branch_id),
                        str(chapter_data.get("volume", "0")),
                        str(chapter_data.get("number", "0")),
                    )
                    if key in self._cached_chapters:
                        item.setIcon(0, self.cache_icon)
                        item.setToolTip(0, "Сохранено в кэш")
                    else:
                        item.setIcon(0, empty_icon)
                        item.setToolTip(0, "")
            iterator += 1

    def update_chapters_tree(
        self,
        volumes_data: Dict[str, List[tuple]],
        chapters_state: Optional[Dict[tuple, Qt.CheckState]] = None,
        cached_chapters: Optional[Set[Tuple[str, str, str]]] = None,
    ):
        """Обновление дерева глав на основе данных о томах и главах"""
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

                        ch_name = chapter.get("name", "").strip()
                        ch_number = chapter.get("number", "?")

                        chapter_title = f"Глава {ch_number} - {ch_name}" if ch_name else f"Глава {ch_number}"

                        if len(translations) == 1:
                            trans_info = translations[0]
                            branch_id = trans_info["id"]
                            teams = trans_info["teams"]
                            translator_name = ", ".join(teams) if teams else DEFAULT_TEAM_NAME
                            coloring_team_name = teams[0] if teams else translator_name

                            full_title = f"{chapter_title} [{translator_name}]"

                            ch_item = QTreeWidgetItem([full_title])
                            ch_item.setData(0, SINGLE_LINE_ITEM_ROLE, True)
                            ch_item.setData(0, TEAM_NAME_ROLE, coloring_team_name)
                            ch_item.setFlags(ch_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)

                            key = (
                                str(chapter.get("volume", "0")),
                                str(chapter.get("number", "0")),
                                str(branch_id),
                            )
                            check_state = self.chapters_state.get(key, Qt.CheckState.Checked)
                            ch_item.setCheckState(0, check_state)
                            self.chapters_state[key] = check_state

                            ch_item.setData(0, Qt.ItemDataRole.UserRole, QVariant(chapter))
                            ch_item.setData(1, Qt.ItemDataRole.UserRole, QVariant(branch_id))

                            if (str(branch_id), str(chapter.get("volume", "0")), str(chapter.get("number", "0"))) in self._cached_chapters:
                                ch_item.setIcon(0, self.cache_icon)
                                ch_item.setToolTip(0, "Сохранено в кэш")

                            vol_item.addChild(ch_item)
                        else:
                            ch_item = QTreeWidgetItem([chapter_title])
                            ch_item.setFlags(
                                ch_item.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable
                            )
                            ch_item.setCheckState(0, Qt.CheckState.Checked)

                            for trans_info in translations:
                                branch_id = trans_info["id"]
                                teams = trans_info["teams"]

                                translator_name = ", ".join(teams) if teams else DEFAULT_TEAM_NAME
                                coloring_team_name = teams[0] if teams else translator_name
                                display_name = f"[{translator_name}]"

                                translation_item = QTreeWidgetItem([display_name])
                                translation_item.setData(0, TEAM_NAME_ROLE, coloring_team_name)

                                translation_item.setFlags(translation_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)

                                key = (
                                    str(chapter.get("volume", "0")),
                                    str(chapter.get("number", "0")),
                                    str(branch_id),
                                )
                                check_state = self.chapters_state.get(key, Qt.CheckState.Checked)
                                translation_item.setCheckState(0, check_state)
                                self.chapters_state[key] = check_state

                                translation_item.setData(0, Qt.ItemDataRole.UserRole, QVariant(chapter))
                                translation_item.setData(1, Qt.ItemDataRole.UserRole, QVariant(branch_id))
                                
                                if (str(branch_id), str(chapter.get("volume", "0")), str(chapter.get("number", "0"))) in self._cached_chapters:
                                    translation_item.setIcon(0, self.cache_icon)
                                    translation_item.setToolTip(0, "Сохранено в кэш")

                                ch_item.addChild(translation_item)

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
                        chapter_data = chapter_item.child(0).data(0, Qt.ItemDataRole.UserRole)
                        if not chapter_data:
                            continue
                        chapter_key = (
                            "chapter",
                            str(chapter_data.get("volume", "0")),
                            str(chapter_data.get("number", "0")),
                        )
                        chapter_item.setExpanded(
                            self._expanded_state.get(chapter_key, True)
                        )
        finally:
            self.setUpdatesEnabled(prev_updates)

        self._update_stats()

    def save_chapters_state(self) -> Dict[Tuple[str, str, str], Qt.CheckState]:
        """Возвращает текущее состояние (выбрано/не выбрано) всех глав-переводов из словаря."""
        return dict(self.chapters_state)

    def get_selected_chapters(self) -> List[Dict[str, Any]]:
        """Возвращает список выбранных для скачивания глав-переводов"""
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
                            if ch_item.data(0, TEAM_NAME_ROLE) is not None:
                                selected_chapters.append(
                                    {"chapter": chapter_data, "branch_ids": [branch_id]}
                                )
                else:
                    for k in range(ch_item.childCount()):
                        translation_item = ch_item.child(k)
                        if translation_item is None:
                            continue

                        if translation_item.checkState(0) == Qt.CheckState.Checked:
                            chapter_data = translation_item.data(0, Qt.ItemDataRole.UserRole)
                            branch_id = translation_item.data(1, Qt.ItemDataRole.UserRole)

                            if chapter_data and branch_id is not None:
                                selected_chapters.append(
                                    {"chapter": chapter_data, "branch_ids": [branch_id]}
                                )

        return selected_chapters

    def set_check_state_for_all_items(self, state: Qt.CheckState):
        """Устанавливает состояние чекбокса для всех элементов в дереве"""
        with QSignalBlocker(self):
            iterator = QTreeWidgetItemIterator(self)
            while iterator.value():
                item = iterator.value()
                if item:
                    item.setCheckState(0, state)
                    chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
                    branch_id = item.data(1, Qt.ItemDataRole.UserRole)
                    if chapter_data and branch_id is not None:
                        key = (
                            str(chapter_data.get("volume", "0")),
                            str(chapter_data.get("number", "0")),
                            str(branch_id),
                        )
                        self.chapters_state[key] = state
                iterator += 1

        self._update_stats()

    def select_default_chapters(self):
        """Выбирает по одному переводу для каждой главы по умолчанию."""
        allowed_branch_ids: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
        leaf_items: List[Tuple[Tuple[str, str, str], QTreeWidgetItem]] = []
        fallback_chapters_map: Dict[Tuple[str, str], Dict[str, Any]] = {}

        iterator = QTreeWidgetItemIterator(self)
        while iterator.value():
            item = iterator.value()
            if item:
                chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
                branch_id = item.data(1, Qt.ItemDataRole.UserRole)

                if chapter_data is not None and branch_id is not None:
                    vol = str(chapter_data.get("volume", "0"))
                    num = str(chapter_data.get("number", "0"))
                    bid = str(branch_id)
                    ch_key = (vol, num)
                    item_key = (vol, num, bid)

                    allowed_branch_ids[ch_key].add(bid)
                    leaf_items.append((item_key, item))
                    if ch_key not in fallback_chapters_map:
                        fallback_chapters_map[ch_key] = chapter_data
            iterator += 1

        if not leaf_items:
            self._update_stats()
            return

        source_chapters = (
            self.chapters_data
            if self.chapters_data is not None
            else list(fallback_chapters_map.values())
        )

        default_chapters = get_default_branch_chapters(
            source_chapters, allowed_branch_ids=allowed_branch_ids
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
            for item_key, item in leaf_items:
                state = (
                    Qt.CheckState.Checked
                    if item_key in canonical_selected_keys
                    else Qt.CheckState.Unchecked
                )
                item.setCheckState(0, state)
                self.chapters_state[item_key] = state

        self._update_stats()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int):
        """Обновляет состояние чекбокса в словаре и запускает таймер пересчета статистики"""
        if column == 0:
            chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
            branch_id = item.data(1, Qt.ItemDataRole.UserRole)
            if chapter_data and branch_id is not None:
                key = (
                    str(chapter_data.get("volume", "0")),
                    str(chapter_data.get("number", "0")),
                    str(branch_id),
                )
                self.chapters_state[key] = item.checkState(0)

            self._stats_update_timer.start(75)

    def _update_stats_on_change(self, item: QTreeWidgetItem, column: int):
        """Совместимость со старым слотом обновления статистики"""
        self._on_item_changed(item, column)

    def _update_stats(self):
        """Обновляет статистику выбранных глав"""
        self._stats_update_timer.stop()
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

                if ch_item.childCount() == 0:
                    if ch_item.data(0, TEAM_NAME_ROLE) is not None:
                        total_translations += 1
                        if ch_item.checkState(0) == Qt.CheckState.Checked:
                            selected_translations += 1
                else:
                    for k in range(ch_item.childCount()):
                        translation_item = ch_item.child(k)
                        if translation_item is None:
                            continue

                        total_translations += 1

                        if translation_item.checkState(0) == Qt.CheckState.Checked:
                            selected_translations += 1

        self.stats_changed.emit(total_translations, selected_translations)

        if viewport := self.viewport():
            viewport.update()

    def _on_item_double_clicked(self, item: QTreeWidgetItem, column: int):
        """Обработка двойного клика по элементу"""
        if not self.api or not self.parser or not self.image_handler or not self.novel_info:
            return
        
        chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
        branch_id = item.data(1, Qt.ItemDataRole.UserRole)
        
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
                parent=self.window()
            )
            
            def on_chapter_cached(n_id, b_id, vol, num):
                if str(b_id) == str(branch_id) and str(vol) == str(chapter_data.get("volume", "0")) and str(num) == str(chapter_data.get("number", "0")):
                    item.setIcon(0, self.cache_icon)
                    item.setToolTip(0, "Сохранено в кэш")
                    self._cached_chapters.add((str(b_id), str(vol), str(num)))
                    
            preview_dialog.chapter_cached.connect(on_chapter_cached)
            preview_dialog.show()
        except Exception as e:
            print(f"Ошибка при открытии предпросмотра: {e}")

    def _show_context_menu(self, position):
        """Показывает контекстное меню для дерева глав."""
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.FramelessWindowHint)
        
        expand_action = menu.addAction("Развернуть все")
        collapse_action = menu.addAction("Свернуть все")

        viewport = self.viewport()
        global_pos = (
            viewport.mapToGlobal(position) if viewport is not None else self.mapToGlobal(position)
        )
        action = menu.exec(global_pos)
        if action == expand_action:
            self.expandAll()
        elif action == collapse_action:
            self.collapseAll() 
