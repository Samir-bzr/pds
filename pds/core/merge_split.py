"""Merge and split PDFs.  No Qt imports here."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pikepdf

from pds.core.document import PdfDocumentError, PdfPasswordError


@dataclass
class MergeInput:
    path: Path
    password: str = ""
    range_spec: str = ""


_RANGE_RE = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d*))?\s*$")


def parse_page_ranges(spec: str, page_count: int) -> list[int]:
    if not spec.strip():
        return list(range(page_count))
    out: list[int] = []
    for seg in spec.split(","):
        seg = seg.strip()
        if not seg:
            continue
        m = _RANGE_RE.match(seg)
        if not m:
            raise ValueError(f"Invalid range segment: {seg!r}")
        start = int(m.group(1))
        end_str = m.group(2)
        if end_str is None:
            end = start
        elif end_str == "":
            end = page_count
        else:
            end = int(end_str)
        if start < 1 or end < start or end > page_count:
            raise ValueError(
                f"Range {seg!r} out of bounds for a {page_count}-page document."
            )
        for p in range(start, end + 1):
            out.append(p - 1)
    return out


def merge(inputs: list[MergeInput], output: str | Path) -> int:
    if not inputs:
        raise ValueError("No inputs to merge.")
    out_path = Path(output)
    input_paths = {inp.path.resolve() for inp in inputs}
    if out_path.resolve() in input_paths:
        raise PdfDocumentError(
            "Refusing to overwrite an input file. Choose a different output path."
        )

    out = pikepdf.Pdf.new()
    try:
        for inp in inputs:
            src = _open_source(inp.path, inp.password)
            try:
                n = len(src.pages)
                indices = (
                    parse_page_ranges(inp.range_spec, n)
                    if inp.range_spec.strip()
                    else list(range(n))
                )
                out.pages.extend(src.pages[i] for i in indices)
            finally:
                src.close()
        total = len(out.pages)
        tmp = out_path.with_suffix(out_path.suffix + ".tmp")
        try:
            out.save(str(tmp))
            tmp.replace(out_path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
    finally:
        out.close()
    return total


def split_ranges(src_path: str | Path, output_dir: str | Path, spec: str,
                 name_pattern: str = "pages_{start}-{end}",
                 password: str = "") -> list[Path]:
    src = _open_source(Path(src_path), password)
    try:
        n = len(src.pages)
        ranges = _split_ranges_spec(spec, n)
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        for idx, indices in enumerate(ranges, start=1):
            start_1 = indices[0] + 1
            end_1 = indices[-1] + 1
            filename = name_pattern.format(start=start_1, end=end_1, index=idx)
            if not filename.lower().endswith(".pdf"):
                filename += ".pdf"
            target = out_dir / filename
            _write_subset(src, indices, target)
            written.append(target)
        return written
    finally:
        src.close()


def split_every_n(src_path: str | Path, output_dir: str | Path, n: int,
                  name_pattern: str = "part_{index}",
                  password: str = "") -> list[Path]:
    if n < 1:
        raise ValueError("n must be >= 1")
    src = _open_source(Path(src_path), password)
    try:
        total = len(src.pages)
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        part = 1
        for start in range(0, total, n):
            indices = list(range(start, min(start + n, total)))
            filename = name_pattern.format(index=part, start=indices[0] + 1,
                                           end=indices[-1] + 1)
            if not filename.lower().endswith(".pdf"):
                filename += ".pdf"
            target = out_dir / filename
            _write_subset(src, indices, target)
            written.append(target)
            part += 1
        return written
    finally:
        src.close()


def split_each_page(src_path: str | Path, output_dir: str | Path,
                    name_pattern: str = "page_{page}",
                    password: str = "") -> list[Path]:
    src = _open_source(Path(src_path), password)
    try:
        total = len(src.pages)
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        for i in range(total):
            filename = name_pattern.format(page=i + 1, index=i + 1)
            if not filename.lower().endswith(".pdf"):
                filename += ".pdf"
            target = out_dir / filename
            _write_subset(src, [i], target)
            written.append(target)
        return written
    finally:
        src.close()


def find_existing_outputs(paths: list[Path]) -> list[Path]:
    return [p for p in paths if p.exists()]


def _open_source(path: Path, password: str) -> pikepdf.Pdf:
    if not path.exists():
        raise PdfDocumentError(f"File not found: {path}")
    try:
        return pikepdf.Pdf.open(str(path), password=password)
    except pikepdf.PasswordError as exc:
        raise PdfPasswordError(
            f"Password required for {path.name}."
        ) from exc
    except pikepdf.PdfError as exc:
        raise PdfDocumentError(
            f"The PDF appears to be corrupt or unreadable: {path.name}"
        ) from exc


def _split_ranges_spec(spec: str, page_count: int) -> list[list[int]]:
    if not spec.strip():
        raise ValueError("Range spec is empty.")
    groups: list[list[int]] = []
    for seg in spec.split(","):
        seg = seg.strip()
        if not seg:
            continue
        m = _RANGE_RE.match(seg)
        if not m:
            raise ValueError(f"Invalid range segment: {seg!r}")
        start = int(m.group(1))
        end_str = m.group(2)
        if end_str is None:
            end = start
        elif end_str == "":
            end = page_count
        else:
            end = int(end_str)
        if start < 1 or end < start or end > page_count:
            raise ValueError(
                f"Range {seg!r} out of bounds for a {page_count}-page document."
            )
        groups.append(list(range(start - 1, end)))
    if not groups:
        raise ValueError("Range spec is empty.")
    return groups


def _write_subset(src: pikepdf.Pdf, indices: list[int], target: Path) -> None:
    out = pikepdf.Pdf.new()
    try:
        for i in indices:
            out.pages.append(src.pages[i])
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            out.save(str(tmp))
            _safe_replace(tmp, target)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
    finally:
        out.close()


def _safe_replace(tmp: Path, target: Path) -> Path:
    """Replace ``target`` with ``tmp``, falling back on a locked destination."""
    import os
    try:
        os.replace(str(tmp), str(target))
        return target
    except PermissionError:
        alt = target.with_name(f"{target.stem} (locked){target.suffix}")
        n = 1
        while alt.exists():
            alt = target.with_name(f"{target.stem} (locked {n}){target.suffix}")
            n += 1
        os.replace(str(tmp), str(alt))
        return alt
