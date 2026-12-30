"""Paper sizes and page-layout math for printing and centred export.

No Qt imports here.
"""

from __future__ import annotations

PT_PER_INCH = 72.0

PAPER_SIZES_PT: dict[str, tuple[float, float]] = {
    "A4": (595.0, 842.0),
    "Letter": (612.0, 792.0),
}


def paper_size_pt(name: str) -> tuple[float, float]:
    key = name.strip()
    if key.lower() == "a4":
        return PAPER_SIZES_PT["A4"]
    if key.lower() == "letter":
        return PAPER_SIZES_PT["Letter"]
    raise ValueError(f"Unknown paper size: {name!r}")


def fit_rect(src_w: float, src_h: float, box_w: float, box_h: float,
             mode: str = "fit") -> tuple[float, float, float, float]:
    """Return (x, y, w, h) of a source page placed inside (box_w, box_h).

    mode='fit'    scale to the largest size that fits inside the box,
                  preserving aspect ratio.
    mode='actual' no scaling; the rect is the source size centred in the
                  box (caller clips if it overflows).

    The result is relative to the box's bottom-left corner.
    """
    if src_w <= 0 or src_h <= 0 or box_w <= 0 or box_h <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    if mode == "actual":
        w, h = src_w, src_h
    else:
        scale = min(box_w / src_w, box_h / src_h)
        w = src_w * scale
        h = src_h * scale
    x = (box_w - w) / 2.0
    y = (box_h - h) / 2.0
    return (x, y, w, h)


def dpi_to_scale(dpi: float) -> float:
    """Convert a target DPI to a pypdfium2 render scale (PDF pt = 72 dpi)."""
    return max(0.0, dpi) / PT_PER_INCH
