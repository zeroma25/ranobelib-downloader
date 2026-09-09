"""
Виджет дерева глав для отображения и выбора глав новеллы
"""

from collections import defaultdict
import logging
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from PyQt6.QtCore import QPoint, QTimer, QUrl, Qt, QVariant, pyqtSignal, QSignalBlocker
from PyQt6.QtGui import QDesktopServices, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QMenu,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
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
from .download_dialog import DownloadDialog
from ..img import ImageHandler
from ..parser import RanobeLibParser
from ..settings import settings
from .chapter_delegate import TEAM_NAME_ROLE, SINGLE_LINE_ITEM_ROLE, ChapterItemDelegate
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
        self._last_branch_priority_order: List[str] = []
        self._stats_update_timer = QTimer(self)
        self._stats_update_timer.setSingleShot(True)
        self._stats_update_timer.timeout.connect(self._update_stats)
        
        self.api: Optional[RanobeLibAPI] = None
        self.parser: Optional[RanobeLibParser] = None
        self.image_handler: Optional[ImageHandler] = None
        self.novel_info: Optional[Dict[str, Any]] = None
        self.settings_widget: Optional[Any] = None
        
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
        self._last_branch_priority_order.clear()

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
        
        self.cache_icon = get_svg_icon(SVG_CACHE_SAVED)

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
                            ch_item.setData(0, Qt.ItemDataRole.UserRole, QVariant(chapter))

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

    def select_default_chapters(
        self, branch_priority_order: Optional[Sequence[str]] = None
    ):
        """Выбирает по одному переводу для каждой главы по умолчанию с учетом порядка приоритета веток."""
        if branch_priority_order is not None:
            self._last_branch_priority_order = list(branch_priority_order)
        else:
            branch_priority_order = self._last_branch_priority_order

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

    def flush_stats_updates(self) -> None:
        """Принудительно завершает отложенное обновление статистики глав."""
        if self._stats_update_timer.isActive():
            self._update_stats()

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
        branch_id = item.data(1, Qt.ItemDataRole.UserRole)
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
        """Возвращает словарь опций для DownloadDialog."""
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
        """Сохраняет переданные листовые главы в кэш через DownloadDialog."""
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
            b_id = leaf.data(1, Qt.ItemDataRole.UserRole)
            if ch_data and b_id is not None:
                save_chapters_payload.append({
                    "chapter": ch_data,
                    "branch_ids": [str(b_id)],
                })

        if not save_chapters_payload:
            return

        save_dir = self._get_save_directory()
        options = self._get_download_options()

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
        dialog.exec()
        self.refresh_cached_chapters()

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
                ch_data = leaf.data(0, Qt.ItemDataRole.UserRole)
                b_id = leaf.data(1, Qt.ItemDataRole.UserRole)
                if ch_data and b_id is not None:
                    key = (
                        str(ch_data.get("volume", "0")),
                        str(ch_data.get("number", "0")),
                        str(b_id),
                    )
                    self.chapters_state[key] = state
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
        b_id = item.data(1, Qt.ItemDataRole.UserRole)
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
