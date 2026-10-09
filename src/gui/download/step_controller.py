"""
Контроллер переходов состояний шагов пайплайна загрузки.
"""

import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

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

    def _build_file_result(
        self, format_id: str, paths: Sequence[str]
    ) -> Optional[FileResult]:
        """Создает FileResult с суммарным размером файлов."""
        unique_paths = []
        seen = set()
        for p in paths:
            if p and p not in seen:
                seen.add(p)
                unique_paths.append(p)
        if not unique_paths:
            return None
        total_size: Optional[int] = 0
        for p in unique_paths:
            if os.path.exists(p):
                try:
                    sz = os.path.getsize(p)
                    if total_size is not None:
                        total_size += sz
                except OSError:
                    total_size = None
            else:
                total_size = None
        return FileResult(
            format_id=format_id,
            paths=tuple(unique_paths),
            size_bytes=total_size,
        )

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
        if file_result is not None or step.file_result is None:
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

        elif code == "file.created":
            fmt = str(ctx.get("format", ""))
            filename = str(ctx.get("filename", ""))
            fmt_key = f"format:{fmt}"
            if fmt_key in self.steps and filename:
                step = self.steps[fmt_key]
                existing_paths = list(step.file_result.paths) if step.file_result else []
                if filename not in existing_paths:
                    existing_paths.append(filename)
                step.file_result = self._build_file_result(fmt, existing_paths)
                if step.state == StepState.PENDING:
                    self.start_step(fmt_key)
                else:
                    self._notify(fmt_key)

        elif code == "format.created":
            fmt = str(ctx.get("format", ""))
            filename = str(ctx.get("filename", ""))
            raw_paths = ctx.get("paths")
            fmt_key = f"format:{fmt}"
            if fmt_key in self.steps:
                step = self.steps[fmt_key]
                existing_paths = list(step.file_result.paths) if step.file_result else []
                if isinstance(raw_paths, (list, tuple)):
                    for p in raw_paths:
                        if p and str(p) not in existing_paths:
                            existing_paths.append(str(p))
                elif filename and filename not in existing_paths:
                    existing_paths.append(filename)
                file_res = self._build_file_result(fmt, existing_paths)
                if step.state != StepState.FAILED:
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
        completed_formats: Sequence[str] = (),
    ) -> None:
        """Обработка завершения загрузки: перевод оставшихся шагов в терминальные состояния."""
        errors = format_errors or {}
        completed_fmts_set = set(completed_formats)

        if is_cancelled:
            for key in ("prepare", "chapters", "images"):
                if key in self.steps:
                    st = self.steps[key]
                    if st.state == StepState.RUNNING:
                        self.finish_step(key, StepState.CANCELLED)
                    elif st.state == StepState.PENDING:
                        self.finish_step(key, StepState.SKIPPED)
        else:
            for key in ("prepare", "chapters", "images"):
                if key in self.steps:
                    st = self.steps[key]
                    if st.state not in (
                        StepState.COMPLETED,
                        StepState.FAILED,
                        StepState.SKIPPED,
                    ):
                        self.finish_step(key, StepState.COMPLETED)

        for fmt in self.selected_formats:
            fmt_key = f"format:{fmt}"
            if fmt_key not in self.steps:
                continue
            step = self.steps[fmt_key]

            fmt_files: List[str] = []
            for path in created_files:
                ext = os.path.splitext(path)[1].lstrip(".").upper()
                if ext == fmt.upper() and path not in fmt_files:
                    fmt_files.append(path)

            file_res = self._build_file_result(fmt, fmt_files) if fmt_files else None

            was_started = (
                step.state in (
                    StepState.RUNNING,
                    StepState.COMPLETED,
                    StepState.FAILED,
                    StepState.CANCELLED,
                )
                or bool(step.file_result and step.file_result.paths)
            )

            if fmt in errors:
                final_state = StepState.FAILED
                final_error = errors[fmt]
            elif is_cancelled:
                if fmt in completed_fmts_set and fmt_files:
                    final_state = StepState.COMPLETED
                    final_error = None
                elif fmt_files or was_started:
                    final_state = StepState.CANCELLED
                    final_error = None
                else:
                    final_state = StepState.SKIPPED
                    final_error = None
            else:
                if fmt_files:
                    final_state = StepState.COMPLETED
                    final_error = None
                else:
                    final_state = StepState.FAILED
                    final_error = errors.get(fmt, "Файл не был создан")

            now = time.monotonic()
            if step.started_at is None:
                step.started_at = now
            if step.finished_at is None:
                step.finished_at = now

            step.state = final_state
            step.error = final_error
            step.file_result = file_res
            self._notify(fmt_key)

    def handle_error(self, error_message: str) -> None:
        """Перевод выполняющихся шагов в FAILED, а ожидающих в SKIPPED при фатальной ошибке."""
        for key, step in list(self.steps.items()):
            if step.state == StepState.RUNNING:
                self.finish_step(key, StepState.FAILED, error=error_message)
            elif step.state == StepState.PENDING:
                self.finish_step(key, StepState.SKIPPED)
