"""Reusable QThreadPool worker with progress, result, error and cancel."""

from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Signal, Slot


class WorkerSignals(QObject):
    """Signals emitted by a Worker. Created on the GUI thread."""

    started = Signal()
    progress = Signal(int, str)
    result = Signal(object)
    error = Signal(str)
    finished = Signal()
    cancelled = Signal()


class CancelledError(Exception):
    """Raised internally when the caller requests cancellation."""


class ProgressReporter:
    """Passed to the worker callable for progress and cancellation."""

    def __init__(self, signals: WorkerSignals) -> None:
        self._signals = signals
        self._cancelled = False

    def report(self, percent: int, message: str = "") -> None:
        percent = max(0, min(100, int(percent)))
        self._signals.progress.emit(percent, message)

    def is_cancelled(self) -> bool:
        return self._cancelled

    def check_cancelled(self) -> None:
        if self._cancelled:
            raise CancelledError()

    def _cancel(self) -> None:
        self._cancelled = True


class Worker(QRunnable):
    """A reusable runnable that runs ``fn(reporter)`` off the UI thread."""

    def __init__(self, fn: Callable[[ProgressReporter], Any]) -> None:
        super().__init__()
        self._fn = fn
        self.signals = WorkerSignals()
        self._reporter = ProgressReporter(self.signals)
        self.setAutoDelete(True)

    def cancel(self) -> None:
        self._reporter._cancel()

    @Slot()
    def run(self) -> None:
        try:
            self.signals.started.emit()
            result = self._fn(self._reporter)
        except CancelledError:
            self.signals.cancelled.emit()
        except Exception:
            self.signals.error.emit(traceback.format_exc())
        else:
            self.signals.result.emit(result)
        finally:
            self.signals.finished.emit()
