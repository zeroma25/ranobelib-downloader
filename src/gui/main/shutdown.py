"""
Контроллер штатного закрытия главного окна.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, List, Optional

from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtWidgets import QApplication

from ..theme import get_theme_manager
from ..thread_state import is_thread_started

logger = logging.getLogger(__name__)

PHASE_RUNNING = "running"
PHASE_WAITING = "waiting"
PHASE_FINALIZED = "finalized"

_TICK_MS = 50
_SOFT_DEADLINE_S = 3.0
_HARD_DEADLINE_S = 15.0


def _safe_attr(obj: Any, name: str, default: Any = None) -> Any:
    """Чтение атрибута без падения на удалённом QObject."""
    if obj is None:
        return default
    try:
        return getattr(obj, name, default)
    except RuntimeError:
        return default


class ShutdownController(QObject):
    """Фазы закрытия и наблюдение за завершением фоновых задач."""

    def __init__(self, window: Any):
        parent = window if isinstance(window, QObject) else None
        try:
            super().__init__(parent)
        except (TypeError, RuntimeError):
            super().__init__(None)
        self.window = window
        self._phase = PHASE_RUNNING
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._finalize_scheduled = False
        self._torn_down = False
        self._started_at = 0.0
        self._soft_warned = False
        self._hard_warned = False

    @property
    def phase(self) -> str:
        """Текущая фаза закрытия."""
        return self._phase

    def handle_close_event(self, event: Any) -> None:
        """Обработка ``closeEvent`` главного окна."""
        if self._phase == PHASE_FINALIZED:
            event.accept()
            return
        if self._phase == PHASE_WAITING:
            event.ignore()
            return

        self._phase = PHASE_WAITING
        self._started_at = time.monotonic()

        self._mark_shutdown()
        self._request_cancellation()

        if self.pending_tasks():
            self._hide_window()
            self._timer.start()
        else:
            self._schedule_finalize()
        event.ignore()

    def pending_tasks(self) -> List[Any]:
        """Начатые задачи, ожидающие остановки или GUI-cleanup."""
        tasks: List[Any] = []

        novel_worker = _safe_attr(self.window, "novel_info_worker")
        if novel_worker is not None:
            tasks.append(novel_worker)

        auth_manager = _safe_attr(self.window, "auth_manager")
        getter = _safe_attr(auth_manager, "pending_tasks")
        if callable(getter):
            try:
                tasks.extend(getter())
            except Exception:
                logger.error("Не удалось получить задачи авторизации", exc_info=True)

        chapters_widget = _safe_attr(self.window, "chapters_widget")
        getter = _safe_attr(chapters_widget, "pending_cache_workers")
        if callable(getter):
            try:
                tasks.extend(getter())
            except Exception:
                logger.error("Не удалось получить задачи кэша", exc_info=True)

        getter = _safe_attr(chapters_widget, "pending_cover_workers")
        if callable(getter):
            try:
                tasks.extend(getter())
            except Exception:
                logger.error("Не удалось получить загрузчики обложек", exc_info=True)

        for dialog in self.preview_dialogs():
            getter = _safe_attr(dialog, "pending_loader")
            if not callable(getter):
                continue
            try:
                loader = getter()
            except Exception:
                logger.error("Не удалось получить загрузчик предпросмотра", exc_info=True)
                continue
            if loader is not None:
                tasks.append(loader)

        for dialog in self.download_dialogs():
            getter = _safe_attr(dialog, "pending_worker")
            if not callable(getter):
                continue
            try:
                worker = getter()
            except Exception:
                logger.error("Не удалось получить поток скачивания", exc_info=True)
                continue
            if worker is not None:
                tasks.append(worker)

        return [task for task in tasks if is_thread_started(task)]

    def preview_dialogs(self) -> List[Any]:
        """Все принадлежащие окну предпросмотры, включая скрытые."""
        getter = _safe_attr(self.window, "preview_dialogs")
        if not callable(getter):
            return []
        try:
            return list(getter())
        except Exception:
            logger.error("Не удалось получить список предпросмотров", exc_info=True)
            return []

    def download_dialogs(self) -> List[Any]:
        """Скачивания, принадлежащие окну, независимо от видимости."""
        getter = _safe_attr(self.window, "download_dialogs")
        if not callable(getter):
            return []
        try:
            return list(getter())
        except Exception:
            logger.error("Не удалось получить список скачиваний", exc_info=True)
            return []

    def _mark_shutdown(self) -> None:
        try:
            self.window._close_requested = True
        except (AttributeError, RuntimeError):
            logger.error("Не удалось установить флаг закрытия окна", exc_info=True)

        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(False)

        for name in ("auth_manager", "chapters_widget"):
            owner = _safe_attr(self.window, name)
            request = _safe_attr(owner, "request_shutdown")
            if callable(request):
                self._run_step(f"request_shutdown ({name})", request)

    def _request_cancellation(self) -> None:
        api = _safe_attr(self.window, "api")
        self._run_named("api.cancel_pending_requests", _safe_attr(api, "cancel_pending_requests"))

        novel_loader = _safe_attr(self.window, "novel_loader")
        self._run_named(
            "novel_loader.cancel_novel_loading",
            _safe_attr(novel_loader, "cancel_novel_loading"),
        )

        chapters_widget = _safe_attr(self.window, "chapters_widget")
        self._run_named(
            "chapters_widget.request_cancel_cache_workers",
            _safe_attr(chapters_widget, "request_cancel_cache_workers"),
        )

        for dialog in self.preview_dialogs():
            self._run_named("preview.request_shutdown", _safe_attr(dialog, "request_shutdown"))

        for dialog in self.download_dialogs():
            self._run_named("download.request_shutdown", _safe_attr(dialog, "request_shutdown"))

    def _tick(self) -> None:
        pending = self.pending_tasks()
        if not pending:
            self._schedule_finalize()
            return

        elapsed = time.monotonic() - self._started_at
        if elapsed >= _SOFT_DEADLINE_S and not self._soft_warned:
            self._soft_warned = True
            self._log_pending(logging.WARNING, "Ожидание завершения фоновых задач", pending)
        if elapsed >= _HARD_DEADLINE_S and not self._hard_warned:
            self._hard_warned = True
            self._log_pending(logging.ERROR, "Длительное ожидание завершения фоновых задач", pending)

    def _log_pending(self, level: int, title: str, pending: List[Any]) -> None:
        details = []
        for task in pending:
            try:
                state = "running" if task.isRunning() else "waiting-cleanup"
            except (AttributeError, RuntimeError):
                state = "unknown"
            details.append(f"{type(task).__name__}({state})")
        logger.log(level, "%s: %s", title, ", ".join(details) or "нет данных")

    def _schedule_finalize(self) -> None:
        if self._finalize_scheduled or self._phase == PHASE_FINALIZED:
            return
        self._finalize_scheduled = True
        QTimer.singleShot(0, self._finalize)

    def _finalize(self) -> None:
        self._finalize_scheduled = False
        if self._phase == PHASE_FINALIZED:
            return

        pending = self.pending_tasks()
        if pending:
            self._hide_window()
            if not self._timer.isActive():
                self._timer.start()
            return

        self._timer.stop()
        self._teardown()
        self._phase = PHASE_FINALIZED
        self._close_window()
        QTimer.singleShot(0, self._quit_application)

    def _teardown(self) -> None:
        if self._torn_down:
            return
        self._torn_down = True
        self._timer.stop()

        self._run_step("отписка от сигнала темы", self._disconnect_theme)

        chapters_widget = _safe_attr(self.window, "chapters_widget")
        settings_widget = _safe_attr(chapters_widget, "settings_widget")
        self._run_named(
            "flush_pending_settings",
            _safe_attr(settings_widget, "flush_pending_settings"),
        )

        self._run_named("save_settings", _safe_attr(self.window, "_save_settings"))
        self._run_step("закрытие предпросмотров", self._close_previews)
        self._run_step("закрытие скачиваний", self._close_downloads)

        cache = _safe_attr(self.window, "cache")
        self._run_named("cache.close", _safe_attr(cache, "close"))

    def _disconnect_theme(self) -> None:
        handler = _safe_attr(self.window, "_on_theme_changed")
        try:
            get_theme_manager().theme_changed.disconnect(handler)
        except (RuntimeError, TypeError):
            pass

    def _close_previews(self) -> None:
        for dialog in self.preview_dialogs():
            finish = _safe_attr(dialog, "finish_shutdown")
            if callable(finish):
                self._run_named("preview.finish_shutdown", finish)
            else:
                self._run_named("preview.close", _safe_attr(dialog, "close"))

    def _close_downloads(self) -> None:
        for dialog in self.download_dialogs():
            self._run_named("download.finish_shutdown", _safe_attr(dialog, "finish_shutdown"))

    def _close_window(self) -> None:
        try:
            self.window.close()
        except (AttributeError, RuntimeError):
            logger.debug("Окно уже недоступно при финальном закрытии", exc_info=True)

    @staticmethod
    def _quit_application() -> None:
        """Явный выход: скрытое окно не вызывает lastWindowClosed."""
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _hide_window(self) -> None:
        try:
            self.window.hide()
        except (AttributeError, RuntimeError):
            logger.debug("Не удалось скрыть главное окно", exc_info=True)

    def _run_step(self, title: str, action: Callable[[], Any]) -> None:
        try:
            action()
        except Exception:
            logger.error("Сбой шага закрытия: %s", title, exc_info=True)

    def _run_named(self, title: str, action: Optional[Callable[[], Any]]) -> None:
        if callable(action):
            self._run_step(title, action)
