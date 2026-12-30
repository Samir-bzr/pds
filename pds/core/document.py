"""Document core for PDS."""

from __future__ import annotations

import io
from pathlib import Path

import pikepdf
from PIL import Image


def _safe_replace(tmp, target):
    """Replace ``target`` with ``tmp``, falling back to a sibling name
    on PermissionError (Windows WinError 5 when the destination is open
    in another program)."""
    import os
    from pathlib import Path as _Path
    tmp = _Path(tmp)
    target = _Path(target)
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


class PdfDocumentError(Exception):
    """Base error for document operations."""


class PdfPasswordError(PdfDocumentError):
    """Raised when a password is required or incorrect."""


class PdfDocument:
    """A PDF document with undo/redo for page edits."""

    def __init__(self, path: str | Path, password: str = "") -> None:
        self._path = Path(path)
        if not self._path.exists():
            raise PdfDocumentError(f"File not found: {self._path}")
        if not self._path.is_file():
            raise PdfDocumentError(f"Not a file: {self._path}")

        try:
            self._pdf = pikepdf.Pdf.open(str(self._path), password=password)
        except pikepdf.PasswordError as exc:
            raise PdfPasswordError(
                "This PDF is encrypted and requires a password."
            ) from exc
        except pikepdf.PdfError as exc:
            raise PdfDocumentError(
                "The PDF appears to be corrupt or unreadable."
            ) from exc

        self._dirty = False
        self._undo_stack: list[bytes] = []
        self._redo_stack: list[bytes] = []
        self._undo_stack.append(self._capture())

    @property
    def path(self) -> Path:
        return self._path

    @property
    def is_encrypted(self) -> bool:
        return bool(self._pdf.is_encrypted)

    @property
    def page_count(self) -> int:
        return len(self._pdf.pages)

    @property
    def dirty(self) -> bool:
        return self._dirty

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 1

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def page_size(self, index: int) -> tuple[float, float]:
        self._check_index(index)
        page = self._pdf.pages[index]
        box = page.mediabox
        w = float(box[2]) - float(box[0])
        h = float(box[3]) - float(box[1])
        rot = int(page.rotation) % 360
        if rot in (90, 270):
            w, h = h, w
        return w, h

    def orientation_of(self, index: int) -> str:
        w, h = self.page_size(index)
        if abs(w - h) < 0.5:
            return "square"
        return "portrait" if h > w else "landscape"

    def rotate_pages(self, indices: list[int], angle: int) -> None:
        if angle % 90 != 0:
            raise ValueError("angle must be a multiple of 90")
        for idx in indices:
            self._check_index(idx)
        self._push_snapshot()
        for idx in indices:
            self._pdf.pages[idx].rotate(angle, relative=True)
        self._dirty = True

    def rotate_all(self, angle: int) -> None:
        self.rotate_pages(list(range(self.page_count)), angle)

    def orient_document(self, target: str, direction: str = "cw",
                        indices: list[int] | None = None) -> int:
        if target not in ("portrait", "landscape"):
            raise ValueError('target must be "portrait" or "landscape"')
        if direction not in ("cw", "ccw"):
            raise ValueError('direction must be "cw" or "ccw"')

        pages = list(range(self.page_count)) if indices is None else list(indices)
        for idx in pages:
            self._check_index(idx)

        to_rotate: list[int] = []
        for idx in pages:
            cur = self.orientation_of(idx)
            effective = "portrait" if cur == "square" else cur
            if effective != target:
                to_rotate.append(idx)

        if not to_rotate:
            return 0

        self._push_snapshot()
        for idx in to_rotate:
            page = self._pdf.pages[idx]
            rot = int(page.rotation) % 360
            if rot in (90, 270):
                angle = -90 if direction == "cw" else 90
            else:
                angle = 90 if direction == "cw" else -90
            page.rotate(angle, relative=True)
        self._dirty = True
        return len(to_rotate)

    def delete_pages(self, indices: list[int]) -> None:
        for idx in indices:
            self._check_index(idx)
        self._push_snapshot()
        for idx in sorted(set(indices), reverse=True):
            del self._pdf.pages[idx]
        self._dirty = True

    def move_page(self, from_index: int, to_index: int) -> None:
        self._check_index(from_index)
        self._check_index(to_index)
        if from_index == to_index:
            return
        self._push_snapshot()
        page = self._pdf.pages[from_index]
        del self._pdf.pages[from_index]
        self._pdf.pages.insert(to_index, page)
        self._dirty = True

    def append_from(self, other: "PdfDocument", indices: list[int] | None = None) -> None:
        if other is self:
            raise PdfDocumentError("Cannot merge a document with itself.")
        src_pages = list(other._pdf.pages)
        if indices is None:
            chosen = src_pages
        else:
            for i in indices:
                if not 0 <= i < len(src_pages):
                    raise IndexError(f"Source page index {i} out of range")
            chosen = [src_pages[i] for i in indices]
        self._push_snapshot()
        for page in chosen:
            self._pdf.pages.append(page)
        self._dirty = True

    def extract_to(self, indices: list[int], path: str | Path) -> None:
        target = Path(path)
        if target.resolve() == self._path.resolve():
            raise PdfDocumentError("Refusing to overwrite the input file.")
        out = pikepdf.Pdf.new()
        for i in indices:
            self._check_index(i)
            out.pages.append(self._pdf.pages[i])
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            out.save(str(tmp))
            _safe_replace(tmp, target)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            out.close()

    def undo(self) -> bool:
        if len(self._undo_stack) <= 1:
            return False
        self._redo_stack.append(self._capture())
        self._undo_stack.pop()
        self._restore(self._undo_stack[-1])
        self._dirty = True
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        snapshot = self._redo_stack.pop()
        self._undo_stack.append(snapshot)
        self._restore(snapshot)
        self._dirty = True
        return True

    def save_as(self, path: str | Path) -> Path:
        target = Path(path)
        if target.resolve() == self._path.resolve():
            raise PdfDocumentError(
                "Refusing to overwrite the input file. Choose a different path."
            )
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            self._pdf.save(str(tmp))
            written = _safe_replace(tmp, target)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        self._dirty = False
        return written

    def save(self) -> None:
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        try:
            self._pdf.save(str(tmp))
            _safe_replace(tmp, self._path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        self._dirty = False

    # ------------------------------------------------------------------ compress
    def compress_as(self, path: str | Path, image_dpi: int = 200) -> int:
        """Write an optimized copy to ``path``.

        Runs DPI descent passes until the file shrinks by 30% or the
        lowest DPI (50) is reached.  Never writes a larger file than the
        input.  Returns the number of recompressed images in the written
        pass.
        """
        target = Path(path)
        if target.resolve() == self._path.resolve():
            raise PdfDocumentError(
                "Refusing to overwrite the input file. Choose a different path."
            )
        if image_dpi not in (50, 100, 150, 200, 250, 300):
            raise ValueError(
                "Resolution must be 50, 100, 150, 200, 250, or 300 DPI"
            )

        original_bytes = self.to_bytes()
        original_size = len(original_bytes)

        # DPI descent: try the requested DPI first, then halve until 50.
        dpis: list[int] = [image_dpi]
        d = image_dpi
        while d > 50:
            d = max(50, d // 2)
            if d not in dpis:
                dpis.append(d)

        best_bytes: bytes | None = None
        best_count = 0
        best_ratio = 1.0

        for dpi in dpis:
            data, count = self._compress_pass(original_bytes, dpi)
            ratio = len(data) / max(original_size, 1)
            if best_bytes is None or ratio < best_ratio:
                best_bytes = data
                best_count = count
                best_ratio = ratio
            if ratio <= 0.70:
                # Achieved 30% reduction — good enough, stop.
                break

        if best_bytes is None or len(best_bytes) >= original_size:
            best_bytes = original_bytes
            best_count = 0

        target.write_bytes(best_bytes)
        return best_count

    def _compress_pass(self, pdf_bytes: bytes, dpi: int) -> tuple[bytes, int]:
        src = pikepdf.Pdf.open(io.BytesIO(pdf_bytes))
        try:
            image_count = self._recompress_images(src, dpi)

            try:
                if "/Metadata" in src.Root:
                    del src.Root["/Metadata"]
            except Exception:
                pass
            try:
                if "/PieceInfo" in src.docinfo:
                    del src.docinfo["/PieceInfo"]
            except Exception:
                pass

            try:
                src.remove_unreferenced_resources()
            except Exception:
                pass

            buf = io.BytesIO()
            src.save(
                buf,
                compress_streams=True,
                object_stream_mode=pikepdf.ObjectStreamMode.generate,
                stream_decode_level=pikepdf.StreamDecodeLevel.generalized,
                normalize_content=False,
                linearize=False,
                recompress_flate=True,
            )
            return buf.getvalue(), image_count
        finally:
            src.close()

    @staticmethod
    def _recompress_images(pdf: pikepdf.Pdf, target_dpi: int) -> int:
        """Recompress every image XObject in ``pdf`` in place.

        Each image is resized to fit the page at ``target_dpi`` and encoded
        with the smallest of: JPEG q=55, q=70, q=82, or lossless Flate.
        Tiny images (< 64x64) and stencil masks are left alone.
        """
        processed: set[int] = set()
        recompressed = 0

        # Precompute page dimensions for the common case where an image
        # lives in a page's own /Resources.
        page_dims: dict[int, tuple[float, float]] = {}
        for page in pdf.pages:
            try:
                w = float(page.mediabox[2]) - float(page.mediabox[0])
                h = float(page.mediabox[3]) - float(page.mediabox[1])
                page_dims[id(page.Resources)] = (w, h)
            except Exception:
                continue

        def process_resources(resources, page_w: float, page_h: float) -> None:
            nonlocal recompressed
            if resources is None:
                return
            try:
                xobjects = resources.XObject
            except (AttributeError, TypeError):
                return
            for name, obj in list(xobjects.items()):
                try:
                    subtype = obj.get("/Subtype")
                    if subtype == "/Form":
                        process_resources(obj.Resources, page_w, page_h)
                        continue
                    if subtype != "/Image":
                        continue
                    identity = id(obj)
                    if identity in processed:
                        continue
                    processed.add(identity)

                    width = int(obj.get("/Width", 0))
                    height = int(obj.get("/Height", 0))
                    if width <= 0 or height <= 0:
                        continue
                    if width * height < 64 * 64:
                        continue
                    if obj.get("/ImageMask") is True:
                        continue

                    try:
                        pil = pikepdf.PdfImage(obj).as_pil_image()
                    except Exception:
                        continue

                    max_w = max(1, int(page_w / 72.0 * target_dpi))
                    max_h = max(1, int(page_h / 72.0 * target_dpi))
                    scale = min(1.0, max_w / width, max_h / height)
                    if scale < 1.0:
                        new_w = max(1, int(width * scale))
                        new_h = max(1, int(height * scale))
                        pil = pil.resize((new_w, new_h), Image.Resampling.LANCZOS)

                    if pil.mode not in ("RGB", "L", "CMYK"):
                        pil = pil.convert("RGB")

                    cs = (
                        "/DeviceCMYK" if pil.mode == "CMYK"
                        else "/DeviceGray" if pil.mode == "L"
                        else "/DeviceRGB"
                    )

                    # Candidate encodings; pick the smallest.
                    candidates: list[tuple[int, bytes, str, str]] = []
                    for q in (55, 70, 82):
                        buf = io.BytesIO()
                        pil.save(buf, format="JPEG", quality=q,
                                 optimize=True, progressive=True)
                        data = buf.getvalue()
                        candidates.append((len(data), data, "/DCTDecode", cs))

                    # Lossless alternative for small images where DCT
                    # would inflate the file.
                    try:
                        small_buf = io.BytesIO()
                        pil.save(small_buf, format="PNG", optimize=True)
                        png_data = small_buf.getvalue()
                        if len(png_data) < 500 * 1024:
                            candidates.append(
                                (len(png_data), png_data, "/FlateDecode", cs)
                            )
                    except Exception:
                        pass

                    if not candidates:
                        continue
                    best_size, best_bytes, best_filter, best_cs = min(
                        candidates, key=lambda c: c[0]
                    )

                    stream = pikepdf.Stream(pdf, best_bytes)
                    stream.Type = pikepdf.Name("/XObject")
                    stream.Subtype = pikepdf.Name("/Image")
                    stream.Width = pil.width
                    stream.Height = pil.height
                    stream.BitsPerComponent = 8
                    stream.ColorSpace = pikepdf.Name(best_cs)
                    stream.Filter = pikepdf.Name(best_filter)
                    xobjects[name] = stream
                    recompressed += 1
                except Exception:
                    continue

        for page in pdf.pages:
            try:
                resources = page.Resources
            except AttributeError:
                resources = None
            page_w, page_h = page_dims.get(id(resources), (612.0, 792.0))
            process_resources(resources, page_w, page_h)
        return recompressed

    def to_bytes(self) -> bytes:
        buf = io.BytesIO()
        self._pdf.save(buf)
        return buf.getvalue()

    def close(self) -> None:
        self._pdf.close()

    def _check_index(self, index: int) -> None:
        if not 0 <= index < self.page_count:
            raise IndexError(
                f"Page index {index} out of range (0..{self.page_count - 1})"
            )

    def _capture(self) -> bytes:
        buf = io.BytesIO()
        self._pdf.save(buf)
        return buf.getvalue()

    def _restore(self, snapshot: bytes) -> None:
        self._pdf.close()
        self._pdf = pikepdf.Pdf.open(io.BytesIO(snapshot))

    def _push_snapshot(self) -> None:
        self._undo_stack.append(self._capture())
        self._redo_stack.clear()



