"""
Shim-модуль для обратной совместимости на период декомпозиции.
Все компоненты перенесены в src/gui/download/.
"""

import os
import time

from ..download_service import DownloadService
from .download import (
    DownloadDialog,
    DownloadWorker,
    FileResult,
    LogViewer,
    PipelineStep,
    StepController,
    StepState,
    StepWidget,
    format_duration,
    format_file_size,
)
from .widgets import ElidedLabel

__all__ = [
    "DownloadDialog",
    "DownloadService",
    "DownloadWorker",
    "ElidedLabel",
    "FileResult",
    "LogViewer",
    "PipelineStep",
    "StepController",
    "StepState",
    "StepWidget",
    "format_duration",
    "format_file_size",
    "os",
    "time",
]