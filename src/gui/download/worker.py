"""
Фоновый рабочий поток для скачивания глав и сборки книг.
"""

from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QThread, pyqtSignal

from ...api import OperationCancelledError, RanobeLibAPI
from ...branches import normalize_chapter_selections
from ...cache import ChapterCache
from ...creators import CREATORS
from ...download_service import DownloadRequest, DownloadService
from ...img import ImageHandler
from ...parser import RanobeLibParser
from ...settings import settings
from ..event_sink import QtEventSink


class DownloadWorker(QThread):
    """Рабочий поток для скачивания глав и создания книг."""

    progress_update = pyqtSignal(str)
    chapter_download = pyqtSignal(int, int)
    image_progress = pyqtSignal(int, int)
    time_update = pyqtSignal(float, float)
    format_progress = pyqtSignal(str, int, int)
    warning_event = pyqtSignal(str, bool)
    status_event = pyqtSignal(str, str, object)
    format_failed = pyqtSignal(str, str)
    download_finished = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(
        self,
        novel_info: Dict[str, Any],
        selected_chapters: List[Dict[str, Any]],
        selected_formats: List[str],
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        save_dir: str,
        options: Dict[str, bool],
        cache: ChapterCache,
        all_chapters: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        super().__init__()
        self.cache = cache
        self.novel_info = novel_info
        self.selected_chapters = selected_chapters
        self.selected_formats = selected_formats
        self.api = api
        self.parser = parser
        self.image_handler = image_handler
        self.save_dir = save_dir
        self.overrides = options
        self.all_chapters = all_chapters
        self.is_cancelled = False
        self.has_errors = False
        self.is_cache_only = False
        self.created_files: List[str] = []
        self.format_errors: Dict[str, str] = {}
        self.completed_formats: Tuple[str, ...] = ()

    def cancel(self) -> None:
        """Сигнал потоку на остановку."""
        if not self.is_cancelled:
            self.progress_update.emit("Отмена процесса...")
            self.is_cancelled = True
            self.api.cancel_pending_requests()

    def run(self) -> None:
        """Запуск процесса скачивания и создания книг через DownloadService."""
        if self.is_cancelled:
            self.api.close_thread_session()
            self.download_finished.emit(self.created_files)
            return

        should_emit_finish = True
        try:
            chapters_list = normalize_chapter_selections(self.selected_chapters)
            download_options = settings.snapshot(**self.overrides)
            all_chs = (
                self.all_chapters
                if self.all_chapters is not None
                else chapters_list
            )

            if self.selected_formats:
                request = DownloadRequest.for_formats(
                    novel_info=self.novel_info,
                    chapters=chapters_list,
                    format_ids=self.selected_formats,
                    options=download_options,
                    save_dir=self.save_dir,
                    all_chapters=all_chs,
                )
            else:
                request = DownloadRequest.for_cache(
                    novel_info=self.novel_info,
                    chapters=chapters_list,
                    options=download_options,
                    save_dir=self.save_dir,
                    all_chapters=all_chs,
                )

            self.is_cache_only = request.cache_only

            service = DownloadService(
                self.api,
                self.parser,
                self.image_handler,
                self.cache,
                CREATORS,
            )

            sink = QtEventSink(self)
            result = service.execute(
                request,
                event_sink=sink,
            )
            self.created_files = list(result.created_files)
            self.format_errors = dict(result.format_errors)
            self.completed_formats = tuple(result.completed_formats)
            if result.cancelled:
                self.is_cancelled = True
            elif result.format_errors:
                self.has_errors = True

        except OperationCancelledError:
            self.is_cancelled = True
        except Exception as e:
            should_emit_finish = False
            self.has_errors = True
            if not self.is_cancelled:
                self.error.emit(str(e))
        finally:
            self.api.close_thread_session()
            if should_emit_finish:
                self.download_finished.emit(self.created_files)
