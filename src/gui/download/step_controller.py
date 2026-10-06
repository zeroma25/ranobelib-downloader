"""
Контроллер переходов состояний шагов пайплайна загрузки.
"""

import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional

from .steps import FileResult, PipelineStep, StepState


class StepController:
    """Контроллер состояний шагов пайплайна загрузки."""

    def __init__(
        self,
        steps: Dict[str, PipelineStep],
        selected_formats: Optional[List[str]] = None,
        on_step_updated: Optional[Callable[[str, PipelineStep], None]] = None,
    ) -> None:
        self.steps = steps
        self.selected_formats = list(selected_formats or [])
        self.on_step_updated = on_step_updated

    def _notify(self, key: str) -> None:
        if self.on_step_updated and key in self.steps:
            self.on_step_updated(key, self.steps[key])

    def start_step(self, key: str) -> bool:
        """Перевод шага в состояние RUNNING."""
        if key not in self.steps:
            return False
        step = self.steps[key]
        if step.state in (
            StepState.COMPLETED,
            StepState.FAILED,
            StepState.CANCELLED,
            StepState.SKIPPED,
            StepState.RUNNING,
        ):
            return False

        step.state = StepState.RUNNING
        step.started_at = time.monotonic()
        self._notify(key)
        return True

    def finish_step(
        self,
        key: str,
        state: StepState,
        error: Optional[str] = None,
        file_result: Optional[FileResult] = None,
    ) -> bool:
        """Перевод шага в терминальное состояние (COMPLETED, FAILED, CANCELLED, SKIPPED)."""
        if key not in self.steps:
            return False
        step = self.steps[key]
        if step.state in (
            StepState.COMPLETED,
            StepState.FAILED,
            StepState.CANCELLED,
            StepState.SKIPPED,
        ):
            if file_result is not None:
                step.file_result = file_result
                self._notify(key)
            return False

        step.state = state
        step.finished_at = time.monotonic()
        if step.started_at is None:
            step.started_at = step.finished_at
        step.error = error
        step.file_result = file_result
        self._notify(key)
        return True

    def handle_status_event(self, code: str, message: str, context: Any) -> None:
        """Обработка структурированного события статуса."""
        ctx = context if isinstance(context, (dict, Mapping)) else {}

        if code in ("chapters.preparing", "cache.preparing"):
            self.finish_step("prepare", StepState.COMPLETED)
            self.start_step("chapters")

        elif code == "images.compressing":
            self.finish_step("chapters", StepState.COMPLETED)
            if "images" in self.steps:
                self.start_step("images")

        elif code == "images.compressed":
            if "images" in self.steps:
                self.finish_step("images", StepState.COMPLETED)

        elif code == "images.skipped":
            if "images" in self.steps:
                self.finish_step("images", StepState.SKIPPED)

        elif code == "format.creating":
            fmt = str(ctx.get("format", ""))
            if "images" in self.steps:
                if self.steps["images"].state == StepState.RUNNING:
                    self.finish_step("images", StepState.COMPLETED)
                elif self.steps["images"].state == StepState.PENDING:
                    self.finish_step("images", StepState.SKIPPED)
            if "chapters" in self.steps and self.steps["chapters"].state == StepState.RUNNING:
                self.finish_step("chapters", StepState.COMPLETED)

            fmt_key = f"format:{fmt}"
            if fmt_key in self.steps:
                self.start_step(fmt_key)

        elif code == "format.created":
            fmt = str(ctx.get("format", ""))
            filename = str(ctx.get("filename", ""))
            fmt_key = f"format:{fmt}"

            size_bytes = None
            if filename and os.path.exists(filename):
                try:
                    size_bytes = os.path.getsize(filename)
                except OSError:
                    size_bytes = None

            file_res = FileResult(format_id=fmt, path=filename, size_bytes=size_bytes)
            if fmt_key in self.steps:
                self.finish_step(fmt_key, StepState.COMPLETED, file_result=file_res)

    def handle_format_failed(self, format_name: str, error: str) -> None:
        """Обработка ошибки создания конкретного формата."""
        fmt_key = f"format:{format_name}"
        if fmt_key in self.steps:
            self.finish_step(fmt_key, StepState.FAILED, error=error)

    def handle_chapter_download(self, current: int, total: int) -> None:
        """Обновление шагов при скачивании глав."""
        if "prepare" in self.steps and self.steps["prepare"].state in (
            StepState.PENDING,
            StepState.RUNNING,
        ):
            self.finish_step("prepare", StepState.COMPLETED)

        if "chapters" in self.steps:
            if self.steps["chapters"].state != StepState.RUNNING:
                self.start_step("chapters")

            if total > 0 and current >= total:
                self.finish_step("chapters", StepState.COMPLETED)

    def handle_image_progress(self, current: int, total: int) -> None:
        """Обновление шагов при обработке изображений."""
        if "prepare" in self.steps and self.steps["prepare"].state in (
            StepState.PENDING,
            StepState.RUNNING,
        ):
            self.finish_step("prepare", StepState.COMPLETED)
        if "chapters" in self.steps and self.steps["chapters"].state in (
            StepState.PENDING,
            StepState.RUNNING,
        ):
            self.finish_step("chapters", StepState.COMPLETED)

        if "images" in self.steps:
            if self.steps["images"].state != StepState.RUNNING:
                self.start_step("images")

            if total > 0 and current >= total:
                self.finish_step("images", StepState.COMPLETED)

    def handle_download_finished(
        self,
        created_files: List[str],
        is_cancelled: bool = False,
        format_errors: Optional[Dict[str, str]] = None,
    ) -> None:
        """Обработка завершения загрузки: перевод оставшихся шагов в терминальные состояния."""
        errors = format_errors or {}

        if is_cancelled:
            for key, step in list(self.steps.items()):
                if step.state == StepState.RUNNING:
                    self.finish_step(key, StepState.CANCELLED)
                elif step.state == StepState.PENDING:
                    self.finish_step(key, StepState.SKIPPED)
        else:
            if "prepare" in self.steps and self.steps["prepare"].state not in (
                StepState.COMPLETED,
                StepState.FAILED,
            ):
                self.finish_step("prepare", StepState.COMPLETED)
            if "chapters" in self.steps and self.steps["chapters"].state not in (
                StepState.COMPLETED,
                StepState.FAILED,
            ):
                self.finish_step("chapters", StepState.COMPLETED)
            if "images" in self.steps and self.steps["images"].state not in (
                StepState.COMPLETED,
                StepState.FAILED,
                StepState.SKIPPED,
            ):
                self.finish_step("images", StepState.COMPLETED)

            for fmt in self.selected_formats:
                fmt_key = f"format:{fmt}"
                if fmt_key in self.steps:
                    step = self.steps[fmt_key]
                    if fmt in errors and step.state != StepState.FAILED:
                        self.finish_step(fmt_key, StepState.FAILED, error=errors[fmt])
                    elif step.state != StepState.COMPLETED and step.state != StepState.FAILED:
                        matched_path = None
                        for path in created_files:
                            ext = os.path.splitext(path)[1].lstrip(".").upper()
                            if ext == fmt.upper():
                                matched_path = path
                                break

                        if matched_path:
                            size_bytes = None
                            if os.path.exists(matched_path):
                                try:
                                    size_bytes = os.path.getsize(matched_path)
                                except OSError:
                                    size_bytes = None

                            self.finish_step(
                                fmt_key,
                                StepState.COMPLETED,
                                file_result=FileResult(
                                    format_id=fmt,
                                    path=matched_path,
                                    size_bytes=size_bytes,
                                ),
                            )
                        else:
                            err_msg = errors.get(fmt, "Файл не был создан")
                            self.finish_step(fmt_key, StepState.FAILED, error=err_msg)

    def handle_error(self, error_message: str) -> None:
        """Перевод выполняющихся шагов в FAILED, а ожидающих в SKIPPED при фатальной ошибке."""
        for key, step in list(self.steps.items()):
            if step.state == StepState.RUNNING:
                self.finish_step(key, StepState.FAILED, error=error_message)
            elif step.state == StepState.PENDING:
                self.finish_step(key, StepState.SKIPPED)
