"""
Поток и контроллер загрузки информации о новелле.
"""

import base64
import logging
import threading
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from ...api import OperationCancelledError, RanobeLibAPI
from ...cache import ChapterCache
from ...novel_service import (
    LicensedContentError,
    NoChaptersError,
    NovelLoadError,
    NovelNotFoundError,
    NovelService,
    get_novel_display_name,
    get_novel_title_parts,
)
from ...parser import RanobeLibParser
from ..chapters.model import PreparedChapters, prepare_chapters
from ..utils import set_widget_property, show_error_message

if TYPE_CHECKING:
    from .window import MainWindow

logger = logging.getLogger(__name__)


def _safe_get(obj: Any, attr: str, default: Any = None) -> Any:
    """Безопасное получение атрибута из объекта без падения на QObject RuntimeError."""
    if obj is None:
        return default
    obj_dict = getattr(obj, "__dict__", None)
    if isinstance(obj_dict, dict) and attr in obj_dict:
        return obj_dict[attr]
    try:
        return getattr(obj, attr, default)
    except RuntimeError:
        return default


class NovelInfoWorker(QThread):
    """Рабочий поток для загрузки информации о новелле"""

    info_loaded = pyqtSignal(dict, object, object)
    error = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(
        self,
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        slug: str,
        is_authenticated: bool,
        thumb_cache: dict,
        novel_service: Optional[NovelService] = None,
        cancel_event: Optional[threading.Event] = None,
        cache: Optional[ChapterCache] = None,
    ):
        super().__init__()
        self.api = api
        self.parser = parser
        self.slug = slug
        self.is_authenticated = is_authenticated
        self.thumb_cache = thumb_cache
        self.novel_service = novel_service if novel_service is not None else NovelService(api)
        self.cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self.cache = cache
        self.prepared_chapters: Optional[PreparedChapters] = None

    def cancel(self) -> None:
        """Идемпотентный запрос отмены операции."""
        self.cancel_event.set()

    def is_cancelled(self) -> bool:
        """Проверка, была ли запрошена отмена операции."""
        return self.cancel_event.is_set()

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise OperationCancelledError("Операция отменена")

    def run(self):
        try:
            self._check_cancelled()
            try:
                load_result = self.novel_service.load(self.slug, cancel_event=self.cancel_event)
            except NovelNotFoundError:
                if not self.is_authenticated:
                    raise ValueError(
                        "Ошибка загрузки. Возможно, ссылка некорректна или требуется авторизация."
                    )
                raise ValueError("Ошибка загрузки. Возможно, ссылка некорректна.")
            except LicensedContentError:
                raise ValueError(
                    "Доступ ограничен по требованию Правообладателя или РКН"
                )
            except NoChaptersError:
                raise ValueError("Не удалось загрузить список глав")
            except NovelLoadError as e:
                raise ValueError(f"Ошибка загрузки данных новеллы: {e}")

            self._check_cancelled()

            novel_info = dict(load_result.novel_info)
            chapters_data = list(load_result.chapters)

            thumb_b64 = None
            cover_dict = novel_info.get("cover", {}) or {}
            cover_url = cover_dict.get("default") or cover_dict.get("thumbnail")
            if cover_url:
                thumb_b64 = self.thumb_cache.get(cover_url)
                if thumb_b64 is None:
                    self._check_cancelled()
                    try:
                        response = self.api.session.get(cover_url, timeout=10)
                        self._check_cancelled()
                        response.raise_for_status()
                        self._check_cancelled()
                        thumb_b64 = base64.b64encode(response.content).decode("ascii")
                    except OperationCancelledError:
                        raise
                    except Exception as e:
                        logger.warning("Не удалось загрузить миниатюру обложки: %s", e)

            self._check_cancelled()
            self.prepared_chapters = prepare_chapters(novel_info, chapters_data)
            self._check_cancelled()
            novel_id = str(novel_info.get("id", ""))
            if self.cache is not None:
                self.prepared_chapters.cached_chapters = set()
            if self.cache is not None and chapters_data and novel_id:
                self.cache.save_novel_info(novel_id, get_novel_display_name(novel_info))
                self._check_cancelled()
                try:
                    self.prepared_chapters.cached_chapters = self.cache.get_cached_chapters(novel_id)
                except Exception:
                    self.prepared_chapters.cached_chapters = set()
                self._check_cancelled()
            self.info_loaded.emit(novel_info, chapters_data, thumb_b64)
        except OperationCancelledError:
            self.cancelled.emit()
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self.api.close_thread_session()


class NovelLoaderController:
    """Контроллер загрузки новеллы: запуск, отмена и обработка результатов."""

    def __init__(self, window: "MainWindow"):
        self.window = window
        self._population_worker: Optional[Any] = None
        self._finished_worker: Optional[Any] = None
        self._failed_url_snapshot: Optional[str] = None

    def cancel_novel_loading(self) -> None:
        """Запрос отмены загрузки информации о новелле."""
        worker = _safe_get(self.window, "novel_info_worker")
        if worker is not None:
            shutting_down = bool(_safe_get(self.window, "_close_requested", False))
            if self._population_worker is worker:
                self._population_worker = None
                chapters_widget = _safe_get(self.window, "chapters_widget")
                if chapters_widget:
                    chapters_widget.cancel_population()
                if not shutting_down:
                    self._failed_url_snapshot = None
                    self._clear_novel("Новелла не загружена", state="placeholder")
                    self.on_novel_info_cancelled(worker=worker)
                worker.cancel()
                self._finish_loading_if_ready(worker)
                return
            if worker.is_cancelled():
                self._finish_loading_if_ready(worker)
                return
            if not shutting_down:
                url_input = _safe_get(self.window, "url_input")
                if url_input:
                    url_input.set_state("cancelling")
                statusbar = _safe_get(self.window, "statusbar")
                if statusbar:
                    statusbar.showMessage("Отмена загрузки...")
                chapters_widget = _safe_get(self.window, "chapters_widget")
                if chapters_widget and hasattr(chapters_widget, "set_start_page_busy"):
                    chapters_widget.set_start_page_busy(True)
                if _safe_get(self.window, "novel_info") is None:
                    novel_title_label = _safe_get(self.window, "novel_title_label")
                    if novel_title_label:
                        novel_title_label.setText("Отмена загрузки...")
                        set_widget_property(novel_title_label, "state", "")
                    if chapters_widget:
                        chapters_widget.show_cancelling("Отмена загрузки...")
            worker.cancel()

    def load_novel(self) -> None:
        """Запуск процесса загрузки информации о новелле по URL из поля ввода."""
        if _safe_get(self.window, "_close_requested", False):
            return
        if _safe_get(self.window, "novel_info_worker") is not None:
            statusbar = _safe_get(self.window, "statusbar")
            if statusbar:
                statusbar.showMessage("Загрузка уже выполняется...", 3000)
            return
        if not self.window.auth_manager.ensure_api_ready():
            return

        url_input = _safe_get(self.window, "url_input")
        url = url_input.text().strip() if url_input else ""
        if not url:
            show_error_message(self.window, "Ошибка", "Введите URL новеллы")
            return

        api = _safe_get(self.window, "api")
        slug = api.extract_slug_from_url(url) if api else None
        if not slug:
            show_error_message(self.window, "Ошибка", "Неверный формат ссылки на новеллу")
            return

        self._failed_url_snapshot = url

        if url_input:
            url_input.set_state("loading")
        statusbar = _safe_get(self.window, "statusbar")
        if statusbar:
            statusbar.showMessage("Загрузка информации о новелле...")

        chapters_widget = _safe_get(self.window, "chapters_widget")
        if chapters_widget and hasattr(chapters_widget, "set_start_page_busy"):
            chapters_widget.set_start_page_busy(True)

        has_open_novel = bool(_safe_get(self.window, "novel_info") is not None)
        if not has_open_novel:
            novel_title_label = _safe_get(self.window, "novel_title_label")
            if novel_title_label:
                novel_title_label.setText("Загрузка новеллы...")
                set_widget_property(novel_title_label, "state", "")
            novel_subtitle_label = _safe_get(self.window, "novel_subtitle_label")
            if novel_subtitle_label:
                novel_subtitle_label.setText("")
                novel_subtitle_label.setVisible(False)
            info_button = _safe_get(self.window, "info_button")
            if info_button:
                info_button.setVisible(False)
            if chapters_widget:
                chapters_widget.show_loading("Загружаем список глав...")

        if chapters_widget and hasattr(chapters_widget, "settings_widget"):
            chapters_widget.settings_widget.download_button.setEnabled(False)
            if (
                hasattr(chapters_widget.settings_widget, "summary_label")
                and chapters_widget.settings_widget.summary_label
            ):
                summary = chapters_widget.settings_widget.summary_label
                summary.setText("Загрузка новеллы...")
                summary.setProperty("state", "idle")
                summary.style().unpolish(summary)
                summary.style().polish(summary)

        auth_manager = _safe_get(self.window, "auth_manager")
        is_authenticated = auth_manager.is_authenticated() if auth_manager else False
        cover_cache = _safe_get(self.window, "_cover_thumb_cache")
        if cover_cache is None:
            cover_cache = {}
            if hasattr(self.window, "__dict__"):
                self.window.__dict__["_cover_thumb_cache"] = cover_cache

        worker = NovelInfoWorker(
            api,
            _safe_get(self.window, "parser"),
            slug,
            is_authenticated,
            cover_cache,
            cache=_safe_get(chapters_widget, "cache"),
        )
        self._finished_worker = None
        self.window.novel_info_worker = worker
        recent_novels_menu = _safe_get(self.window, "_recent_novels_menu")
        if recent_novels_menu:
            recent_novels_menu.set_loading(True)

        worker.info_loaded.connect(
            lambda info, chs, thumb, w=worker: self.window._on_novel_info_loaded(
                info, chs, thumb, worker=w
            )
        )
        worker.error.connect(
            lambda err, w=worker: self.window._on_novel_info_error(err, worker=w)
        )
        worker.cancelled.connect(
            lambda w=worker: self.window._on_novel_info_cancelled(worker=w)
        )
        worker.finished.connect(
            lambda w=worker: self.window._on_novel_info_worker_finished(worker=w)
        )
        worker.start()

    def on_novel_info_cancelled(self, worker: Optional[Any] = None) -> None:
        """Обработчик отмены загрузки информации о новелле."""
        current_worker = _safe_get(self.window, "novel_info_worker")
        if worker is not None and worker is not current_worker:
            return
        if _safe_get(self.window, "_close_requested", False):
            return
        self._failed_url_snapshot = None
        statusbar = _safe_get(self.window, "statusbar")
        if statusbar:
            statusbar.showMessage("Загрузка отменена", 3000)

    def on_novel_info_worker_finished(self, worker: Optional[Any] = None) -> None:
        """Очистка состояния после завершения потока загрузки новеллы."""
        current_worker = _safe_get(self.window, "novel_info_worker")
        if worker is not None and worker is not current_worker:
            return
        self._finished_worker = current_worker
        if _safe_get(self.window, "_close_requested", False):
            self._population_worker = None
            chapters_widget = _safe_get(self.window, "chapters_widget")
            if chapters_widget:
                chapters_widget.cancel_population()
        self._finish_loading_if_ready(current_worker)

    def _finish_loading_if_ready(self, worker: Optional[Any]) -> None:
        """Завершает операцию, когда поток остановлен, а наполнение интерфейса завершено или отменено."""
        if worker is not _safe_get(self.window, "novel_info_worker"):
            return
        if self._finished_worker is not worker or self._population_worker is not None:
            return
        self._finished_worker = None
        self.window.novel_info_worker = None
        if _safe_get(self.window, "_close_requested", False):
            self.window.close()
            return
        url_input = _safe_get(self.window, "url_input")
        if url_input:
            url_input.set_state("idle")
        recent_novels_menu = _safe_get(self.window, "_recent_novels_menu")
        if recent_novels_menu:
            recent_novels_menu.set_loading(False)
        chapters_widget = _safe_get(self.window, "chapters_widget")
        if chapters_widget and hasattr(chapters_widget, "set_start_page_busy"):
            chapters_widget.set_start_page_busy(False)

        novel_info = _safe_get(self.window, "novel_info")
        chapters_data = _safe_get(self.window, "chapters_data")
        has_open_novel = bool(novel_info is not None)
        has_downloadable_chapters = bool(novel_info and chapters_data)

        if has_open_novel:
            novel_title_label = _safe_get(self.window, "novel_title_label")
            if novel_title_label and novel_title_label.text() in ("Загрузка новеллы...", "Отмена загрузки..."):
                main_title, _ = get_novel_title_parts(novel_info)
                novel_title_label.setText(main_title)
                set_widget_property(novel_title_label, "state", "")
        else:
            novel_title_label = _safe_get(self.window, "novel_title_label")
            if novel_title_label and novel_title_label.text() in ("Загрузка новеллы...", "Отмена загрузки..."):
                novel_title_label.setText("Новелла не загружена")
                set_widget_property(novel_title_label, "state", "placeholder")
            chapters_widget = _safe_get(self.window, "chapters_widget")
            if chapters_widget and hasattr(chapters_widget, "show_prompt"):
                start_page = getattr(chapters_widget, "start_page", None)
                if start_page and getattr(start_page, "state", "") in ("cancelling", "loading"):
                    chapters_widget.show_prompt()

        chapters_widget = _safe_get(self.window, "chapters_widget")
        if chapters_widget:
            if hasattr(chapters_widget, "_update_download_summary"):
                chapters_widget._update_download_summary()
            elif hasattr(chapters_widget, "settings_widget"):
                chapters_widget.settings_widget.download_button.setEnabled(has_downloadable_chapters)

    def on_novel_info_loaded(
        self,
        novel_info: Dict[str, Any],
        chapters_data: List[Dict[str, Any]],
        thumb_b64: Optional[str],
        worker: Optional[Any] = None,
    ) -> None:
        """Обработчик успешной загрузки информации о новелле."""
        if _safe_get(self.window, "_close_requested", False):
            return
        current_worker = _safe_get(self.window, "novel_info_worker")
        if worker is not None and (
            worker is not current_worker or worker.is_cancelled()
        ):
            return
        if (
            current_worker is not None
            and current_worker.is_cancelled()
        ):
            return

        self.window.novel_info = novel_info
        self.window.chapters_data = chapters_data

        main_title, sub_title = get_novel_title_parts(novel_info)

        cover_dict = novel_info.get("cover", {}) or {}
        cover_url = cover_dict.get("default") or cover_dict.get("thumbnail")

        cover_cache = _safe_get(self.window, "_cover_thumb_cache")
        max_cached = _safe_get(self.window, "_MAX_CACHED_THUMBS", 50)
        if cover_cache is not None and cover_url and thumb_b64 and cover_url not in cover_cache:
            cover_cache[cover_url] = thumb_b64
            while len(cover_cache) > max_cached:
                if hasattr(cover_cache, "popitem"):
                    cover_cache.popitem(last=False)
                else:
                    break

        if hasattr(self.window, "__dict__"):
            self.window.__dict__["_current_thumb_b64"] = thumb_b64
        else:
            self.window._current_thumb_b64 = thumb_b64

        novel_info_drawer = _safe_get(self.window, "novel_info_drawer")
        if novel_info_drawer and getattr(novel_info_drawer, "is_open", False):
            novel_info_drawer.set_novel_data(
                novel_info,
                chapters_data,
                thumb_b64,
            )

        novel_title_label = _safe_get(self.window, "novel_title_label")
        if novel_title_label:
            novel_title_label.setText(main_title)
            set_widget_property(novel_title_label, "state", "")

        novel_subtitle_label = _safe_get(self.window, "novel_subtitle_label")
        if novel_subtitle_label:
            if sub_title:
                novel_subtitle_label.setText(sub_title)
                novel_subtitle_label.setVisible(True)
            else:
                novel_subtitle_label.setText("")
                novel_subtitle_label.setVisible(False)

        info_button = _safe_get(self.window, "info_button")
        if info_button:
            info_button.setToolTip("Информация о новелле")
            info_button.setVisible(True)

        chapters_widget = _safe_get(self.window, "chapters_widget")
        source_worker = worker if worker is not None else current_worker
        if chapters_widget:
            api = _safe_get(self.window, "api")
            parser = _safe_get(self.window, "parser")
            image_handler = _safe_get(self.window, "image_handler")
            chapters_widget.set_api_components(api, parser, image_handler)
            if source_worker is not None:
                self._population_worker = source_worker
                chapters_widget.show_preparing("Подготавливаем список глав...")
                try:
                    chapters_widget.update_chapters(
                        novel_info, chapters_data,
                        prepared=_safe_get(source_worker, "prepared_chapters"),
                        incremental=True,
                        on_finished=lambda error, w=source_worker: self._on_population_finished(w, error),
                    )
                except Exception as exc:
                    logger.exception("Не удалось начать заполнение списка глав")
                    self._on_population_finished(source_worker, str(exc) or type(exc).__name__)
                return
            chapters_widget.update_chapters(novel_info, chapters_data)
            chapters_widget.show_working_page()

        self._failed_url_snapshot = None
        self._on_novel_ready(source_worker)

    def _on_population_finished(self, worker: Any, error: Optional[str]) -> None:
        if worker is not self._population_worker or worker is not _safe_get(self.window, "novel_info_worker"):
            return
        self._population_worker = None
        if not _safe_get(self.window, "_close_requested", False):
            if worker.is_cancelled():
                self._failed_url_snapshot = None
                self._clear_novel("Новелла не загружена", state="placeholder")
                self.on_novel_info_cancelled(worker=worker)
            elif error is not None:
                self.window.novel_info = None
                self.on_novel_info_error(error, worker=worker)
            else:
                self._failed_url_snapshot = None
                chapters_widget = _safe_get(self.window, "chapters_widget")
                if chapters_widget:
                    chapters_widget.show_working_page()
                self._on_novel_ready(worker)
            chapters_widget = _safe_get(self.window, "chapters_widget")
            if chapters_widget:
                chapters_widget.download_button.setEnabled(False)
        self._finish_loading_if_ready(worker)

    def _on_novel_ready(self, source_worker: Optional[Any]) -> None:
        novel_info = _safe_get(self.window, "novel_info")
        chapters_data = _safe_get(self.window, "chapters_data")

        statusbar = _safe_get(self.window, "statusbar")
        if statusbar:
            statusbar.showMessage("Информация о новелле загружена", 5000)

        recent_novels_menu = _safe_get(self.window, "_recent_novels_menu")
        if novel_info and chapters_data and recent_novels_menu:
            saved = recent_novels_menu.record_novel(
                novel_info, requested_slug=_safe_get(source_worker, "slug"),
            )
            if saved is False and statusbar:
                statusbar.showMessage(
                    "Новелла загружена, но историю не удалось сохранить между запусками.", 8000,
                )

    def on_novel_info_error(
        self,
        error_message: str,
        worker: Optional[Any] = None,
    ) -> None:
        """Обработчик ошибки при загрузке информации о новелле."""
        if _safe_get(self.window, "_close_requested", False):
            return
        current_worker = _safe_get(self.window, "novel_info_worker")
        if worker is not None and worker is not current_worker:
            return
        statusbar = _safe_get(self.window, "statusbar")
        if statusbar:
            statusbar.showMessage(f"Ошибка загрузки: {error_message}", 5000)

        has_open_novel = bool(_safe_get(self.window, "novel_info") is not None)
        if has_open_novel:
            novel_title_label = _safe_get(self.window, "novel_title_label")
            if novel_title_label and novel_title_label.text() in ("Загрузка новеллы...", "Отмена загрузки..."):
                main_title, _ = get_novel_title_parts(self.window.novel_info)
                novel_title_label.setText(main_title)
                set_widget_property(novel_title_label, "state", "")
            return

        self._clear_novel("Новелла не загружена", state="error")
        chapters_widget = _safe_get(self.window, "chapters_widget")
        if chapters_widget:
            chapters_widget.show_error(error_message, retry_url=self._failed_url_snapshot)

    def _clear_novel(self, message: str = "Новелла не загружена", state: str = "placeholder") -> None:
        """Очищает незавершённые данные новеллы и соответствующие элементы интерфейса."""
        if hasattr(self.window, "__dict__"):
            self.window.__dict__["_current_thumb_b64"] = None
        else:
            self.window._current_thumb_b64 = None

        novel_info_drawer = _safe_get(self.window, "novel_info_drawer")
        if novel_info_drawer and getattr(novel_info_drawer, "is_open", False):
            novel_info_drawer.close_drawer(animated=False)

        novel_title_label = _safe_get(self.window, "novel_title_label")
        if novel_title_label:
            novel_title_label.setText(message)
            set_widget_property(novel_title_label, "state", state)

        novel_subtitle_label = _safe_get(self.window, "novel_subtitle_label")
        if novel_subtitle_label:
            novel_subtitle_label.setText("")
            novel_subtitle_label.setVisible(False)

        info_button = _safe_get(self.window, "info_button")
        if info_button:
            info_button.setVisible(False)

        chapters_widget = _safe_get(self.window, "chapters_widget")
        if chapters_widget:
            chapters_widget.clear()

        self.window.novel_info = None
        self.window.chapters_data = []

    def retry_last_failed_load(self) -> None:
        """Повторяет последнюю неудачную попытку загрузки новеллы."""
        if _safe_get(self.window, "_close_requested", False):
            return
        if _safe_get(self.window, "novel_info_worker") is not None:
            return
        if self._population_worker is not None:
            return
        url_input = _safe_get(self.window, "url_input")
        if url_input is None or getattr(url_input, "state", "idle") != "idle":
            return
        if not self.window.auth_manager.ensure_api_ready():
            return
        if not self._failed_url_snapshot:
            return
        url_to_retry = self._failed_url_snapshot
        url_input.setText(url_to_retry)
        self.load_novel()
