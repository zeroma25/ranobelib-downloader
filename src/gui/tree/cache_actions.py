"""
Управление действиями локального кэша для дерева глав (сохранение, удаление, фоновые воркеры).
"""

import logging
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from PyQt6.QtCore import QObject, QSignalBlocker, QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import QTreeWidgetItem

from ...creators import CREATORS
from ...download_service import DownloadService
from ...parser import RanobeLibParser
from ...img import ImageHandler
from ...settings import DownloadOptions, settings
from ..chapter_delegate import BRANCH_ID_ROLE, TRANSLATION_KEY_ROLE
from ..utils import ask_confirmation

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


def _get_confirmation_fn() -> Any:
    """Возвращает функцию подтверждения с поддержкой monkeypatch в src.gui.chapter_tree."""
    mod = sys.modules.get("src.gui.chapter_tree")
    if mod and hasattr(mod, "ask_confirmation"):
        return getattr(mod, "ask_confirmation")
    return ask_confirmation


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


class ChapterCacheController:
    """Контроллер операций сохранения и удаления глав в кэше."""

    def __init__(self, tree: Any) -> None:
        self.tree = tree
        self._cache_save_workers: Set[CacheSaveWorker] = set()

    def cancel_cache_workers(self, timeout_ms: int = 2000) -> None:
        """Отменяет все активные фоновые операции кэширования и ожидает их завершения."""
        for worker in list(self._cache_save_workers):
            worker.cancel()
            worker.wait(timeout_ms)
        self._cache_save_workers.clear()

    def is_cache_enabled(self) -> bool:
        """Проверяет, включена ли опция использования локального кэша."""
        if self.tree.settings_widget is not None and hasattr(self.tree.settings_widget, "option_checkboxes"):
            chk = self.tree.settings_widget.option_checkboxes.get("cache_chapters")
            if chk is not None:
                return chk.isChecked()
        return bool(settings.get("cache_chapters"))

    def enable_cache_setting(self) -> None:
        """Включает опцию использования локального кэша в настройках и UI."""
        if self.tree.settings_widget is not None and hasattr(self.tree.settings_widget, "option_checkboxes"):
            chk = self.tree.settings_widget.option_checkboxes.get("cache_chapters")
            if chk is not None:
                chk.setChecked(True)
                return
        settings.update("cache_chapters", True)
        settings.save()

    def get_save_directory(self) -> str:
        """Возвращает каталог сохранения."""
        if self.tree.settings_widget is not None and hasattr(self.tree.settings_widget, "get_save_directory"):
            return self.tree.settings_widget.get_save_directory()
        return str(settings.get("save_directory") or "downloads")

    def get_download_options(self) -> Dict[str, bool]:
        """Возвращает словарь опций для сохранения глав."""
        if self.tree.settings_widget is not None and hasattr(self.tree.settings_widget, "get_options"):
            opts = dict(self.tree.settings_widget.get_options())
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

    def save_leaves_to_cache(self, leaves: Sequence[QTreeWidgetItem]) -> None:
        """Сохраняет переданные листовые главы в кэш через DownloadService в фоновом потоке."""
        if not leaves or not self.tree.novel_info or not self.tree.api:
            return

        if not self.is_cache_enabled():
            confirmed = _get_confirmation_fn()(
                self.tree.window(),
                "Использовать локальный кэш",
                "Опция «Использовать локальный кэш» отключена. Включить её для сохранения в кэш?",
                default_no=True,
            )
            if not confirmed:
                return
            self.enable_cache_setting()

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

        save_dir = self.get_save_directory()
        options = self.get_download_options()

        # Динамическая проверка мока DownloadDialog для совместимости с тестами
        mod = sys.modules.get("src.gui.chapter_tree")
        tree_dialog = getattr(mod, "DownloadDialog", None) if mod else None
        active_dialog = tree_dialog if (tree_dialog is not None and tree_dialog is not _DownloadDialogStub) else DownloadDialog

        if active_dialog is not _DownloadDialogStub:
            dialog = active_dialog(
                novel_info=self.tree.novel_info,
                selected_chapters=save_chapters_payload,
                selected_formats=[],
                api=self.tree.api,
                parser=self.tree.parser,
                image_handler=self.tree.image_handler,
                save_dir=save_dir,
                options=options,
                cache=self.tree.cache,
                all_chapters=self.tree.chapters_data,
                parent=self.tree.window(),
            )
            if hasattr(dialog, "exec"):
                dialog.exec()
            self.tree.refresh_cached_chapters()
            return

        service = DownloadService(
            self.tree.api,
            self.tree.parser if self.tree.parser is not None else RanobeLibParser(),
            self.tree.image_handler if self.tree.image_handler is not None else ImageHandler(),
            self.tree.cache,
            CREATORS,
        )

        download_options = settings.snapshot(**options)

        worker = CacheSaveWorker(
            service=service,
            novel_info=self.tree.novel_info,
            chapters_payload=save_chapters_payload,
            options=download_options,
            save_dir=save_dir,
            all_chapters=self.tree.chapters_data,
            parent=None,
        )

        statusbar = getattr(self.tree.window(), "statusbar", None)
        if statusbar is None and hasattr(self.tree.window(), "statusBar"):
            try:
                statusbar = self.tree.window().statusBar()
            except Exception:
                statusbar = None

        total_to_save = len(save_chapters_payload)
        if statusbar is not None:
            statusbar.showMessage(f"Сохранение глав в кэш: 0/{total_to_save}...")

        def _on_progress(current: int, total: int) -> None:
            if statusbar is not None:
                statusbar.showMessage(f"Сохранение глав в кэш: {current}/{total}...")

        def _on_result_ready(result: Any) -> None:
            self.tree.refresh_cached_chapters()
            if statusbar is not None:
                if getattr(result, "cancelled", False):
                    statusbar.showMessage("Сохранение в кэш отменено", 3000)
                else:
                    statusbar.showMessage("✅ Главы успешно сохранены в кэш", 4000)

        def _on_error(err_msg: str) -> None:
            self.tree.refresh_cached_chapters()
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

    def delete_leaves_from_cache(
        self, leaves: Sequence[QTreeWidgetItem], action_title: str
    ) -> None:
        """Удаляет указанные главы из кэша после подтверждения пользователем."""
        if not leaves or not self.tree.novel_info:
            return

        novel_id = str(self.tree.novel_info.get("id", ""))
        if not novel_id:
            return

        count = len(leaves)
        if count == 1:
            ch_data = leaves[0].data(0, Qt.ItemDataRole.UserRole)
            ch_title = self.tree._get_chapter_title(ch_data) if ch_data else leaves[0].text(0)
            message = f"Удалить из кэша «{ch_title}»?"
        else:
            chapters_word = _pluralize_chapters_deletion(count)
            message = f"Удалить из кэша {chapters_word}?"

        if not _get_confirmation_fn()(self.tree.window(), action_title, message, default_no=True):
            return

        keys_to_delete: List[Tuple[str, str, str]] = []
        for leaf in leaves:
            key = self.tree._get_leaf_key(leaf)
            if key:
                keys_to_delete.append(key)

        self.tree.cache.delete_chapters(novel_id, keys_to_delete)
        self.tree.refresh_cached_chapters()

    def set_leaves_checked(
        self, leaves: Sequence[QTreeWidgetItem], state: Qt.CheckState
    ) -> None:
        """Устанавливает состояние выбора для списка листовых элементов."""
        with QSignalBlocker(self.tree):
            for leaf in leaves:
                leaf.setCheckState(0, state)
                t_key = leaf.data(0, TRANSLATION_KEY_ROLE)
                if t_key:
                    self.tree.chapters_state[t_key] = state
                    for row in self.tree._compact_rows_by_translation_key.get(t_key, ()):
                        self.tree._sync_marker_states_for_row(row)
        self.tree._update_stats()
