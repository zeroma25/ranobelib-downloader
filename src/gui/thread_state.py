"""
Состояние фоновых задач Qt, важное для закрытия приложения.
"""

from typing import Any


def is_thread_started(thread: Any) -> bool:
    """Задача начата и ещё не освобождена владельцем."""
    if thread is None:
        return False
    try:
        return bool(thread.isRunning() or thread.isFinished())
    except (AttributeError, RuntimeError):
        return False
