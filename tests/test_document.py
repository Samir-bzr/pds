"""Tests for pds.core.document.  Generates its own sample PDFs."""

from __future__ import annotations

import io
from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from pds.core.document import (
    PdfDocument,
    PdfDocumentError,
    PdfPasswordError,
)


# ------------------------------------------------------------------ fixtures
def _make_pdf(path: Path, page_count: int = 3, rotate: int = 0) -> None:
    pdf = pikepdf.Pdf.new()
    for _ in range(page_count):
        page = pdf.add_blank_page(page_size=(200, 300))
        if rotate:
            page.rotation = rotate
    pdf.save(str(path))
    pdf.close()


def _make_encrypted_pdf(path: Path, user_password: str) -> None:
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(200, 300))
    pdf.save(
        str(path),
        encryption=pikepdf.Encryption(user=user_password, owner="owner"),
    )
    pdf.close()


@pytest.fixture
def normal_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "normal.pdf"
    _make_pdf(p, page_count=3)
    return p


@pytest.fixture
def rotated_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "rotated.pdf"
    _make_pdf(p, page_count=2, rotate=90)
    return p


@pytest.fixture
def encrypted_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "encrypted.pdf"
    _make_encrypted_pdf(p, "secret")
    return p


# ------------------------------------------------------------------ open
def test_open_normal(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    assert doc.page_count == 3
    assert doc.dirty is False
    assert doc.is_encrypted is False
    doc.close()


def test_open_missing(tmp_path: Path) -> None:
    with pytest.raises(PdfDocumentError, match="not found"):
        PdfDocument(tmp_path / "nope.pdf")


def test_open_encrypted_requires_password(encrypted_pdf: Path) -> None:
    with pytest.raises(PdfPasswordError, match="password"):
        PdfDocument(encrypted_pdf)


def test_open_encrypted_with_password(encrypted_pdf: Path) -> None:
    doc = PdfDocument(encrypted_pdf, password="secret")
    assert doc.page_count == 1
    assert doc.is_encrypted is True
    doc.close()


def test_compress_as_keeps_output_when_reduction_is_small(
    normal_pdf: Path, tmp_path: Path
) -> None:
    doc = PdfDocument(normal_pdf)
    output = tmp_path / "compressed.pdf"

    doc.compress_as(output)

    assert output.exists()
    with pikepdf.Pdf.open(output) as compressed:
        assert len(compressed.pages) == 3
    doc.close()


def test_compress_as_accepts_supported_dpi(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "compressed.pdf"
    _make_pdf(source)
    doc = PdfDocument(source)

    doc.compress_as(output, image_dpi=50)

    assert output.exists()
    doc.close()


def test_compress_as_recompresses_embedded_images(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "compressed.pdf"
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(612, 792))
    image = Image.new("RGB", (2400, 2400), "#d0d0d0")
    image_bytes = io.BytesIO()
    image.save(image_bytes, format="JPEG", quality=95)
    stream = pikepdf.Stream(pdf, image_bytes.getvalue())
    stream.Type = pikepdf.Name("/XObject")
    stream.Subtype = pikepdf.Name("/Image")
    stream.Width = 2400
    stream.Height = 2400
    stream.BitsPerComponent = 8
    stream.ColorSpace = pikepdf.Name("/DeviceRGB")
    stream.Filter = pikepdf.Name("/DCTDecode")
    page.Resources.XObject = pikepdf.Dictionary()
    page.Resources.XObject["/Im0"] = stream
    page.Contents = pikepdf.Stream(
        pdf, b"q 612 0 0 792 0 0 cm /Im0 Do Q"
    )
    pdf.save(source)
    pdf.close()

    doc = PdfDocument(source)
    resized = doc.compress_as(output, image_dpi=50)

    assert resized == 1
    assert output.stat().st_size < source.stat().st_size
    doc.close()


# ------------------------------------------------------------------ page size
def test_page_size_normal(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    w, h = doc.page_size(0)
    assert w == 200
    assert h == 300
    doc.close()


def test_page_size_respects_rotation(rotated_pdf: Path) -> None:
    doc = PdfDocument(rotated_pdf)
    w, h = doc.page_size(0)
    assert w == 300
    assert h == 200
    doc.close()


def test_page_size_out_of_range(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    with pytest.raises(IndexError):
        doc.page_size(99)
    doc.close()


# ------------------------------------------------------------------ rotate
def test_rotate_pages(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.rotate_pages([0], 90)
    assert doc.dirty is True
    assert int(doc._pdf.pages[0].rotation) == 90
    doc.close()


def test_rotate_relative_accumulates(rotated_pdf: Path) -> None:
    doc = PdfDocument(rotated_pdf)
    doc.rotate_pages([0], 90)
    assert int(doc._pdf.pages[0].rotation) == 180
    doc.close()


def test_rotate_invalid_angle(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    with pytest.raises(ValueError):
        doc.rotate_pages([0], 45)
    doc.close()


# ------------------------------------------------------------------ delete
def test_delete_pages(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.delete_pages([1])
    assert doc.page_count == 2
    assert doc.dirty is True
    doc.close()


def test_delete_multiple_pages(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.delete_pages([0, 2])
    assert doc.page_count == 1
    doc.close()


def test_delete_out_of_range(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    with pytest.raises(IndexError):
        doc.delete_pages([99])
    doc.close()


# ------------------------------------------------------------------ move
def test_move_page(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.move_page(0, 2)
    assert doc.page_count == 3
    assert doc.dirty is True
    doc.close()


def test_move_page_same_index(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.move_page(1, 1)
    assert doc.dirty is False
    doc.close()


# ------------------------------------------------------------------ undo/redo
def test_undo_rotate(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.rotate_pages([0], 90)
    assert doc.can_undo is True
    doc.undo()
    assert int(doc._pdf.pages[0].rotation) == 0
    doc.close()


def test_redo_rotate(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.rotate_pages([0], 90)
    doc.undo()
    assert doc.can_redo is True
    doc.redo()
    assert int(doc._pdf.pages[0].rotation) == 90
    doc.close()


def test_undo_delete(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.delete_pages([1])
    assert doc.page_count == 2
    doc.undo()
    assert doc.page_count == 3
    doc.close()


def test_undo_move(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.move_page(0, 2)
    doc.undo()
    assert doc.page_count == 3
    doc.close()


def test_undo_empty_stack(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    assert doc.undo() is False
    assert doc.redo() is False
    doc.close()


def test_new_edit_clears_redo(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.rotate_pages([0], 90)
    doc.undo()
    assert doc.can_redo is True
    doc.rotate_pages([1], 90)
    assert doc.can_redo is False
    doc.close()


# ------------------------------------------------------------------ save
def test_save_as(normal_pdf: Path, tmp_path: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.rotate_pages([0], 90)
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    assert out.exists()
    assert doc.dirty is False
    doc.close()


def test_save_as_refuses_input(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    with pytest.raises(PdfDocumentError, match="overwrite"):
        doc.save_as(normal_pdf)
    doc.close()


def test_save_as_writes_valid_pdf(normal_pdf: Path, tmp_path: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.delete_pages([0])
    out = tmp_path / "out.pdf"
    doc.save_as(out)
    doc.close()
    reopened = PdfDocument(out)
    assert reopened.page_count == 2
    reopened.close()


# ------------------------------------------------------------------ to_bytes
def test_to_bytes(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    doc.rotate_pages([0], 90)
    data = doc.to_bytes()
    assert isinstance(data, bytes)
    assert data.startswith(b"%PDF")
    doc.close()


def test_to_bytes_reflects_unsaved_changes(normal_pdf: Path) -> None:
    doc = PdfDocument(normal_pdf)
    before = doc.to_bytes()
    doc.delete_pages([0])
    after = doc.to_bytes()
    assert before != after
    doc.close()
