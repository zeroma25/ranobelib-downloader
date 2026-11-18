"""
Фоновый рабочий поток для скачивания глав и сборки книг.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

from PyQt6.QtCore import QThread, pyqtSignal

from ...api import OperationCancelledError, RanobeLibAPI
from ...branches import normalize_chapter_selections
from ...cache import ChapterCache
from ...creators import CREATORS
from ...download_service import DownloadRequest, DownloadService
from ...events import CompositeEventSink, StatusEvent
from ...img import CoverSource, ImageHandler
from ...novel_service import get_novel_display_name
from ...parser import RanobeLibParser
from ...settings import settings
from ..event_sink import QtEventSink
from .log_pipeline import DownloadLogSink, DownloadLogSummary

logger = logging.getLogger(__name__)


class DownloadWorker(QThread):
    """Рабочий поток для скачивания глав и создания книг."""

    progress_update = pyqtSignal(str)
    chapter_download = pyqtSignal(int, int)
    image_progress = pyqtSignal(int, int)
    time_update = pyqtSignal(float, float)
    format_progress = pyqtSignal(str, int, int)
    warning_event = pyqtSignal(str, bool)
    status_event = pyqtSignal(str, str, object)
    network_wait_event = pyqtSignal(object)
    format_failed = pyqtSignal(str, str)
    download_finished = pyqtSignal(list)
    error = pyqtSignal(str)
    log_record = pyqtSignal(object)
    log_summary_ready = pyqtSignal(object)

    def __init__(
        self,
        novel_info: Dict[str, Any],
        selected_chapters: List[Dict[str, Any]],
        selected_formats: List[str],
        api: RanobeLibAPI,
        parser: RanobeLibParser,
        image_handler: ImageHandler,
        save_dir: str,
        options: Dict[str, Any],
        cache: ChapterCache,
        all_chapters: Optional[List[Dict[str, Any]]] = None,
        *,
        cover_source: Optional[CoverSource] = None,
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
        self.cover_source = cover_source
        self.is_cancelled = False
        self.has_errors = False
        self.is_cache_only = False
        self.created_files: List[str] = []
        self.format_errors: Dict[str, str] = {}
        self.completed_formats: Tuple[str, ...] = ()
        self.log_summary: Optional[DownloadLogSummary] = None
        self._service_returned = False

    def cancel(self) -> None:
        """Сигнал потоку на остановку."""
        if self._service_returned or self.log_summary is not None:
            return
        if not self.is_cancelled:
            self.is_cancelled = True
            self.api.cancel_pending_requests()

    def run(self) -> None:
        """Запуск процесса скачивания и создания книг через DownloadService."""
        log_sink = DownloadLogSink(
            self.log_record.emit, total=len(self.selected_chapters), formats=self.selected_formats,
        )
        should_emit_finish = True
        result = None
        fatal_error = ""
        try:
            if self.is_cancelled:
                return
            chapters_list = normalize_chapter_selections(self.selected_chapters)
            log_sink.configure(len(chapters_list), self.selected_formats)
            log_sink.emit(StatusEvent(
                operation_id="gui_start", code="download.started",
                context={
                    "novel_title": get_novel_display_name(self.novel_info), "total": len(chapters_list),
                    "formats": tuple(dict.fromkeys(self.selected_formats)),
                },
            ))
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
                    cover_source=self.cover_source,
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

            sink = CompositeEventSink([log_sink, QtEventSink(self)])
            result = service.execute(
                request,
                event_sink=sink,
            )
            self._service_returned = True
            self.created_files = list(result.created_files)
            self.format_errors = dict(result.format_errors)
            self.completed_formats = tuple(result.completed_formats)
            self.is_cancelled = result.cancelled
            if result.format_errors:
                self.has_errors = True

        except OperationCancelledError:
            self.is_cancelled = True
        except Exception as e:
            should_emit_finish = False
            self.has_errors = True
            fatal_error = str(e)
        finally:
            self._service_returned = True
            try:
                self.api.close_thread_session()
            except Exception as exc:
                logger.exception("Не удалось закрыть сетевую сессию загрузки")
                if not fatal_error:
                    fatal_error = str(exc)
                should_emit_finish = False
                self.has_errors = True
            self.log_summary = log_sink.finish(
                result=result, cancelled=self.is_cancelled, fatal_error=fatal_error,
            )
            if result is None:
                self.created_files = list(self.log_summary.created_files)
                self.format_errors = dict(self.log_summary.format_errors)
                self.completed_formats = self.log_summary.completed_formats
            self.log_summary_ready.emit(self.log_summary)
            if should_emit_finish:
                self.download_finished.emit(self.created_files)
            elif not self.is_cancelled:
                self.error.emit(fatal_error)
