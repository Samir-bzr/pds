"""Export centred — put each source page in the middle of an A4/Letter sheet.

Uses pikepdf.Page.add_overlay with a Rectangle so the content stays
vector (no rasterization).  Annotations, links and form fields are NOT
copied by add_overlay.
"""

from __future__ import annotations

import io
from pathlib import Path

import pikepdf

from pds.core.document import PdfDocumentError, PdfPasswordError
from pds.core.printing import paper_size_pt


def export_centred(
    src_path: str | Path,
    output_path: str | Path,
    paper: str = "A4",
    margin_pt: float = 36.0,
    password: str = "",
) -> int:
    """Create a new PDF where each source page is centred on a paper sheet.

    ``paper`` is "A4" or "Letter".  ``margin_pt`` is the margin (points)
    on every side; the source page is scaled proportionally to fit inside
    the resulting content box and is centred.

    Returns the number of pages written.
    """
    src_path = Path(src_path)
    out_path = Path(output_path)
    if out_path.resolve() == src_path.resolve():
        raise PdfDocumentError("Refusing to overwrite the input file.")
    if margin_pt < 0:
        raise ValueError("margin_pt must be >= 0")

    paper_w, paper_h = paper_size_pt(paper)
    if margin_pt * 2 >= min(paper_w, paper_h):
        raise ValueError("margin is too large for the chosen paper size")
    box_w = paper_w - 2 * margin_pt
    box_h = paper_h - 2 * margin_pt

    try:
        src = pikepdf.Pdf.open(str(src_path), password=password)
    except pikepdf.PasswordError as exc:
        raise PdfPasswordError(
            f"Password required for {src_path.name}."
        ) from exc
    except pikepdf.PdfError as exc:
        raise PdfDocumentError(
            f"The PDF appears to be corrupt or unreadable: {src_path.name}"
        ) from exc

    try:
        out = pikepdf.Pdf.new()
        try:
            for page in src.pages:
                new_page = out.add_blank_page(page_size=(paper_w, paper_h))
                s_box = page.mediabox
                s_w = float(s_box[2]) - float(s_box[0])
                s_h = float(s_box[3]) - float(s_box[1])
                s_rot = int(page.rotation) % 360
                if s_rot in (90, 270):
                    s_w, s_h = s_h, s_w
                if s_w <= 0 or s_h <= 0:
                    continue

                scale = min(box_w / s_w, box_h / s_h)
                draw_w = s_w * scale
                draw_h = s_h * scale
                dest_x = (paper_w - draw_w) / 2.0
                dest_y = (paper_h - draw_h) / 2.0

                rect = pikepdf.Rectangle(dest_x, dest_y,
                                         dest_x + draw_w, dest_y + draw_h)
                new_page.add_overlay(page, rect=rect, push_stack=True)

            buf = io.BytesIO()
            out.save(buf)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(buf.getvalue())
            n = len(out.pages)
        finally:
            out.close()
        return n
    finally:
        src.close()


def count_pages(path: str | Path, password: str = "") -> int:
    try:
        pdf = pikepdf.Pdf.open(str(path), password=password)
    except pikepdf.PasswordError as exc:
        raise PdfPasswordError(f"Password required for {Path(path).name}.") from exc
    except pikepdf.PdfError as exc:
        raise PdfDocumentError(
            f"The PDF appears to be corrupt or unreadable: {Path(path).name}"
        ) from exc
    try:
        return len(pdf.pages)
    finally:
        pdf.close()
