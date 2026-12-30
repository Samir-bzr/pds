"""Tests for Module 4: merge and split."""

from __future__ import annotations

from pathlib import Path

import pikepdf
import pytest

from pds.core.merge_split import (
    MergeInput,
    merge,
    parse_page_ranges,
    split_each_page,
    split_every_n,
    split_ranges,
)


def _make_pdf(path: Path, page_count: int, label_prefix: str = "") -> None:
    pdf = pikepdf.Pdf.new()
    for i in range(page_count):
        w = 400 + i * 10 + (ord(label_prefix[0]) - 65 if label_prefix else 0)
        pdf.add_blank_page(page_size=(w, 500))
    pdf.save(str(path))
    pdf.close()


def _sizes(path: Path) -> list[tuple[float, float]]:
    pdf = pikepdf.Pdf.open(str(path))
    try:
        return [(float(p.mediabox[2]) - float(p.mediabox[0]),
                 float(p.mediabox[3]) - float(p.mediabox[1]))
                for p in pdf.pages]
    finally:
        pdf.close()


def _count(path: Path) -> int:
    pdf = pikepdf.Pdf.open(str(path))
    try:
        return len(pdf.pages)
    finally:
        pdf.close()


# ------------------------------------------------------------------ ranges
def test_parse_ranges_basic() -> None:
    assert parse_page_ranges("1-3,5,8-", 10) == [0, 1, 2, 4, 7, 8, 9]


def test_parse_ranges_single() -> None:
    assert parse_page_ranges("4", 10) == [3]


def test_parse_ranges_empty_means_all() -> None:
    assert parse_page_ranges("", 3) == [0, 1, 2]


def test_parse_ranges_out_of_bounds() -> None:
    with pytest.raises(ValueError):
        parse_page_ranges("1-20", 10)


def test_parse_ranges_malformed() -> None:
    with pytest.raises(ValueError):
        parse_page_ranges("abc", 10)


# ------------------------------------------------------------------ merge
def test_merge_two_files(tmp_path: Path) -> None:
    a = tmp_path / "a.pdf"; _make_pdf(a, 2, "A")
    b = tmp_path / "b.pdf"; _make_pdf(b, 3, "B")
    out = tmp_path / "merged.pdf"
    total = merge([MergeInput(a), MergeInput(b)], out)
    assert total == 5
    assert _count(out) == 5


def test_merge_with_range(tmp_path: Path) -> None:
    a = tmp_path / "a.pdf"; _make_pdf(a, 5, "A")
    out = tmp_path / "m.pdf"
    total = merge([MergeInput(a, range_spec="2-4")], out)
    assert total == 3


def test_merge_refuses_overwrite_input(tmp_path: Path) -> None:
    a = tmp_path / "a.pdf"; _make_pdf(a, 2)
    with pytest.raises(Exception):
        merge([MergeInput(a)], a)


def test_merge_order_respected(tmp_path: Path) -> None:
    a = tmp_path / "a.pdf"; _make_pdf(a, 1, "A")
    b = tmp_path / "b.pdf"; _make_pdf(b, 1, "B")
    out1 = tmp_path / "ab.pdf"
    out2 = tmp_path / "ba.pdf"
    merge([MergeInput(a), MergeInput(b)], out1)
    merge([MergeInput(b), MergeInput(a)], out2)
    w1 = [w for w, _ in _sizes(out1)]
    w2 = [w for w, _ in _sizes(out2)]
    assert w1 == [400, 401]
    assert w2 == [401, 400]


# ------------------------------------------------------------------ split ranges
def test_split_ranges(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"; _make_pdf(src, 10)
    folder = tmp_path / "out"
    written = split_ranges(src, folder, "1-3,5,8-")
    assert len(written) == 3
    assert _count(written[0]) == 3
    assert _count(written[1]) == 1
    assert _count(written[2]) == 3


def test_split_ranges_bad_spec(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"; _make_pdf(src, 5)
    folder = tmp_path / "out"
    with pytest.raises(ValueError):
        split_ranges(src, folder, "1-20")


# ------------------------------------------------------------------ split every N
def test_split_every_n(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"; _make_pdf(src, 10)
    folder = tmp_path / "out"
    written = split_every_n(src, folder, 3)
    assert len(written) == 4
    assert [_count(p) for p in written] == [3, 3, 3, 1]


def test_split_every_n_bad(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"; _make_pdf(src, 5)
    with pytest.raises(ValueError):
        split_every_n(src, tmp_path / "out", 0)


# ------------------------------------------------------------------ split each
def test_split_each_page(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"; _make_pdf(src, 4)
    folder = tmp_path / "out"
    written = split_each_page(src, folder)
    assert len(written) == 4
    assert all(_count(p) == 1 for p in written)
