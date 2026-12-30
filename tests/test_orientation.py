"""Tests for Module 5: orientation fix."""

from __future__ import annotations

from pathlib import Path

import pikepdf
import pytest

from pds.core.document import PdfDocument


def _make_mixed(path: Path) -> None:
    """3 portrait (no rotation) + 2 landscape (MediaBox 842x595)
    + 1 portrait MediaBox with /Rotate 90 (displayed landscape)."""
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(595, 842))     # index 0: portrait
    pdf.add_blank_page(page_size=(595, 842))     # index 1: portrait
    pdf.add_blank_page(page_size=(842, 595))     # index 2: landscape
    pdf.add_blank_page(page_size=(842, 595))     # index 3: landscape
    p5 = pdf.add_blank_page(page_size=(595, 842))
    p5.rotation = 90                             # index 4: portrait box, displayed landscape
    pdf.add_blank_page(page_size=(595, 842))     # index 5: portrait
    pdf.save(str(path))
    pdf.close()


@pytest.fixture
def mixed_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "mixed.pdf"
    _make_mixed(p)
    return p


def _orientations(doc: PdfDocument) -> list[str]:
    return [doc.orientation_of(i) for i in range(doc.page_count)]


def test_orient_all_to_portrait(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    assert _orientations(doc) == [
        "portrait", "portrait", "landscape", "landscape", "landscape", "portrait",
    ]
    rotated = doc.orient_document("portrait", "cw")
    assert rotated == 3
    assert _orientations(doc) == ["portrait"] * 6
    doc.close()


def test_orient_all_to_landscape(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    rotated = doc.orient_document("landscape", "ccw")
    assert rotated == 3
    assert _orientations(doc) == ["landscape"] * 6
    doc.close()


def test_orient_noop_when_already_matching(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    doc.orient_document("portrait", "cw")
    rotated = doc.orient_document("portrait", "cw")
    assert rotated == 0
    doc.close()


def test_orient_selected_only(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    rotated = doc.orient_document("portrait", "cw", indices=[2, 3])
    assert rotated == 2
    assert doc.orientation_of(2) == "portrait"
    assert doc.orientation_of(3) == "portrait"
    assert doc.orientation_of(4) == "landscape"
    doc.close()


def test_orient_one_undo_step(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    before_rot = [int(doc._pdf.pages[i].rotation) for i in range(doc.page_count)]
    rotated = doc.orient_document("landscape", "ccw")
    assert rotated == 3
    after_rot = [int(doc._pdf.pages[i].rotation) for i in range(doc.page_count)]
    assert after_rot != before_rot
    assert doc.can_undo is True
    assert doc.undo() is True
    undone_rot = [int(doc._pdf.pages[i].rotation) for i in range(doc.page_count)]
    assert undone_rot == before_rot
    doc.close()


def test_orient_redo(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    doc.orient_document("landscape", "ccw")
    after = [int(doc._pdf.pages[i].rotation) for i in range(doc.page_count)]
    doc.undo()
    assert doc.can_redo is True
    assert doc.redo() is True
    redone = [int(doc._pdf.pages[i].rotation) for i in range(doc.page_count)]
    assert redone == after
    doc.close()


def test_orient_direction_cw_vs_ccw(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    # Starting page 4 has /Rotate 90 (displayed landscape).
    # Making it portrait should turn it by -90 (ccw) to reach 0 or +90 to 180.
    doc.orient_document("portrait", "ccw")
    assert doc.orientation_of(4) == "portrait"
    doc.close()


def test_square_pages_treated_as_portrait(tmp_path: Path) -> None:
    p = tmp_path / "square.pdf"
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(500, 500))    # square
    pdf.add_blank_page(page_size=(595, 842))    # portrait
    pdf.save(str(p))
    pdf.close()
    doc = PdfDocument(p)
    assert doc.orientation_of(0) == "square"
    assert doc.orientation_of(1) == "portrait"
    rotated = doc.orient_document("portrait", "cw")
    assert rotated == 0   # square counts as portrait, portrait matches
    rotated = doc.orient_document("landscape", "cw")
    assert rotated == 2   # both square and portrait rotate
    assert _orientations(doc) == ["square", "landscape"]
    doc.close()


def test_orient_invalid_target(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    with pytest.raises(ValueError):
        doc.orient_document("diagonal", "cw")
    with pytest.raises(ValueError):
        doc.orient_document("portrait", "sideways")
    doc.close()


def test_rotate_all(mixed_pdf: Path) -> None:
    doc = PdfDocument(mixed_pdf)
    before = [int(doc._pdf.pages[i].rotation) for i in range(doc.page_count)]
    doc.rotate_all(90)
    after = [int(doc._pdf.pages[i].rotation) for i in range(doc.page_count)]
    assert all((a - b) % 360 == 90 for a, b in zip(after, before))
    doc.close()

