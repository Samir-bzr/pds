"""PDS entry point."""

from __future__ import annotations

import logging
import sys
import traceback

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from pds.core.logging_setup import setup_logging
from pds.ui.icons import app_icon
from pds.ui.main_window import MainWindow
from pds.ui.splash import show_splash


def main() -> int:
    log = setup_logging()
    sys.excepthook = _install_excepthook(log)

    app = QApplication(sys.argv)
    app.setOrganizationName("PDS")
    app.setApplicationName("PDS")
    app.setWindowIcon(app_icon())

    # Show splash before the main window appears.
    splash = show_splash()

    window = MainWindow()
    window.show()
    from PySide6.QtCore import QElapsedTimer
    _t = QElapsedTimer()
    _t.start()
    while _t.elapsed() < 1500:
        app.processEvents()
    splash.finish(window)

    # If a PDF path was passed on the command line, open it.
    if len(sys.argv) > 1:
        from pathlib import Path
        candidate = Path(sys.argv[1])
        if candidate.suffix.lower() == ".pdf" and candidate.exists():
            window._open_path(candidate)
        else:
            log.warning("Argument is not a PDF file: %s", candidate)

    return app.exec()


def _install_excepthook(log: logging.Logger):
    def hook(exc_type, exc_value, exc_tb):
        log.error(
            "Uncaught exception:\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        )
        sys.__excepthook__(exc_type, exc_value, exc_tb)
    return hook


if __name__ == "__main__":
    sys.exit(main())
