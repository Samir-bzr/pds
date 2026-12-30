"""Shared PDFium lock.

PDFium is not thread-safe. Every pypdfium2 call must be guarded by this
single process-wide lock.
"""

import threading

PDFIUM_LOCK = threading.Lock()
