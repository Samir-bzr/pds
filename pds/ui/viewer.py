"""Single-page focused PDF viewer with rotation-aware search highlighting
and character-precise mouse selection."""

from __future__ import annotations

import io
import threading
from collections import OrderedDict

import pypdfium2 as pdfium
from PySide6.QtCore import QRectF, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from pds.core.document import PdfDocument
from pds.core.pdfium_lock import PDFIUM_LOCK
from pds.workers import Worker

CACHE_BUDGET_BYTES = 200 * 1024 * 1024
THUMB_SIZE = 96
MIN_ZOOM = 0.1
MAX_ZOOM = 8.0
PREFETCH_BEFORE = 3
PREFETCH_AFTER = 3
PREFETCH_THUMBS = 30
SEARCH_DEBOUNCE_MS = 120

OTHER_FILL = QColor(255, 235, 59, 210)
OTHER_EDGE = QColor(210, 170, 0, 255)
CURRENT_FILL = QColor(51, 144, 255, 210)
CURRENT_EDGE = QColor(25, 100, 210, 255)
SELECTION_FILL = QColor(51, 144, 255, 180)
SELECTION_EDGE = QColor(25, 100, 210, 255)


def _pil_to_qimage(pil_img) -> QImage:
    if pil_img.mode != "RGBA":
        pil_img = pil_img.convert("RGBA")
    data = pil_img.tobytes("raw", "RGBA")
    qimg = QImage(data, pil_img.width, pil_img.height, QImage.Format.Format_RGBA8888)
    return qimg.copy().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def _render_page_pil(pdf_bytes: bytes, page_index: int, scale: float):
    with PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
        try:
            page = pdf[page_index]
            try:
                bitmap = page.render(scale=scale)
                return bitmap.to_pil()
            finally:
                page.close()
        finally:
            pdf.close()


def _page_rotation(pdf_bytes: bytes, page_index: int) -> int:
    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
        except Exception:
            return 0
        try:
            page = pdf[page_index]
            try:
                return int(page.get_rotation()) % 360
            finally:
                page.close()
        finally:
            pdf.close()


def _page_mediabox(pdf_bytes: bytes, page_index: int) -> tuple[float, float]:
    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
        except Exception:
            return (0.0, 0.0)
        try:
            page = pdf[page_index]
            try:
                w = float(page.get_width())
                h = float(page.get_height())
                return (w, h)
            finally:
                page.close()
        finally:
            pdf.close()


def _charboxes_for_range(tp, char_index: int, char_count: int):
    rects = []
    end = min(char_index + char_count, tp.count_chars())
    for i in range(char_index, end):
        try:
            b = tp.get_charbox(i)
            rects.append((float(b[0]), float(b[1]), float(b[2]), float(b[3])))
        except Exception:
            continue
    return rects


def _rects_for_match(tp, char_index: int, char_count: int):
    rects = []
    try:
        count = tp.count_rects(char_index, char_count)
        for i in range(count):
            r = tp.get_rect(i, char_index, char_count)
            rects.append((float(r[0]), float(r[1]), float(r[2]), float(r[3])))
        if rects:
            return rects
    except Exception:
        pass
    return _charboxes_for_range(tp, char_index, char_count)


def _page_matches(pdf_bytes: bytes, page_index: int, query: str):
    needle = query.lower()
    if not needle:
        return []
    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
        except Exception:
            return []
        try:
            page = pdf[page_index]
            try:
                tp = page.get_textpage()
                try:
                    results = []
                    searcher = None
                    try:
                        searcher = tp.search(needle, match_case=False, match_whole_word=False)
                    except Exception:
                        searcher = None
                    if searcher is not None:
                        try:
                            while True:
                                nxt = searcher.get_next()
                                if nxt is None:
                                    break
                                ci, cc = int(nxt[0]), int(nxt[1])
                                rects = _rects_for_match(tp, ci, cc)
                                results.append((ci, cc, rects))
                        except Exception:
                            pass
                    text = tp.get_text_range() or ""
                    low = text.lower()
                    text_count = low.count(needle)
                    if results and len(results) >= text_count:
                        return results
                    manual = []
                    pos = 0
                    while True:
                        idx = low.find(needle, pos)
                        if idx < 0:
                            break
                        rects = _rects_for_match(tp, idx, len(needle))
                        manual.append((idx, len(needle), rects))
                        pos = idx + max(1, len(needle))
                    return manual or results
                finally:
                    tp.close()
            finally:
                page.close()
        except Exception:
            return []
        finally:
            pdf.close()


def _search_all_pages(pdf_bytes: bytes, query: str, page_count: int):
    needle = query.lower()
    if not needle:
        return []
    out = []
    for idx in range(page_count):
        for ci, cc, rects in _page_matches(pdf_bytes, idx, query):
            out.append((idx, ci, cc, rects))
    return out


def _char_at_point(pdf_bytes: bytes, page_index: int, page_x: float, page_y: float):
    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
        except Exception:
            return None
        try:
            page = pdf[page_index]
            try:
                tp = page.get_textpage()
                try:
                    total = tp.count_chars()
                    if total <= 0:
                        return None
                    best_idx = None
                    best_dist = float("inf")
                    limit = min(total, 30000)
                    for i in range(limit):
                        try:
                            b = tp.get_charbox(i)
                        except Exception:
                            continue
                        x0, y0, x1, y1 = float(b[0]), float(b[1]), float(b[2]), float(b[3])
                        if x0 <= page_x <= x1 and y0 <= page_y <= y1:
                            return i
                        cx = (x0 + x1) * 0.5
                        cy = (y0 + y1) * 0.5
                        d = (cx - page_x) ** 2 + (cy - page_y) ** 2
                        if d < best_dist:
                            best_dist = d
                            best_idx = i
                    return best_idx
                finally:
                    tp.close()
            finally:
                page.close()
        except Exception:
            return None
        finally:
            pdf.close()


def _get_charboxes(pdf_bytes: bytes, page_index: int, start: int, count: int):
    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
        except Exception:
            return []
        try:
            page = pdf[page_index]
            try:
                tp = page.get_textpage()
                try:
                    return _charboxes_for_range(tp, start, count)
                finally:
                    tp.close()
            finally:
                page.close()
        except Exception:
            return []
        finally:
            pdf.close()


def _get_text_range(pdf_bytes: bytes, page_index: int, start: int, count: int) -> str:
    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
        except Exception:
            return ""
        try:
            page = pdf[page_index]
            try:
                tp = page.get_textpage()
                try:
                    return tp.get_text_range(start, count) or ""
                finally:
                    tp.close()
            finally:
                page.close()
        except Exception:
            return ""
        finally:
            pdf.close()


class _ImageCache:
    def __init__(self, budget_bytes: int = CACHE_BUDGET_BYTES) -> None:
        self._budget = budget_bytes
        self._items = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    def _size_of(self, img: QImage) -> int:
        return img.width() * img.height() * 4

    def get(self, key):
        with self._lock:
            img = self._items.get(key)
            if img is None:
                return None
            self._items.move_to_end(key)
            return img

    def put(self, key, img):
        size = self._size_of(img)
        with self._lock:
            if key in self._items:
                self._bytes -= self._size_of(self._items[key])
                del self._items[key]
            self._items[key] = img
            self._bytes += size
            while self._bytes > self._budget and self._items:
                _, old = self._items.popitem(last=False)
                self._bytes -= self._size_of(old)

    def clear(self):
        with self._lock:
            self._items.clear()
            self._bytes = 0


def _transform_rect_for_rotation(rect: tuple[float, float, float, float],
                                  rotation: int,
                                  w_pt: float, h_pt: float) -> tuple[float, float, float, float]:
    """Transform a rect from unrotated PDF space into displayed PDF space.

    ``rect`` is (x0, y0, x1, y1) in unrotated page points (width w_pt, height h_pt).
    Returns (x0, y0, x1, y1) in displayed points (origin bottom-left).
    """
    x0, y0, x1, y1 = rect
    rot = rotation % 360
    if rot == 0:
        return (x0, y0, x1, y1)
    if rot == 90:
        # (x, y) -> (y, w - x) in displayed space
        # displayed width = h_pt, displayed height = w_pt
        return (y0, w_pt - x1, y1, w_pt - x0)
    if rot == 180:
        return (w_pt - x1, h_pt - y1, w_pt - x0, h_pt - y0)
    if rot == 270:
        # (x, y) -> (h - y, x)
        return (h_pt - y1, x0, h_pt - y0, x1)
    return (x0, y0, x1, y1)


class _PageView(QWidget):
    selection_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(1, 1)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._pixmap: QPixmap | None = None
        self._other_rects: list[tuple[float, float, float, float]] = []
        self._current_rects: list[tuple[float, float, float, float]] = []
        self._selection_rects: list[tuple[float, float, float, float]] = []
        self._page_size_pt: tuple[float, float] = (0.0, 0.0)
        self._page_rotation: int = 0
        self._raw_page_size: tuple[float, float] = (0.0, 0.0)  # unrotated w,h
        self._drag_active = False
        self._drag_start_char: int | None = None
        self._callback_char_at = None
        self._callback_boxes_for = None

    def set_page(self, pixmap: QPixmap, page_size_pt: tuple[float, float],
                 rotation: int = 0, raw_page_size: tuple[float, float] | None = None) -> None:
        self._pixmap = pixmap
        self._page_size_pt = page_size_pt
        self._page_rotation = rotation % 360
        if raw_page_size is None:
            raw_page_size = page_size_pt
        self._raw_page_size = raw_page_size
        self.setFixedSize(pixmap.size())
        self.update()

    def clear_page(self) -> None:
        self._pixmap = None
        self._other_rects = []
        self._current_rects = []
        self._selection_rects = []
        self._page_rotation = 0
        self.setMinimumSize(1, 1)
        self.update()

    def set_highlight_rects(self, other_rects, current_rects) -> None:
        self._other_rects = other_rects
        self._current_rects = current_rects
        self.update()

    def clear_highlights(self) -> None:
        self._other_rects = []
        self._current_rects = []
        self.update()

    def clear_selection(self) -> None:
        self._selection_rects = []
        self.update()

    def _rotate_rects(self, rects):
        w_pt, h_pt = self._raw_page_size
        if self._page_rotation == 0:
            return rects
        return [_transform_rect_for_rotation(r, self._page_rotation, w_pt, h_pt) for r in rects]

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        if self._pixmap is None:
            painter.end()
            return
        painter.drawPixmap(0, 0, self._pixmap)
        pw_pt, ph_pt = self._page_size_pt
        if pw_pt > 0 and ph_pt > 0:
            sx = self.width() / pw_pt
            sy = self.height() / ph_pt

            def _draw(rects, fill, edge, width=1.0):
                painter.setBrush(fill)
                painter.setPen(QPen(edge, width))
                for (x0, y0, x1, y1) in rects:
                    left = x0 * sx
                    right = x1 * sx
                    top = (ph_pt - y1) * sy
                    bottom = (ph_pt - y0) * sy
                    painter.drawRect(QRectF(left, top,
                                            max(1.0, right - left),
                                            max(1.0, bottom - top)))

            _draw(self._rotate_rects(self._other_rects), OTHER_FILL, OTHER_EDGE, 1.0)
            _draw(self._rotate_rects(self._current_rects), CURRENT_FILL, CURRENT_EDGE, 1.0)
            _draw(self._rotate_rects(self._selection_rects), SELECTION_FILL, SELECTION_EDGE, 1.0)
        painter.end()

    def _point_to_pdf(self, wx: float, wy: float):
        pw_pt, ph_pt = self._page_size_pt
        if pw_pt <= 0 or ph_pt <= 0:
            return None
        sx = self.width() / pw_pt
        sy = self.height() / ph_pt
        return (wx / sx, ph_pt - wy / sy)

    def _point_to_unrotated_pdf(self, wx: float, wy: float):
        """Convert widget px to unrotated PDF coords for pdfium charbox lookup."""
        pt = self._point_to_pdf(wx, wy)
        if pt is None:
            return None
        disp_x, disp_y = pt
        pw, ph = self._page_size_pt
        rot = self._page_rotation
        if rot == 0:
            return (disp_x, disp_y)
        if rot == 90:
            return (ph - disp_y, disp_x)
        if rot == 180:
            return (pw - disp_x, ph - disp_y)
        if rot == 270:
            return (disp_y, pw - disp_x)
        return (disp_x, disp_y)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.clear_selection()
        self._drag_active = False
        self._drag_start_char = None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        return

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_active = False
        self._drag_start_char = None


class PdfViewer(QWidget):
    page_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._doc: PdfDocument | None = None
        self._pdf_bytes: bytes | None = None
        self._scale: float = 1.0
        self._generation: int = 0
        self._cache = _ImageCache()
        self._pool = QThreadPool.globalInstance()
        self._in_flight_pages: set[int] = set()
        self._in_flight_thumbs: set[int] = set()
        self._pending_workers: list[Worker] = []
        self._thumb_items: list[QListWidgetItem] = []
        self._current_page: int = 0
        self._initial_fit_pending = False

        self._search_worker: Worker | None = None
        self._search_generation: int = 0
        self._search_query: str = ""
        self._matches: list[tuple[int, int, int, list[tuple[float, float, float, float]]]] = []
        self._current_match_index: int = -1

        self._build_ui()
        self._connect()

        self._page_view._callback_char_at = self._char_at
        self._page_view._callback_boxes_for = self._charboxes_for
        self._page_view.selection_changed.connect(self._on_selection_changed)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self._thumbs = QListWidget()
        self._thumbs.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self._thumbs.setIconSize(QSize(THUMB_SIZE, THUMB_SIZE))
        self._thumbs.setFixedWidth(170)
        root.addWidget(self._thumbs)

        center = QVBoxLayout()
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(0)

        self._nav_bar = QHBoxLayout()
        self._nav_bar.setContentsMargins(6, 6, 6, 6)
        self._nav_bar.addWidget(QLabel("Page:"))
        self._page_input = QLineEdit()
        self._page_input.setPlaceholderText("Go to page…")
        self._page_input.setFixedWidth(80)
        self._nav_bar.addWidget(self._page_input)
        self._go_btn = QPushButton("Go")
        self._nav_bar.addWidget(self._go_btn)
        self._nav_bar.addStretch()
        center.addLayout(self._nav_bar)

        self._toolbar = QToolBar()
        self._act_zoom_out = self._toolbar.addAction("Zoom -")
        self._act_zoom_in = self._toolbar.addAction("Zoom +")
        self._act_fit_width = self._toolbar.addAction("Fit Width")
        self._act_fit_page = self._toolbar.addAction("Fit Page")
        self._toolbar.addSeparator()
        self._zoom_label = QLabel("100%")
        self._toolbar.addWidget(self._zoom_label)
        center.addWidget(self._toolbar)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(False)
        self._scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._scroll.setStyleSheet("QScrollArea { background: #404040; }")
        self._page_view = _PageView()
        self._scroll.setWidget(self._page_view)
        center.addWidget(self._scroll, 1)

        self._footer = QHBoxLayout()
        self._footer.setContentsMargins(6, 6, 6, 6)
        self._footer_label = QLabel("0 / 0")
        self._footer.addWidget(self._footer_label)
        self._footer.addStretch()
        center.addLayout(self._footer)

        root.addLayout(center, 1)

        right = QWidget()
        right.setFixedWidth(260)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(6, 6, 6, 6)
        rv.setSpacing(6)

        rv.addWidget(QLabel("Search in document"))
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Type to search…")
        rv.addWidget(self._search_input)

        nav = QHBoxLayout()
        self._prev_btn = QPushButton("◀ Prev")
        self._next_btn = QPushButton("Next ▶")
        nav.addWidget(self._prev_btn)
        nav.addWidget(self._next_btn)
        rv.addLayout(nav)

        self._match_label = QLabel("No search yet")
        self._match_label.setStyleSheet("color: #444;")
        self._match_label.setWordWrap(True)
        rv.addWidget(self._match_label)

        rv.addStretch(1)
        root.addWidget(right)

    def _connect(self) -> None:
        self._act_zoom_in.triggered.connect(lambda: self._change_zoom(1.25))
        self._act_zoom_out.triggered.connect(lambda: self._change_zoom(0.8))
        self._act_fit_width.triggered.connect(self._fit_width)
        self._act_fit_page.triggered.connect(self._fit_page)
        self._go_btn.clicked.connect(self._on_goto_clicked)
        self._page_input.returnPressed.connect(self._on_goto_clicked)
        self._thumbs.currentRowChanged.connect(self._on_thumb_selected)
        self._prev_btn.clicked.connect(self._goto_prev_match)
        self._next_btn.clicked.connect(self._goto_next_match)
        self._search_input.textChanged.connect(self._on_search_text_changed)
        self._search_input.returnPressed.connect(self._goto_next_match)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DEBOUNCE_MS)
        self._search_timer.timeout.connect(self._run_search)

    def set_document(self, doc: PdfDocument | None, password: str = "") -> None:
        self._doc = doc
        self._pdf_bytes = doc.to_bytes() if doc is not None else None
        self._current_page = 0
        self._cache.clear()
        self._bump_generation()
        self._rebuild_thumbs()
        self._matches = []
        self._current_match_index = -1
        self._match_label.setText("No search yet")
        self._page_view.clear_selection()
        if doc is not None:
            self._page_input.setText("1")
            self._footer_label.setText(f"1 / {doc.page_count}")
            self._initial_fit_pending = True
            self._apply_initial_fit()
        else:
            self._page_view.clear_page()
            self._footer_label.setText("0 / 0")
            self._zoom_label.setText("100%")

    def refresh(self) -> None:
        if self._doc is None:
            return
        self._pdf_bytes = self._doc.to_bytes()
        self._cache.clear()
        self._bump_generation()
        self._rebuild_thumbs()
        self._page_view.clear_selection()
        self._render_current()
        if self._search_query:
            self._run_search()

    def page_count(self) -> int:
        return self._doc.page_count if self._doc is not None else 0

    def selected_pages(self) -> list[int]:
        return sorted(idx.row() for idx in self._thumbs.selectedIndexes())

    def current_page(self) -> int:
        return self._current_page

    def goto_page(self, index: int) -> None:
        if self._doc is None or not (0 <= index < self._doc.page_count):
            return
        self._current_page = index
        self._page_input.blockSignals(True)
        self._page_input.setText(str(index + 1))
        self._page_input.blockSignals(False)
        self._footer_label.setText(f"{index + 1} / {self._doc.page_count}")
        self._page_view.clear_selection()
        self._bump_generation()
        self._render_current()
        self._sync_thumb_selection(index)
        self.page_changed.emit(index)

    def _char_at(self, page_x: float, page_y: float):
        if self._doc is None or self._pdf_bytes is None:
            return None
        return _char_at_point(self._pdf_bytes, self._current_page, page_x, page_y)

    def _charboxes_for(self, start: int, count: int):
        if self._doc is None or self._pdf_bytes is None:
            return []
        return _get_charboxes(self._pdf_bytes, self._current_page, start, count)

    def _on_selection_changed(self, payload) -> None:
        if payload is None:
            return
        start, count, _rects = payload
        if count > 0 and self._doc is not None and self._pdf_bytes is not None:
            text = _get_text_range(self._pdf_bytes, self._current_page, start, count)
            if text:
                QApplication.clipboard().setText(text)

    def _bump_generation(self) -> None:
        self._generation += 1
        self._in_flight_pages.clear()
        self._in_flight_thumbs.clear()

    def _apply_initial_fit(self) -> None:
        if not self._initial_fit_pending:
            return
        if self._scroll.viewport().width() < 200:
            QTimer.singleShot(50, self._apply_initial_fit)
            return
        self._initial_fit_pending = False
        self._fit_width()

    def _on_search_text_changed(self, _text: str) -> None:
        self._search_timer.start()

    def _run_search(self) -> None:
        query = self._search_input.text().strip()
        if self._doc is None or self._pdf_bytes is None:
            return
        if query == self._search_query:
            return
        self._search_query = query
        if self._search_worker is not None:
            self._search_worker.cancel()
        self._search_generation += 1
        gen = self._search_generation
        self._page_view.clear_selection()
        if not query:
            self._matches = []
            self._current_match_index = -1
            self._match_label.setText("No search yet")
            self._page_view.clear_highlights()
            return
        self._match_label.setText("Searching…")
        pdf_bytes = self._pdf_bytes
        page_count = self._doc.page_count

        def _job(reporter, _bytes=pdf_bytes, _q=query, _n=page_count, _g=gen):
            reporter.check_cancelled()
            matches = _search_all_pages(_bytes, _q, _n)
            return (_g, _q, matches)

        worker = Worker(_job)
        worker.signals.result.connect(self._on_search_result)
        worker.signals.error.connect(lambda _t: self._on_search_error())
        worker.signals.cancelled.connect(lambda g=gen: self._on_search_cancelled(g))
        self._search_worker = worker
        self._pool.start(worker)

    def _on_search_result(self, payload: object) -> None:
        gen, query, matches = payload  # type: ignore[misc]
        if gen != self._search_generation:
            return
        self._search_worker = None
        self._matches = matches
        if not matches:
            self._current_match_index = -1
            self._match_label.setText(f'"{query}" not found')
            self._page_view.clear_highlights()
            return
        self._current_match_index = 0
        for i, (page_index, _, _, _) in enumerate(matches):
            if page_index == self._current_page:
                self._current_match_index = i
                break
        page_index = self._matches[self._current_match_index][0]
        self._match_label.setText(
            f"Match {self._current_match_index + 1} of {len(self._matches)} "
            f"on page {page_index + 1}"
        )
        self._apply_highlights_to_view(page_index)

    def _on_search_cancelled(self, gen: int) -> None:
        if gen == self._search_generation:
            self._search_worker = None

    def _on_search_error(self) -> None:
        self._match_label.setText("Search failed")

    def _apply_highlights_to_view(self, page_index: int) -> None:
        if self._doc is None or page_index != self._current_page:
            return
        other = []
        current = []
        for idx, (pi, _ci, _cc, rects) in enumerate(self._matches):
            if pi != page_index:
                continue
            if idx == self._current_match_index:
                current.extend(rects)
            else:
                other.extend(rects)
        self._page_view.set_highlight_rects(other, current)

    def _jump_to_current_match(self) -> None:
        if not self._matches or not (0 <= self._current_match_index < len(self._matches)):
            return
        page_index = self._matches[self._current_match_index][0]
        self._match_label.setText(
            f"Match {self._current_match_index + 1} of {len(self._matches)} "
            f"on page {page_index + 1}"
        )
        if page_index != self._current_page:
            self._current_page = page_index
            self._page_input.blockSignals(True)
            self._page_input.setText(str(page_index + 1))
            self._page_input.blockSignals(False)
            self._footer_label.setText(
                f"{page_index + 1} / {self._doc.page_count if self._doc else 0}"
            )
            self._bump_generation()
            self._render_current()
            self._sync_thumb_selection(page_index)
            self.page_changed.emit(page_index)
        self._apply_highlights_to_view(page_index)

    def _goto_next_match(self) -> None:
        if not self._matches:
            return
        self._current_match_index = (self._current_match_index + 1) % len(self._matches)
        self._jump_to_current_match()

    def _goto_prev_match(self) -> None:
        if not self._matches:
            return
        self._current_match_index = (self._current_match_index - 1) % len(self._matches)
        self._jump_to_current_match()

    def _rebuild_thumbs(self) -> None:
        self._thumbs.blockSignals(True)
        self._thumbs.clear()
        self._thumb_items.clear()
        if self._doc is not None:
            for i in range(self._doc.page_count):
                item = QListWidgetItem(f"Page {i + 1}")
                item.setSizeHint(QSize(140, THUMB_SIZE + 24))
                self._thumbs.addItem(item)
                self._thumb_items.append(item)
        self._thumbs.blockSignals(False)
        if self._doc is not None:
            QTimer.singleShot(0, self._prefetch_thumbs)

    def _prefetch_thumbs(self) -> None:
        if self._doc is None or self._pdf_bytes is None:
            return
        limit = min(self._doc.page_count, PREFETCH_THUMBS)
        for i in range(limit):
            self._request_thumb(i)

    def _request_thumb(self, i: int) -> None:
        if self._doc is None or self._pdf_bytes is None:
            return
        if not (0 <= i < self._doc.page_count):
            return
        key = ("thumb", i, self._generation)
        img = self._cache.get(key)
        if img is not None:
            if i < self._thumbs.count():
                self._thumbs.item(i).setIcon(QPixmap.fromImage(img))
            return
        if i in self._in_flight_thumbs:
            return
        self._spawn_render(i, self._thumb_scale(), key, "thumb")

    def _thumb_scale(self) -> float:
        if self._doc is None or self._doc.page_count == 0:
            return 0.2
        w, h = self._doc.page_size(0)
        longest = max(w, h, 1.0)
        return THUMB_SIZE / longest

    def _render_current(self) -> None:
        if self._doc is None or self._pdf_bytes is None:
            return
        i = self._current_page
        key = ("page", i, round(self._scale, 4), self._generation)
        img = self._cache.get(key)
        if img is not None:
            self._display_image(i, img)
            return
        self._page_view.clear_page()
        if i in self._in_flight_pages:
            return
        self._spawn_render(i, self._scale, key, "page")

    def _display_image(self, page_index: int, img: QImage) -> None:
        if self._doc is None:
            return
        pw, ph = self._doc.page_size(page_index)
        rot = _page_rotation(self._pdf_bytes, page_index) if self._pdf_bytes else 0
        raw_w, raw_h = _page_mediabox(self._pdf_bytes, page_index) if self._pdf_bytes else (pw, ph)
        self._page_view.set_page(QPixmap.fromImage(img), (pw, ph), rot, (raw_w, raw_h))
        self._apply_highlights_to_view(page_index)

    def _spawn_render(self, index: int, scale: float, key: tuple, kind: str) -> None:
        if self._pdf_bytes is None:
            return
        gen = self._generation
        pdf_bytes = self._pdf_bytes
        if kind == "page":
            self._in_flight_pages.add(index)
        else:
            self._in_flight_thumbs.add(index)

        def _job(reporter, _bytes=pdf_bytes, _idx=index, _scale=scale,
                 _gen=gen, _key=key, _kind=kind):
            pil = _render_page_pil(_bytes, _idx, _scale)
            qimg = _pil_to_qimage(pil)
            return (_idx, qimg, _gen, _key, _kind)

        worker = Worker(_job)
        worker.signals.result.connect(self._on_render_result)
        worker.signals.error.connect(self._on_render_error)
        worker.signals.finished.connect(
            lambda w=worker, _idx=index, _kind=kind: self._prune_worker(w, _idx, _kind)
        )
        self._pending_workers.append(worker)
        self._pool.start(worker)

    def _prune_worker(self, worker: Worker, index: int, kind: str) -> None:
        if kind == "page":
            self._in_flight_pages.discard(index)
        else:
            self._in_flight_thumbs.discard(index)
        if worker in self._pending_workers:
            self._pending_workers.remove(worker)

    def _on_render_result(self, payload: object) -> None:
        index, qimg, gen, key, kind = payload  # type: ignore[misc]
        if gen != self._generation:
            return
        self._cache.put(key, qimg)
        if kind == "thumb":
            if index < self._thumbs.count():
                self._thumbs.item(index).setIcon(QPixmap.fromImage(qimg))
        elif kind == "page":
            if index == self._current_page:
                self._display_image(index, qimg)

    def _on_render_error(self, trace: str) -> None:
        pass

    def _on_thumb_selected(self, row: int) -> None:
        if 0 <= row < (self._doc.page_count if self._doc else 0):
            self.goto_page(row)

    def _sync_thumb_selection(self, index: int) -> None:
        self._thumbs.blockSignals(True)
        if 0 <= index < self._thumbs.count():
            self._thumbs.setCurrentRow(index)
        self._thumbs.blockSignals(False)

    def _on_goto_clicked(self) -> None:
        try:
            n = int(self._page_input.text().strip())
        except ValueError:
            return
        self.goto_page(n - 1)

    def _change_zoom(self, factor: float) -> None:
        new_scale = self._scale * factor
        if MIN_ZOOM <= new_scale <= MAX_ZOOM:
            self._set_scale(new_scale)

    def _set_scale(self, scale: float) -> None:
        self._scale = max(MIN_ZOOM, min(MAX_ZOOM, scale))
        self._zoom_label.setText(f"{int(round(self._scale * 100))}%")
        if self._doc is None:
            return
        self._cache.clear()
        self._bump_generation()
        self._render_current()

    def _fit_width(self) -> None:
        if self._doc is None or self._doc.page_count == 0:
            return
        vp = self._scroll.viewport().width() - 30
        w, _ = self._doc.page_size(self._current_page)
        if w > 0 and vp > 50:
            self._set_scale(vp / w)

    def _fit_page(self) -> None:
        if self._doc is None or self._doc.page_count == 0:
            return
        vp_w = self._scroll.viewport().width() - 30
        vp_h = self._scroll.viewport().height() - 30
        w, h = self._doc.page_size(self._current_page)
        if w > 0 and h > 0 and vp_w > 50 and vp_h > 50:
            self._set_scale(min(vp_w / w, vp_h / h))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._initial_fit_pending:
            self._apply_initial_fit()
