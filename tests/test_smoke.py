"""Smoke tests for Module 1."""

import pytest

pytest.importorskip("PySide6")


def test_imports() -> None:
    from pds.core.pdfium_lock import PDFIUM_LOCK
    from pds.workers import Worker, WorkerSignals, ProgressReporter
    from pds.ui.main_window import MainWindow
    import main

    assert PDFIUM_LOCK is not None
    assert Worker is not None
    assert WorkerSignals is not None
    assert ProgressReporter is not None
    assert MainWindow is not None
    assert main.main is not None


def test_pdfium_lock_exists() -> None:
    from pds.core.pdfium_lock import PDFIUM_LOCK

    assert hasattr(PDFIUM_LOCK, "acquire")
    assert hasattr(PDFIUM_LOCK, "release")


def test_worker_cancel_flag() -> None:
    from pds.workers import ProgressReporter, WorkerSignals

    signals = WorkerSignals()
    reporter = ProgressReporter(signals)
    assert reporter.is_cancelled() is False
    reporter._cancel()
    assert reporter.is_cancelled() is True
