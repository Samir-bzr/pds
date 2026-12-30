"""Tests for Module 7: centred export (and layout math)."""

from __future__ import annotations

from pathlib import Path

import pikepdf
import pytest

from pds.core.centre import export_centred
from pds.core.printing import fit_rect, paper_size_pt


def _make_pdf(path: Path, sizes: list[tuple[float, float]],
              rotations: list[int] | None = None) -> None:
    pdf = pikepdf.Pdf.new()
    for i, (w, h) in enumerate(sizes):
        page = pdf.add_blank_page(page_size=(w, h))
        if rotations and i < len(rotations) and rotations[i]:
            page.rotation = rotations[i]
    pdf.save(str(path))
    pdf.close()


def _page_sizes(path: Path) -> list[tuple[float, float]]:
    pdf = pikepdf.Pdf.open(str(path))
    try:
        return [(float(p.mediabox[2]) - float(p.mediabox[0]),
                 float(p.mediabox[3]) - float(p.mediabox[1]))
                for p in pdf.pages]
    finally:
        pdf.close()


def _page_count(path: Path) -> int:
    pdf = pikepdf.Pdf.open(str(path))
    try:
        return len(pdf.pages)
    finally:
        pdf.close()


def test_paper_size_pt() -> None:
    assert paper_size_pt("A4") == (595.0, 842.0)
    assert paper_size_pt("Letter") == (612.0, 792.0)
    with pytest.raises(ValueError):
        paper_size_pt("B5")


def test_fit_rect_fit_centres() -> None:
    x, y, w, h = fit_rect(595, 842, 500, 700, "fit")
    assert x >= 0 and y >= 0
    # Aspect preserved.
    assert abs(w / h - 595 / 842) < 1e-6
    # Centred horizontally.
    assert abs(x - (500 - w) / 2) < 1e-6


def test_fit_rect_actual() -> None:
    x, y, w, h = fit_rect(300, 400, 500, 700, "actual")
    assert w == 300 and h == 400
    assert abs(x - 100) < 1e-6
    assert abs(y - 150) < 1e-6


def test_export_centred_a4(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"
    _make_pdf(src, [(595, 842), (842, 595), (300, 300)])
    out = tmp_path / "centred.pdf"
    n = export_centred(src, out, paper="A4", margin_pt=36.0)
    assert n == 3
    assert _page_count(out) == 3
    for w, h in _page_sizes(out):
        assert (w, h) == (595.0, 842.0)


def test_export_centred_letter(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"
    _make_pdf(src, [(595, 842)])
    out = tmp_path / "centred_letter.pdf"
    export_centred(src, out, paper="Letter", margin_pt=36.0)
    assert _page_sizes(out) == [(612.0, 792.0)]


def test_export_centred_rotated_pages(tmp_path: Path) -> None:
    """Pages with /Rotate 90 should still come out centred on A4."""
    src = tmp_path / "rotated.pdf"
    _make_pdf(src, [(595, 842), (595, 842)], rotations=[90, 180])
    out = tmp_path / "rotated_centred.pdf"
    export_centred(src, out, paper="A4", margin_pt=36.0)
    assert _page_count(out) == 2
    for w, h in _page_sizes(out):
        assert (w, h) == (595.0, 842.0)


def test_export_centred_refuses_overwrite(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"
    _make_pdf(src, [(595, 842)])
    with pytest.raises(Exception):
        export_centred(src, src, paper="A4")
