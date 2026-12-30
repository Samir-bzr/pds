"""Rotating file logger in %APPDATA%\\PDS\\pds.log.  No Qt imports."""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path


def _log_dir() -> Path:
    base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
    if not base:
        base = str(Path.home())
    d = Path(base) / "PDS"
    d.mkdir(parents=True, exist_ok=True)
    return d


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure the root PDS logger.  Idempotent."""
    log_file = _log_dir() / "pds.log"
    logger = logging.getLogger("pds")
    logger.setLevel(level)
    if not logger.handlers:
        handler = RotatingFileHandler(
            log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
            )
        )
        logger.addHandler(handler)
        # Also echo warnings to stderr for the console build.
        stream = logging.StreamHandler()
        stream.setLevel(logging.WARNING)
        logger.addHandler(stream)
    return logger


def log_path() -> Path:
    return _log_dir() / "pds.log"
