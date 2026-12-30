"""Merge and Split dialogs for PDS."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pds.core.document import PdfDocumentError, PdfPasswordError
from pds.core.merge_split import (
    MergeInput,
    find_existing_outputs,
    parse_page_ranges,
)


class CompressionDialog(QDialog):
    """Choose an image resolution for loss-aware PDF compression."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Compress PDF")
        self.resize(420, 180)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Choose an image resolution. Text and vector graphics stay unchanged."
        ))
        self._resolution = QComboBox()
        self._resolution.addItem("Smallest (50 DPI)", 50)
        self._resolution.addItem("Compact (100 DPI)", 100)
        self._resolution.addItem("Compact / readable (150 DPI)", 150)
        self._resolution.addItem("Balanced / readable (200 DPI)", 200)
        self._resolution.addItem("High quality (250 DPI)", 250)
        self._resolution.addItem("High quality (300 DPI)", 300)
        self._resolution.setCurrentIndex(3)
        layout.addWidget(QLabel("Image resolution:"))
        layout.addWidget(self._resolution)
        layout.addWidget(QLabel(
            "Embedded images are resized and recompressed. 200 DPI is recommended "
            "for normal documents; 50 DPI is intended for drafts. Text-only PDFs "
            "may shrink only slightly with lossless compression."
        ))

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def resolution(self) -> int:
        return int(self._resolution.currentData())


# ------------------------------------------------------------------ merge
class MergeDialog(QDialog):
    """Pick PDFs from anywhere, reorder, optional per-file page range."""

    def __init__(self, parent: QWidget | None = None,
                 initial_paths: list[Path] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Merge PDFs")
        self.resize(720, 460)
        self._inputs: list[MergeInput] = []
        self._last_dir: str = ""
        self._out_user_edited = False

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Add PDFs to merge.  Drag rows to reorder."))

        self._table = QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels(["File", "Page range (optional)"])
        self._table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self._table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self._table.setDragEnabled(True)
        self._table.setAcceptDrops(True)
        self._table.setDropIndicatorShown(True)
        layout.addWidget(self._table, 1)

        btns = QHBoxLayout()
        add_btn = QPushButton("Add files\u2026")
        add_btn.clicked.connect(self._add_files)
        remove_btn = QPushButton("Remove selected")
        remove_btn.clicked.connect(self._remove_selected)
        up_btn = QPushButton("Move up")
        up_btn.clicked.connect(lambda: self._move_selected(-1))
        down_btn = QPushButton("Move down")
        down_btn.clicked.connect(lambda: self._move_selected(1))
        btns.addWidget(add_btn)
        btns.addWidget(remove_btn)
        btns.addStretch()
        btns.addWidget(up_btn)
        btns.addWidget(down_btn)
        layout.addLayout(btns)

        out_row = QHBoxLayout()
        out_row.addWidget(QLabel("Output file:"))
        self._out_edit = QLineEdit()
        self._out_edit.textEdited.connect(self._on_out_edited)
        out_row.addWidget(self._out_edit, 1)
        browse_btn = QPushButton("Browse\u2026")
        browse_btn.clicked.connect(self._choose_output)
        out_row.addWidget(browse_btn)
        layout.addLayout(out_row)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        box.accepted.connect(self._on_ok)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        # Seed with any initial paths (e.g. the currently open PDF).
        if initial_paths:
            self._add_paths(initial_paths)

    # ------------------------------------------------------------------ API
    def result_data(self) -> tuple[list[MergeInput], Path]:
        self._sync_inputs()
        return self._inputs, Path(self._out_edit.text().strip())

    # ------------------------------------------------------------------ slots
    def _on_out_edited(self, _text: str) -> None:
        self._out_user_edited = True

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Add PDFs",
            self._last_dir or "",
            "PDF Files (*.pdf);;All Files (*)",
        )
        if not paths:
            return
        self._last_dir = str(Path(paths[0]).parent)
        self._add_paths([Path(p) for p in paths])

    def _add_paths(self, paths: list[Path]) -> None:
        for p in paths:
            password = ""
            try:
                import pikepdf
                pikepdf.Pdf.open(str(p), password="")
            except pikepdf.PasswordError:
                pw, ok = QInputDialog.getText(
                    self, "Password required",
                    f"Password for {p.name}:",
                    echo=QInputDialog.EchoMode.Password,
                )
                if not ok:
                    continue
                password = pw
                # Validate the password immediately.
                try:
                    test = pikepdf.Pdf.open(str(p), password=password)
                    test.close()
                except Exception as exc:
                    QMessageBox.warning(
                        self, "Password", f"Wrong password for {p.name}: {exc}"
                    )
                    continue
            except Exception as exc:
                QMessageBox.warning(
                    self, "Merge", f"Cannot read {p.name}: {exc}"
                )
                continue
            self._inputs.append(MergeInput(path=p, password=password))
        self._refresh_table()
        self._suggest_output()

    def _suggest_output(self) -> None:
        if self._out_user_edited or not self._inputs:
            return
        first = self._inputs[0].path
        candidate = first.with_name(first.stem + "_merged.pdf")
        # Avoid colliding with any input.
        input_set = {inp.path.resolve() for inp in self._inputs}
        n = 1
        while candidate.resolve() in input_set or candidate.exists():
            candidate = first.with_name(f"{first.stem}_merged_{n}.pdf")
            n += 1
        self._out_edit.setText(str(candidate))

    def _remove_selected(self) -> None:
        rows = sorted(
            {idx.row() for idx in self._table.selectionModel().selectedRows()},
            reverse=True,
        )
        for r in rows:
            del self._inputs[r]
        self._refresh_table()
        self._suggest_output()

    def _move_selected(self, delta: int) -> None:
        rows = sorted({idx.row() for idx in self._table.selectionModel().selectedRows()})
        if not rows:
            return
        # Move selected rows by delta (positive = down).
        if delta > 0:
            rows = sorted(rows, reverse=True)
        for r in rows:
            new_r = r + delta
            if 0 <= new_r < len(self._inputs):
                self._inputs[r], self._inputs[new_r] = self._inputs[new_r], self._inputs[r]
        self._refresh_table()
        self._table.clearSelection()
        for r in sorted(rows):
            new_r = max(0, min(len(self._inputs) - 1, r + delta))
            self._table.selectRow(new_r)

    def _refresh_table(self) -> None:
        self._table.setRowCount(len(self._inputs))
        for row, inp in enumerate(self._inputs):
            self._table.setItem(row, 0, QTableWidgetItem(str(inp.path)))
            self._table.setItem(row, 1, QTableWidgetItem(inp.range_spec))

    def _sync_inputs(self) -> None:
        # Read back table order + range cells into ``_inputs``.
        new_inputs: list[MergeInput] = []
        for row in range(self._table.rowCount()):
            path_item = self._table.item(row, 0)
            spec_item = self._table.item(row, 1)
            path = Path(path_item.text()) if path_item else Path()
            spec = spec_item.text().strip() if spec_item else ""
            password = ""
            for old in self._inputs:
                if old.path == path:
                    password = old.password
                    break
            new_inputs.append(MergeInput(path=path, password=password, range_spec=spec))
        self._inputs = new_inputs

    def _choose_output(self) -> None:
        start = ""
        if self._inputs:
            start = str(self._inputs[0].path.parent)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save merged PDF", start, "PDF Files (*.pdf)"
        )
        if path:
            self._out_edit.setText(path)
            self._out_user_edited = True

    def _on_ok(self) -> None:
        self._sync_inputs()
        if not self._inputs:
            QMessageBox.warning(self, "Merge", "Add at least one PDF.")
            return
        out_text = self._out_edit.text().strip()
        if not out_text:
            QMessageBox.warning(self, "Merge", "Choose an output file.")
            return
        out = Path(out_text)
        input_set = {inp.path.resolve() for inp in self._inputs}
        if out.resolve() in input_set:
            # Auto-suggest a non-colliding name.
            first = self._inputs[0].path
            suggested = first.with_name(first.stem + "_merged.pdf")
            n = 1
            while suggested.resolve() in input_set or suggested.exists():
                suggested = first.with_name(f"{first.stem}_merged_{n}.pdf")
                n += 1
            self._out_edit.setText(str(suggested))
            QMessageBox.information(
                self, "Output renamed",
                f"Output would overwrite an input file. Using:\n{suggested}"
            )
            self._out_user_edited = True
            return
        # Validate each range spec.
        for inp in self._inputs:
            if not inp.range_spec.strip():
                continue
            try:
                import pikepdf
                pdf = pikepdf.Pdf.open(str(inp.path), password=inp.password)
                try:
                    n = len(pdf.pages)
                finally:
                    pdf.close()
            except Exception as exc:
                QMessageBox.critical(self, "Merge",
                                     f"Could not read {inp.path.name}: {exc}")
                return
            try:
                parse_page_ranges(inp.range_spec, n)
            except ValueError as exc:
                QMessageBox.warning(self, "Invalid range",
                                    f"{inp.path.name}: {exc}")
                return
        if out.exists():
            reply = QMessageBox.question(
                self, "Overwrite?",
                f"{out.name} already exists. Overwrite?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self.accept()


# ------------------------------------------------------------------ split
class SplitDialog(QDialog):
    MODE_RANGES = "ranges"
    MODE_EVERY_N = "every_n"
    MODE_EACH = "each"

    def __init__(self, source: Path, page_count: int,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Split {source.name}")
        self.resize(560, 360)
        self._source = source
        self._page_count = page_count
        self._mode = self.MODE_RANGES

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Source: {source.name} ({page_count} pages)"))

        self._ranges_radio = QRadioButton("Split by ranges (e.g. 1-3,5,8-)")
        self._ranges_radio.setChecked(True)
        self._ranges_edit = QLineEdit()
        self._ranges_edit.setPlaceholderText("1-3,5,8-")
        layout.addWidget(self._ranges_radio)
        layout.addWidget(self._ranges_edit)

        self._every_radio = QRadioButton("Split every N pages")
        self._n_spin = QSpinBox()
        self._n_spin.setMinimum(1)
        self._n_spin.setValue(1)
        self._n_spin.setMaximum(max(1, page_count))
        layout.addWidget(self._every_radio)
        layout.addWidget(self._n_spin)

        self._each_radio = QRadioButton("One file per page")
        layout.addWidget(self._each_radio)

        self._group = QButtonGroup(self)
        self._group.addButton(self._ranges_radio)
        self._group.addButton(self._every_radio)
        self._group.addButton(self._each_radio)
        self._ranges_radio.toggled.connect(self._on_mode_changed)
        self._every_radio.toggled.connect(self._on_mode_changed)
        self._each_radio.toggled.connect(self._on_mode_changed)

        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel("Output folder:"))
        self._folder_edit = QLineEdit()
        folder_row.addWidget(self._folder_edit, 1)
        browse_btn = QPushButton("Browse\u2026")
        browse_btn.clicked.connect(self._choose_folder)
        folder_row.addWidget(browse_btn)
        layout.addLayout(folder_row)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Name pattern:"))
        self._name_edit = QLineEdit()
        name_row.addWidget(self._name_edit, 1)
        layout.addLayout(name_row)

        self._hint = QLabel(
            "Placeholders: {start}, {end}, {index}, {page}. '.pdf' is appended if missing."
        )
        self._hint.setStyleSheet("color: #666;")
        layout.addWidget(self._hint)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        box.accepted.connect(self._on_ok)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        self._on_mode_changed()

    def _on_mode_changed(self) -> None:
        if self._ranges_radio.isChecked():
            self._mode = self.MODE_RANGES
            self._name_edit.setText("pages_{start}-{end}")
            self._ranges_edit.setEnabled(True)
            self._n_spin.setEnabled(False)
        elif self._every_radio.isChecked():
            self._mode = self.MODE_EVERY_N
            self._name_edit.setText("part_{index}")
            self._ranges_edit.setEnabled(False)
            self._n_spin.setEnabled(True)
        else:
            self._mode = self.MODE_EACH
            self._name_edit.setText("page_{page}")
            self._ranges_edit.setEnabled(False)
            self._n_spin.setEnabled(False)

    def _choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose output folder")
        if d:
            self._folder_edit.setText(d)

    def _on_ok(self) -> None:
        folder = self._folder_edit.text().strip()
        if not folder:
            QMessageBox.warning(self, "Split", "Choose an output folder.")
            return
        if self._mode == self.MODE_RANGES:
            spec = self._ranges_edit.text().strip()
            if not spec:
                QMessageBox.warning(self, "Split", "Enter a range spec.")
                return
            try:
                from pds.core.merge_split import _split_ranges_spec
                _split_ranges_spec(spec, self._page_count)
            except ValueError as exc:
                QMessageBox.warning(self, "Invalid range", str(exc))
                return
        try:
            existing = self._preview_existing(Path(folder))
        except Exception:
            existing = []
        if existing:
            reply = QMessageBox.question(
                self, "Overwrite?",
                f"{len(existing)} file(s) already exist in the folder. Overwrite?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self.accept()

    def _preview_existing(self, folder: Path) -> list[Path]:
        name = self._name_edit.text().strip() or "page_{index}"
        candidates: list[Path] = []
        if self._mode == self.MODE_RANGES:
            from pds.core.merge_split import _split_ranges_spec
            groups = _split_ranges_spec(self._ranges_edit.text().strip(),
                                        self._page_count)
            for idx, indices in enumerate(groups, start=1):
                fname = name.format(start=indices[0] + 1, end=indices[-1] + 1, index=idx)
                if not fname.lower().endswith(".pdf"):
                    fname += ".pdf"
                candidates.append(folder / fname)
        elif self._mode == self.MODE_EVERY_N:
            n = self._n_spin.value()
            part = 1
            for start in range(0, self._page_count, n):
                indices = list(range(start, min(start + n, self._page_count)))
                fname = name.format(index=part, start=indices[0] + 1, end=indices[-1] + 1)
                if not fname.lower().endswith(".pdf"):
                    fname += ".pdf"
                candidates.append(folder / fname)
                part += 1
        else:
            for i in range(self._page_count):
                fname = name.format(page=i + 1, index=i + 1)
                if not fname.lower().endswith(".pdf"):
                    fname += ".pdf"
                candidates.append(folder / fname)
        return find_existing_outputs(candidates)

    def run_split(self, password: str = "") -> list[Path]:
        from pds.core.merge_split import (
            split_each_page,
            split_every_n,
            split_ranges,
        )
        folder = Path(self._folder_edit.text().strip())
        name = self._name_edit.text().strip()
        if self._mode == self.MODE_RANGES:
            return split_ranges(self._source, folder,
                                self._ranges_edit.text().strip(),
                                name_pattern=name or "pages_{start}-{end}",
                                password=password)
        if self._mode == self.MODE_EVERY_N:
            return split_every_n(self._source, folder, self._n_spin.value(),
                                 name_pattern=name or "part_{index}",
                                 password=password)
        return split_each_page(self._source, folder,
                               name_pattern=name or "page_{page}",
                               password=password)
