"""Search helpers extracted from viewer.py (patched)."""

from __future__ import annotations

import io

import pypdfium2 as pdfium

from pds.core.pdfium_lock import PDFIUM_LOCK


def _extract_text(pdf_bytes: bytes, page_index: int) -> str:
    """Return page text; tries multiple pypdfium2 APIs."""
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
                    for attr in ("get_text_range", "get_text_bounded", "get_text"):
                        fn = getattr(tp, attr, None)
                        if fn is None:
                            continue
                        try:
                            if attr == "get_text_bounded":
                                text = fn()
                            else:
                                text = fn()
                        except TypeError:
                            continue
                        except Exception:
                            continue
                        if text:
                            return text
                    return ""
                finally:
                    tp.close()
            finally:
                page.close()
        except Exception:
            return ""
        finally:
            pdf.close()


def _search_page(pdf_bytes: bytes, page_index: int, query: str):
    """Return (char_index, char_count, rects) list for one page."""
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
                    # 1. Native search if available
                    search_fn = getattr(tp, "search", None)
                    if search_fn is not None:
                        try:
                            found = list(search_fn(needle, match_case=False))
                        except TypeError:
                            try:
                                found = list(search_fn(needle))
                            except Exception:
                                found = []
                        except Exception:
                            found = []
                        for item in found:
                            try:
                                if isinstance(item, (tuple, list)) and len(item) >= 2:
                                    ci, cc = int(item[0]), int(item[1])
                                else:
                                    ci, cc = int(item), len(needle)
                                rects = _rects_for(tp, ci, cc)
                                results.append((ci, cc, rects))
                            except Exception:
                                continue
                    if results:
                        return results
                    # 2. Manual scan
                    text = _extract_text(pdf_bytes, page_index)
                    low = text.lower()
                    pos = 0
                    while True:
                        idx = low.find(needle, pos)
                        if idx < 0:
                            break
                        rects = _rects_for(tp, idx, len(needle))
                        results.append((idx, len(needle), rects))
                        pos = idx + max(1, len(needle))
                    return results
                finally:
                    tp.close()
            finally:
                page.close()
        except Exception:
            return []
        finally:
            pdf.close()


def _rects_for(tp, char_index: int, char_count: int):
    rects = []
    try:
        n = tp.count_rects(char_index, char_count)
    except Exception:
        return rects
    for i in range(n):
        try:
            r = tp.get_rect(i, char_index, char_count)
            rects.append((float(r[0]), float(r[1]), float(r[2]), float(r[3])))
        except Exception:
            continue
    return rects
