"""
Управление действиями локального кэша для дерева глав (сохранение, удаление, фоновые воркеры).
"""

import logging
from copy import copy
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from PyQt6.QtCore import QObject, QSignalBlocker, QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QProgressBar, QPushButton, QSizePolicy, QTreeWidgetItem, QWidget

from ...api import OperationCancelledError, ScopedAPI
from ...creators import CREATORS
from ...download_service import DownloadResult, DownloadService
from ...parser import RanobeLibParser
from ...img import ImageHandler
from ...settings import DownloadOptions, settings
from ..delegate import BRANCH_ID_ROLE, TRANSLATION_KEY_ROLE
from ..thread_state import is_thread_started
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
        self._service_returned = False

    def cancel(self) -> None:
        """Отмена фоновой операции."""
        if not self._service_returned:
            self.service.api.cancel_pending_requests()

    def run(self) -> None:
        result = None
        error_message = None
        try:
            def _on_chapter_progress(current: int, total: int, *args: Any) -> None:
                self.progress.emit(current, total)

            if self.service.api.cancellation_event.is_set() is True:
                result = DownloadResult(cancelled=True)
            else:
                result = self.service.execute_cache_only(
                    novel_info=self.novel_info,
                    chapters=self.chapters_payload,
                    options=self.options,
                    save_dir=self.save_dir,
                    all_chapters=self.all_chapters,
                    on_chapter_progress=_on_chapter_progress,
                )
        except OperationCancelledError:
            result = DownloadResult(cancelled=True)
        except Exception as exc:
            logger.error("Ошибка сохранения глав в кэш: %s", exc, exc_info=True)
            error_message = str(exc)
        finally:
            self._service_returned = True
            try:
                self.service.api.close_thread_session()
            except Exception as exc:
                logger.error("Не удалось закрыть сетевую сессию кэширования", exc_info=True)
                if error_message is None:
                    error_message = str(exc)

        if error_message is not None:
            self.error.emit(error_message)
        else:
            self.result_ready.emit(result)


class ChapterCacheController:
    """Контроллер операций сохранения и удаления глав в кэше."""

    def __init__(self, tree: Any) -> None:
        self.tree = tree
        self._cache_save_workers: Set[CacheSaveWorker] = set()
        self._shutdown = False

    def request_shutdown(self) -> None:
        """Запрещает новые операции кэша; вызывается до скрытия окна."""
        self._shutdown = True

    def is_shutting_down(self) -> bool:
        """Признак выполненного решения о закрытии."""
        return self._shutdown

    def request_cancel_cache_workers(self) -> None:
        """Кооперативная отмена всех воркеров кэша без ожидания."""
        for worker in list(self._cache_save_workers):
            try:
                worker.cancel()
            except Exception:
                logger.error("Ошибка отмены воркера кэша", exc_info=True)

    def pending_cache_workers(self) -> List[CacheSaveWorker]:
        """Начатые воркеры кэша до их GUI-cleanup."""
        return [
            worker
            for worker in list(self._cache_save_workers)
            if is_thread_started(worker)
        ]

    def cancel_cache_workers(self, timeout_ms: int = 2000) -> None:
        """Отменяет все активные фоновые операции кэширования и ожидает их завершения."""
        workers = list(self._cache_save_workers)
        for worker in workers:
            try:
                worker.cancel()
            except Exception:
                logger.error("Ошибка отмены воркера кэша", exc_info=True)
        for worker in workers:
            try:
                worker.wait(timeout_ms)
            except Exception:
                logger.error("Ошибка ожидания воркера кэша", exc_info=True)
        self._cache_save_workers.difference_update(
            worker for worker in workers if not is_thread_started(worker)
        )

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
        if self._shutdown or self._cache_save_workers:
            return
        if not leaves or not self.tree.novel_info or not self.tree.api:
            return

        if not self.is_cache_enabled():
            confirmed = ask_confirmation(
                self.tree.window(),
                "Использовать локальный кэш",
                "Опция «Использовать локальный кэш» отключена. Включить её для сохранения в кэш?",
                default_no=True,
            )
            if self._shutdown or self._cache_save_workers:
                return
            if not confirmed:
                return
            self.enable_cache_setting()

        if self._shutdown or self._cache_save_workers:
            return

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
        download_options = settings.snapshot(**options)
        scoped_api = ScopedAPI(self.tree.api)
        scoped_images = (
            copy(self.tree.image_handler)
            if self.tree.image_handler is not None
            else ImageHandler(scoped_api, self.tree.cache)
        )
        scoped_images.api = scoped_api
        scoped_images.options = download_options

        service = DownloadService(
            scoped_api,
            self.tree.parser if self.tree.parser is not None else RanobeLibParser(),
            scoped_images,
            self.tree.cache,
            CREATORS,
        )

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
        progress_widget = None
        progress_bar = None
        cancel_button = None
        cancel_requested = False
        outcome = None
        error_message = None
        if statusbar is not None:
            progress_widget = QWidget(statusbar)
            progress_widget.setObjectName("cacheSaveStatus")
            progress_widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            layout = QHBoxLayout(progress_widget)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            progress_bar = QProgressBar(progress_widget)
            progress_bar.setObjectName("cacheSaveProgress")
            progress_bar.setAccessibleName("Сохранение глав в кэш")
            progress_bar.setRange(0, total_to_save)
            progress_bar.setValue(0)
            progress_bar.setFormat("Кэш: %v/%m")
            cancel_button = QPushButton("Отменить", progress_widget)
            cancel_button.setObjectName("cacheSaveCancelButton")
            cancel_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            cancel_button.setAccessibleName("Отменить сохранение в кэш")
            cancel_button.setToolTip("Остановить кэширование, сохранив полученные данные")
            progress_bar.ensurePolished()
            cancel_button.ensurePolished()
            control_height = max(
                statusbar.fontMetrics().height(),
                progress_bar.fontMetrics().height(),
                cancel_button.fontMetrics().height(),
            )
            progress_bar.setFixedSize(180, control_height)
            cancel_button.setFixedHeight(control_height)
            layout.addWidget(progress_bar)
            layout.addWidget(cancel_button)
            statusbar.addPermanentWidget(progress_widget)

        def _on_cancel() -> None:
            nonlocal cancel_requested
            if cancel_requested or outcome is not None or error_message is not None or worker._service_returned:
                return
            cancel_requested = True
            if cancel_button is not None:
                cancel_button.setText("Отмена...")
                cancel_button.setEnabled(False)
            if progress_bar is not None:
                progress_bar.setFormat("Отмена... (%v/%m)")
            worker.cancel()

        def _on_progress(current: int, total: int) -> None:
            if self._shutdown or cancel_requested or outcome is not None or error_message is not None:
                return
            if progress_bar is not None:
                progress_bar.setRange(0, total)
                progress_bar.setValue(current)

        def _on_result_ready(result: Any) -> None:
            nonlocal outcome
            outcome = result
            if not self._shutdown and cancel_button is not None:
                cancel_button.setEnabled(False)

        def _on_error(err_msg: str) -> None:
            nonlocal error_message
            error_message = err_msg
            if not self._shutdown and cancel_button is not None:
                cancel_button.setEnabled(False)

        def _on_worker_finished() -> None:
            self._cache_save_workers.discard(worker)
            if progress_widget is not None:
                statusbar.removeWidget(progress_widget)
                progress_widget.deleteLater()
            worker.deleteLater()
            if self._shutdown:
                return
            self.tree.refresh_cached_chapters()
            if statusbar is not None:
                if error_message is not None:
                    statusbar.showMessage(f"Ошибка сохранения в кэш: {error_message}", 5000)
                elif outcome is not None and getattr(outcome, "cancelled", False):
                    statusbar.showMessage("Сохранение в кэш отменено", 3000)
                elif outcome is not None:
                    statusbar.showMessage("Главы успешно сохранены в кэш", 4000)

        if cancel_button is not None:
            cancel_button.clicked.connect(_on_cancel)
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
        if self._shutdown:
            return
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

        if not ask_confirmation(self.tree.window(), action_title, message, default_no=True):
            return
        if self._shutdown:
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
