"""
Контекстные меню и вспомогательные действия (буфер обмена, ссылки, предпросмотр) для дерева глав.
"""

import logging
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from PyQt6.QtCore import QPoint, QUrl, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QMenu, QTreeWidgetItem, QWidget

from ..delegate import BRANCH_ID_ROLE, TRANSLATION_KEY_ROLE
from ..floating import FloatingMenu
from ..preview_dialog import PreviewDialog
from .covers import is_cover_item

logger = logging.getLogger(__name__)


class ChapterTreeContextMenuBuilder:
    """Построитель контекстных меню для дерева глав."""

    def __init__(self, tree: Any) -> None:
        self.tree = tree

    def has_loaded_novel(self) -> bool:
        """Проверяет, загружена ли новелла в дерево глав."""
        has_fn = getattr(self.tree, "has_loaded_novel", None)
        if callable(has_fn):
            res = has_fn()
            if isinstance(res, bool):
                return res
        novel_info = getattr(self.tree, "novel_info", None)
        if isinstance(novel_info, dict):
            return bool(novel_info)
        return False

    def is_empty_state_visible(self) -> bool:
        """Проверяет, отображается ли оверлей пустого состояния в дереве."""
        empty_fn = getattr(self.tree, "is_empty_state_visible", None)
        if callable(empty_fn):
            res = empty_fn()
            if isinstance(res, bool):
                return res
        overlay = getattr(self.tree, "empty_state_overlay", None)
        if overlay is not None and hasattr(overlay, "isHidden"):
            vis = not overlay.isHidden()
            if isinstance(vis, bool):
                return vis
        vp = getattr(self.tree, "viewport", None)
        if callable(vp):
            viewport_widget = vp()
            if viewport_widget is not None and hasattr(viewport_widget, "findChild"):
                child = viewport_widget.findChild(QWidget, "emptyStateOverlay")
                if child is not None and hasattr(child, "isHidden"):
                    vis = not child.isHidden()
                    if isinstance(vis, bool):
                        return vis
        return False

    def is_tree_empty(self) -> bool:
        """Проверяет, пусто ли дерево глав (нет элементов)."""
        count_fn = getattr(self.tree, "topLevelItemCount", None)
        if callable(count_fn):
            count = count_fn()
            if isinstance(count, int):
                return count == 0
        return False

    def get_leaf_items(self, items: Sequence[QTreeWidgetItem]) -> List[QTreeWidgetItem]:
        """Рекурсивно собирает уникальные листовые элементы (переводы) из переданных узлов."""
        leaves: List[QTreeWidgetItem] = []
        seen_keys: Set[Tuple[str, str, str]] = set()

        def collect(it: QTreeWidgetItem):
            if is_cover_item(it):
                return
            if it.childCount() == 0:
                key = self.get_leaf_key(it)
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

    def get_leaf_key(self, leaf: QTreeWidgetItem) -> Optional[Tuple[str, str, str]]:
        """Возвращает ключ кэша (branch_id, volume, number) для листового элемента."""
        if is_cover_item(leaf):
            return None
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

    def get_chapter_title(self, chapter_data: Optional[Dict[str, Any]]) -> str:
        """Формирует название главы для отображения и буфера обмена."""
        if not chapter_data:
            return ""
        ch_name = str(chapter_data.get("name", "") or "").strip()
        ch_number = str(chapter_data.get("number", "?"))
        return f"Глава {ch_number} - {ch_name}" if ch_name else f"Глава {ch_number}"

    def get_chapter_url(self, item: QTreeWidgetItem) -> Optional[str]:
        """Формирует ссылку на главу на сайте ranobelib.me."""
        if not self.tree.novel_info:
            return None
        chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
        branch_id = item.data(1, Qt.ItemDataRole.UserRole) or item.data(0, BRANCH_ID_ROLE)
        if not chapter_data:
            return None

        slug = (
            self.tree.novel_info.get("slug_url")
            or (
                f"{self.tree.novel_info.get('id')}--{self.tree.novel_info.get('slug')}"
                if self.tree.novel_info.get("id") and self.tree.novel_info.get("slug")
                else (self.tree.novel_info.get("slug") or str(self.tree.novel_info.get("id", "")))
            )
        )
        if not slug:
            return None

        site_url = self.tree.api.site_url if self.tree.api and getattr(self.tree.api, "site_url", None) else "https://ranobelib.me"
        site_url = site_url.rstrip("/")
        vol = chapter_data.get("volume", "0")
        num = chapter_data.get("number", "0")
        url = f"{site_url}/ru/{slug}/read/v{vol}/c{num}"
        if branch_id is not None and str(branch_id) not in ("0", "default", ""):
            url += f"?bid={branch_id}"
        return url

    def copy_to_clipboard(self, text: str) -> None:
        """Копирует текст в системный буфер обмена."""
        if text:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)

    def open_url(self, url: str) -> None:
        """Открывает URL в браузере по умолчанию."""
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def open_preview(self, item: QTreeWidgetItem) -> None:
        """Открывает диалог предпросмотра главы."""
        if is_cover_item(item) or self.tree.is_shutting_down():
            return
        if not self.tree.api or not self.tree.parser or not self.tree.image_handler or not self.tree.novel_info:
            return

        chapter_data = item.data(0, Qt.ItemDataRole.UserRole)
        branch_id = item.data(1, Qt.ItemDataRole.UserRole) or item.data(0, BRANCH_ID_ROLE)

        if not chapter_data or branch_id is None:
            return

        try:
            preview_dialog = PreviewDialog(
                novel_info=self.tree.novel_info,
                chapter_info=chapter_data,
                branch_id=str(branch_id),
                api=self.tree.api,
                parser=self.tree.parser,
                image_handler=self.tree.image_handler,
                cache=self.tree.cache,
                parent=self.tree.window(),
            )

            preview_dialog.chapter_cached.connect(lambda *_: self.tree.refresh_cached_chapters())
            preview_dialog.show()
        except Exception as e:
            logger.error("Ошибка при открытии предпросмотра: %s", e, exc_info=True)

    def create_context_menu(self, position: QPoint) -> FloatingMenu:
        """Создает и настраивает контекстное меню в зависимости от выбранного элемента."""
        menu = FloatingMenu(self.tree)

        if not self.has_loaded_novel() or self.is_empty_state_visible():
            return menu

        item = self.tree.itemAt(position)
        if is_cover_item(item):
            return menu
        selected_items = self.tree.selectedItems()

        if item is not None and len(selected_items) >= 2 and item in selected_items:
            self.build_multi_selection_menu(menu, selected_items)
        elif item is not None:
            if item.parent() is None:
                self.build_volume_menu(menu, item)
            elif item.childCount() > 0:
                self.build_multi_translation_chapter_menu(menu, item)
            else:
                self.build_single_chapter_menu(menu, item)
        else:
            self.build_empty_space_menu(menu)

        return menu

    def build_empty_space_menu(self, menu: QMenu) -> None:
        """Строит контекстное меню для свободного пространства."""
        if not self.has_loaded_novel() or self.is_empty_state_visible() or self.is_tree_empty():
            return
        menu.addAction("Развернуть все", self.tree.expandAll)
        menu.addAction("Свернуть все", self.tree.collapseAll)

    def build_volume_menu(self, menu: QMenu, item: QTreeWidgetItem) -> None:
        """Строит контекстное меню при клике на том."""
        can_cache = bool(self.tree.novel_info and self.tree.novel_info.get("id") and self.tree.api)
        can_delete = bool(self.tree.novel_info and self.tree.novel_info.get("id"))

        leaves = self.get_leaf_items([item])
        uncached = [l for l in leaves if self.get_leaf_key(l) not in self.tree._cached_chapters]
        cached = [l for l in leaves if self.get_leaf_key(l) in self.tree._cached_chapters]

        has_cache_actions = False
        if uncached and can_cache:
            action = menu.addAction("Сохранить том в кэш", lambda: self.tree._save_leaves_to_cache(uncached))
            action.setEnabled(not self.tree._cache_save_workers)
            has_cache_actions = True
        if cached and can_delete:
            menu.addAction("Очистить кэш тома", lambda: self.tree._delete_leaves_from_cache(cached, "Очистить кэш тома"))
            has_cache_actions = True

        if has_cache_actions:
            menu.addSeparator()

        menu.addAction("Развернуть все", self.tree.expandAll)
        menu.addAction("Свернуть все", self.tree.collapseAll)

    def build_multi_translation_chapter_menu(self, menu: QMenu, item: QTreeWidgetItem) -> None:
        """Строит контекстное меню для узла главы с несколькими переводами."""
        can_cache = bool(self.tree.novel_info and self.tree.novel_info.get("id") and self.tree.api)
        can_delete = bool(self.tree.novel_info and self.tree.novel_info.get("id"))

        leaves = self.get_leaf_items([item])
        uncached = [l for l in leaves if self.get_leaf_key(l) not in self.tree._cached_chapters]
        cached = [l for l in leaves if self.get_leaf_key(l) in self.tree._cached_chapters]

        has_cache_actions = False
        if uncached and can_cache:
            action = menu.addAction(f"Сохранить в кэш ({len(uncached)})", lambda: self.tree._save_leaves_to_cache(uncached))
            action.setEnabled(not self.tree._cache_save_workers)
            has_cache_actions = True
        if cached and can_delete:
            menu.addAction(f"Удалить из кэша ({len(cached)})", lambda: self.tree._delete_leaves_from_cache(cached, "Удалить переводы главы"))
            has_cache_actions = True

        if has_cache_actions:
            menu.addSeparator()

        copy_menu = menu.addMenu("Копировать")
        first_child_data = leaves[0].data(0, Qt.ItemDataRole.UserRole) if leaves else item.data(0, Qt.ItemDataRole.UserRole)
        ch_title = self.get_chapter_title(first_child_data) if first_child_data else item.text(0)
        copy_menu.addAction("Название главы", lambda: self.copy_to_clipboard(ch_title))

        menu.addSeparator()
        menu.addAction("Развернуть все", self.tree.expandAll)
        menu.addAction("Свернуть все", self.tree.collapseAll)

    def build_single_chapter_menu(self, menu: QMenu, item: QTreeWidgetItem) -> None:
        """Строит контекстное меню для одиночной главы или перевода."""
        can_cache = bool(self.tree.novel_info and self.tree.novel_info.get("id") and self.tree.api)
        can_delete = bool(self.tree.novel_info and self.tree.novel_info.get("id"))

        ch_data = item.data(0, Qt.ItemDataRole.UserRole)
        b_id = item.data(1, Qt.ItemDataRole.UserRole) or item.data(0, BRANCH_ID_ROLE)
        key = self.get_leaf_key(item)
        is_cached = key in self.tree._cached_chapters if key else False

        ch_title = self.get_chapter_title(ch_data) if ch_data else item.text(0)
        chapter_url = self.get_chapter_url(item)

        has_preview = bool(self.tree.api and self.tree.parser and self.tree.image_handler and self.tree.novel_info and ch_data and b_id is not None)
        if has_preview:
            menu.addAction("Читать / Предпросмотр", lambda: self.open_preview(item))

        if chapter_url:
            menu.addAction("Открыть главу на сайте", lambda: self.open_url(chapter_url))

        if has_preview or chapter_url:
            menu.addSeparator()

        has_cache_action = False
        if not is_cached:
            if can_cache:
                action = menu.addAction("Сохранить в кэш", lambda: self.tree._save_leaves_to_cache([item]))
                action.setEnabled(not self.tree._cache_save_workers)
                has_cache_action = True
        else:
            if can_delete:
                menu.addAction("Удалить из кэша", lambda: self.tree._delete_leaves_from_cache([item], "Удалить главу"))
                has_cache_action = True

        if has_cache_action:
            menu.addSeparator()

        copy_menu = menu.addMenu("Копировать")
        copy_menu.addAction("Название главы", lambda: self.copy_to_clipboard(ch_title))
        if chapter_url:
            copy_menu.addAction("Ссылку на главу", lambda: self.copy_to_clipboard(chapter_url))

        menu.addSeparator()
        menu.addAction("Развернуть все", self.tree.expandAll)
        menu.addAction("Свернуть все", self.tree.collapseAll)

    def build_multi_selection_menu(self, menu: QMenu, selected_items: Sequence[QTreeWidgetItem]) -> None:
        """Строит контекстное меню при множественном выделении строк."""
        can_cache = bool(self.tree.novel_info and self.tree.novel_info.get("id") and self.tree.api)
        can_delete = bool(self.tree.novel_info and self.tree.novel_info.get("id"))

        leaves = self.get_leaf_items(selected_items)
        if not leaves:
            self.build_empty_space_menu(menu)
            return

        has_unchecked = any(leaf.checkState(0) != Qt.CheckState.Checked for leaf in leaves)
        has_checked = any(leaf.checkState(0) == Qt.CheckState.Checked for leaf in leaves)

        has_check_actions = False
        if has_unchecked:
            menu.addAction("Отметить выделенные", lambda: self.tree._set_leaves_checked(leaves, Qt.CheckState.Checked))
            has_check_actions = True
        if has_checked:
            menu.addAction("Снять отметку с выделенных", lambda: self.tree._set_leaves_checked(leaves, Qt.CheckState.Unchecked))
            has_check_actions = True

        if has_check_actions:
            menu.addSeparator()

        uncached = [l for l in leaves if self.get_leaf_key(l) not in self.tree._cached_chapters]
        cached = [l for l in leaves if self.get_leaf_key(l) in self.tree._cached_chapters]

        has_cache_actions = False
        if uncached and can_cache:
            action = menu.addAction("Сохранить выделенные в кэш", lambda: self.tree._save_leaves_to_cache(uncached))
            action.setEnabled(not self.tree._cache_save_workers)
            has_cache_actions = True
        if cached and can_delete:
            menu.addAction("Удалить выделенные из кэша", lambda: self.tree._delete_leaves_from_cache(cached, "Удалить выделенные главы"))
            has_cache_actions = True

        if has_cache_actions:
            menu.addSeparator()

        menu.addAction("Развернуть все", self.tree.expandAll)
        menu.addAction("Свернуть все", self.tree.collapseAll)

    def adjust_selection_for_context_menu(self, position: QPoint) -> None:
        """Нормализует выделение элементов перед показом контекстного меню."""
        item = self.tree.itemAt(position)
        selected_items = self.tree.selectedItems()

        if item is not None and len(selected_items) >= 2 and item in selected_items:
            pass
        elif item is not None:
            self.tree.clearSelection()
            item.setSelected(True)
            self.tree.setCurrentItem(item)
        else:
            self.tree.clearSelection()

    def show_context_menu(self, position: QPoint) -> None:
        """Показывает контекстное меню для дерева глав."""
        if not self.has_loaded_novel() or self.is_empty_state_visible():
            return

        item = self.tree.itemAt(position)
        if item is None and self.is_tree_empty():
            return

        self.adjust_selection_for_context_menu(position)

        menu = self.create_context_menu(position)
        if menu.isEmpty() or not menu.actions():
            menu.deleteLater()
            return

        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        try:
            viewport = self.tree.viewport()
            global_pos = (
                viewport.mapToGlobal(position) if viewport is not None else self.tree.mapToGlobal(position)
            )
            pad = getattr(menu, "SHADOW_PADDING", 0)
            menu.exec(global_pos - QPoint(pad, pad))
        finally:
            menu.deleteLater()
