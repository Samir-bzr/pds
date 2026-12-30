"""Main window for PDS."""

from __future__ import annotations

import io
from pathlib import Path

import pypdfium2 as pdfium
from PySide6.QtCore import QSettings, QThreadPool, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtGui import (
    QAction,
    QDragEnterEvent,
    QDropEvent,
    QImage,
    QKeySequence,
    QPainter,
)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolBar,
    QWidget,
)

import logging

from pds.core.document import PdfDocument, PdfDocumentError, PdfPasswordError
from pds.core.logging_setup import setup_logging
from pds.core.merge_split import MergeInput, merge
from pds.core.pdfium_lock import PDFIUM_LOCK
from pds.ui.dialogs import CompressionDialog, MergeDialog, SplitDialog
from pds.ui.viewer import PdfViewer
from pds.workers import Worker

MAX_RECENT = 10


class MainWindow(QMainWindow):
    """PDS main window."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PDS")
        self.resize(1200, 800)
        self.setAcceptDrops(True)

        self._settings = QSettings("PDS", "PDS")
        self._pool = QThreadPool.globalInstance()
        self._current_worker: Worker | None = None
        self._current_path: Path | None = None
        self._document: PdfDocument | None = None
        self._log = setup_logging()

        self._build_central()
        self._build_actions()
        self._build_menus()
        self._build_action_bar()
        self._build_status_bar()
        self._restore_settings()
        self._refresh_recent_menu()
        self._update_edit_actions()

    def _build_central(self) -> None:
        self._viewer = PdfViewer()
        self.setCentralWidget(self._viewer)

    def _build_actions(self) -> None:
        self._act_open = QAction("&Open\u2026", self)
        self._act_open.setShortcut(QKeySequence.StandardKey.Open)
        self._act_open.triggered.connect(self._on_open_dialog)

        self._act_save = QAction("&Save", self)
        self._act_save.setShortcut(QKeySequence.StandardKey.Save)
        self._act_save.triggered.connect(self._on_save)

        self._act_save_as = QAction("Save &As\u2026", self)
        self._act_save_as.triggered.connect(self._on_save_as)

        self._act_print = QAction("&Print\u2026", self)
        self._act_print.setShortcut(QKeySequence.StandardKey.Print)
        self._act_print.triggered.connect(self._on_print)

        self._act_merge = QAction("&Merge\u2026", self)
        self._act_merge.triggered.connect(self._on_merge)

        self._act_split = QAction("&Split\u2026", self)
        self._act_split.triggered.connect(self._on_split)

        self._act_compress = QAction("&Compress\u2026", self)
        self._act_compress.triggered.connect(self._on_compress)

        self._act_exit = QAction("E&xit", self)
        self._act_exit.setShortcut(QKeySequence("Ctrl+Q"))
        self._act_exit.triggered.connect(self.close)

        self._act_clear_recent = QAction("Clear Recent Files", self)
        self._act_clear_recent.triggered.connect(self._clear_recent)

        self._act_undo = QAction("&Undo", self)
        self._act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        self._act_undo.triggered.connect(self._on_undo)

        self._act_redo = QAction("&Redo", self)
        self._act_redo.setShortcut(QKeySequence.StandardKey.Redo)
        self._act_redo.triggered.connect(self._on_redo)

        self._act_delete = QAction("&Delete Pages", self)
        self._act_delete.setShortcut(QKeySequence("Del"))
        self._act_delete.triggered.connect(self._delete_pages)

        self._act_about = QAction("&About PDS", self)
        self._act_about.setShortcut(QKeySequence("F1"))
        self._act_about.triggered.connect(self._on_about)

    def _build_menus(self) -> None:
        mb = self.menuBar()

        file_menu = mb.addMenu("&File")
        file_menu.addAction(self._act_open)
        self._recent_menu = file_menu.addMenu("Open &Recent")
        file_menu.addSeparator()
        file_menu.addAction(self._act_save)
        file_menu.addAction(self._act_save_as)
        file_menu.addAction(self._act_print)
        file_menu.addSeparator()
        file_menu.addAction(self._act_merge)
        file_menu.addAction(self._act_split)
        file_menu.addAction(self._act_compress)
        file_menu.addSeparator()
        file_menu.addAction(self._act_clear_recent)
        file_menu.addSeparator()
        file_menu.addAction(self._act_exit)

        edit_menu = mb.addMenu("&Edit")
        edit_menu.addAction(self._act_undo)
        edit_menu.addAction(self._act_redo)
        edit_menu.addSeparator()
        edit_menu.addAction(self._act_delete)

        theme_menu = mb.addMenu("&Theme")
        theme_menu.addAction("Vertical (Portrait)", lambda: self._orient("portrait", "cw"))
        theme_menu.addAction("Horizontal (Landscape)", lambda: self._orient("landscape", "cw"))

        tools_menu = mb.addMenu("&Tools")
        self._build_tools_menu(tools_menu)

        help_menu = mb.addMenu("&Help")
        help_menu.addAction(self._act_about)

    def _build_tools_menu(self, tools_menu: QMenu) -> None:
        sel_menu = tools_menu.addMenu("Rotate &Selected")
        sel_menu.addAction("90\u00b0 CW", lambda: self._rotate_pages(90))
        sel_menu.addAction("90\u00b0 CCW", lambda: self._rotate_pages(-90))
        sel_menu.addAction("180\u00b0", lambda: self._rotate_pages(180))

        all_menu = tools_menu.addMenu("Rotate &All Pages")
        all_menu.addAction("90\u00b0 CW", lambda: self._rotate_all(90))
        all_menu.addAction("90\u00b0 CCW", lambda: self._rotate_all(-90))
        all_menu.addAction("180\u00b0", lambda: self._rotate_all(180))

        tools_menu.addSeparator()

        portrait_menu = tools_menu.addMenu("Make All &Portrait")
        portrait_menu.addAction("Clockwise", lambda: self._orient("portrait", "cw"))
        portrait_menu.addAction("Counter-clockwise", lambda: self._orient("portrait", "ccw"))

        landscape_menu = tools_menu.addMenu("Make All &Landscape")
        landscape_menu.addAction("Clockwise", lambda: self._orient("landscape", "cw"))
        landscape_menu.addAction("Counter-clockwise", lambda: self._orient("landscape", "ccw"))

        tools_menu.addSeparator()

        sel_p = tools_menu.addMenu("Make Selected &Portrait")
        sel_p.addAction("Clockwise", lambda: self._orient_selected("portrait", "cw"))
        sel_p.addAction("Counter-clockwise", lambda: self._orient_selected("portrait", "ccw"))

        sel_l = tools_menu.addMenu("Make Selected &Landscape")
        sel_l.addAction("Clockwise", lambda: self._orient_selected("landscape", "cw"))
        sel_l.addAction("Counter-clockwise", lambda: self._orient_selected("landscape", "ccw"))

    def _build_action_bar(self) -> None:
        band = QWidget()
        layout = QHBoxLayout(band)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.setSpacing(4)

        self._btn_split = QPushButton("Split")
        self._btn_split.clicked.connect(self._on_split)
        layout.addWidget(self._btn_split)

        self._btn_merge = QPushButton("Merge")
        self._btn_merge.clicked.connect(self._on_merge)
        layout.addWidget(self._btn_merge)

        self._btn_compress = QPushButton("Compress")
        self._btn_compress.clicked.connect(self._on_compress)
        layout.addWidget(self._btn_compress)

        layout.addStretch(1)

        self._btn_print = QPushButton("\U0001f5a8 Print")
        self._btn_print.setToolTip("Print\u2026 (Ctrl+P)")
        self._btn_print.clicked.connect(self._on_print)
        layout.addWidget(self._btn_print)

        self._btn_save = QPushButton("\U0001f4be Save")
        self._btn_save.setToolTip("Save (Ctrl+S)")
        self._btn_save.clicked.connect(self._on_save)
        layout.addWidget(self._btn_save)

        self._btn_rot_ccw = QPushButton("\u21ba")
        self._btn_rot_ccw.setToolTip("Rotate selected pages left")
        self._btn_rot_ccw.clicked.connect(lambda: self._rotate_pages(-90))
        layout.addWidget(self._btn_rot_ccw)

        self._btn_rot_cw = QPushButton("\u21bb")
        self._btn_rot_cw.setToolTip("Rotate selected pages right")
        self._btn_rot_cw.clicked.connect(lambda: self._rotate_pages(90))
        layout.addWidget(self._btn_rot_cw)

        self._btn_rot_180 = QPushButton("180\u00b0")
        self._btn_rot_180.setToolTip("Rotate selected pages 180 degrees")
        self._btn_rot_180.clicked.connect(lambda: self._rotate_pages(180))
        layout.addWidget(self._btn_rot_180)

        self._btn_undo = QPushButton("Undo")
        self._btn_undo.clicked.connect(self._on_undo)
        layout.addWidget(self._btn_undo)

        self._btn_redo = QPushButton("Redo")
        self._btn_redo.clicked.connect(self._on_redo)
        layout.addWidget(self._btn_redo)

        self._btn_delete = QPushButton("Delete")
        self._btn_delete.clicked.connect(self._delete_pages)
        layout.addWidget(self._btn_delete)

        tb = QToolBar("Quick")
        tb.setMovable(False)
        tb.addWidget(band)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        self._quick_toolbar = tb
        self._quick_band = band
    def _build_status_bar(self) -> None:
        self._status_label = QLabel("Ready")
        self.statusBar().addWidget(self._status_label, 1)

    def _restore_settings(self) -> None:
        geo = self._settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)

    def _save_settings(self) -> None:
        self._settings.setValue("geometry", self.saveGeometry())

    def _recent_files(self) -> list[str]:
        value = self._settings.value("recentFiles", [])
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(v) for v in value if v]
        return []

    def _set_recent_files(self, files: list[str]) -> None:
        self._settings.setValue("recentFiles", files[:MAX_RECENT])

    def _add_recent(self, path: Path) -> None:
        files = [f for f in self._recent_files() if Path(f) != path]
        files.insert(0, str(path))
        self._set_recent_files(files)
        self._refresh_recent_menu()

    def _clear_recent(self) -> None:
        self._set_recent_files([])
        self._refresh_recent_menu()

    def _refresh_recent_menu(self) -> None:
        self._recent_menu.clear()
        files = self._recent_files()
        if not files:
            empty = self._recent_menu.addAction("(no recent files)")
            empty.setEnabled(False)
            return
        for f in files:
            act = self._recent_menu.addAction(f)
            act.triggered.connect(
                lambda checked=False, p=f: self._open_path(Path(p))
            )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith(".pdf"):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.suffix.lower() == ".pdf":
                    self._open_path(path)
                    event.acceptProposedAction()
                    return
        event.ignore()

    def closeEvent(self, event) -> None:
        if not self._confirm_discard_unsaved():
            event.ignore()
            return
        if self._current_worker is not None:
            self._current_worker.cancel()
        self._pool.waitForDone(3000)
        if self._document is not None:
            self._document.close()
            self._document = None
        self._save_settings()
        super().closeEvent(event)

    def _confirm_discard_unsaved(self) -> bool:
        """Prompt the user to save unsaved changes."""
        if self._document is None or not self._document.dirty:
            return True
        reply = QMessageBox.question(
            self,
            "Unsaved changes",
            f"{self._document.path.name} has unsaved changes. Save before closing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Cancel:
            return False
        if reply == QMessageBox.StandardButton.Save:
            try:
                self._document.save()
            except Exception as exc:
                self._log.error("Save on close failed: %s", exc)
                QMessageBox.critical(self, "Save failed", str(exc))
                return False
        return True

    def _on_open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open PDF", "", "PDF Files (*.pdf);;All Files (*)"
        )
        if path:
            self._open_path(Path(path))

    def _on_btn_print(self) -> None:
        if self._document is None:
            QMessageBox.information(self, "Print", "Open a PDF first.")
            return
        self._on_print()

    def _on_btn_save(self) -> None:
        if self._document is None:
            QMessageBox.information(self, "Save", "Open a PDF first.")
            return
        self._on_save()

    def _on_save(self) -> None:
        if self._document is None:
            return
        try:
            self._document.save()
        except Exception as exc:
            QMessageBox.critical(
                self, "Save failed",
                f"Could not save {self._document.path.name}.\n\n"
                f"{exc}\n\n"
                f"If the file is open in another program (Adobe Reader, browser, "
                f"another PDF viewer, antivirus scan), close it and try again.",
            )
            return
        self._status_label.setText(f"Saved {self._document.path.name}.")

    def _on_save_as(self) -> None:
        if self._document is None:
            return
        output, _ = QFileDialog.getSaveFileName(
            self,
            "Save PDF As",
            str(self._document.path),
            "PDF Files (*.pdf);;All Files (*)",
        )
        if not output:
            return
        target = Path(output)
        if target.resolve() == self._document.path.resolve():
            try:
                self._document.save()
            except Exception as exc:
                QMessageBox.critical(self, "Save failed", str(exc))
            return
        try:
            saved = self._document.save_as(target)
        except Exception as exc:
            QMessageBox.critical(
                self, "Save failed",
                f"Could not save to {target.name}.\n\n"
                f"{exc}\n\n"
                f"If the file is open in another program, close it and try again.",
            )
            return
        self._status_label.setText(f"Saved as {target.name}.")

    def _on_print(self) -> None:
        if self._document is None:
            QMessageBox.information(self, "Print", "Open a PDF first.")
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        try:
            pdf_bytes = self._document.to_bytes()
            painter = QPainter(printer)
            with PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(io.BytesIO(pdf_bytes))
                try:
                    for index in range(len(pdf)):
                        if index > 0:
                            if not printer.newPage():
                                raise RuntimeError("Printer could not create a new page.")
                        page = pdf[index]
                        try:
                            scale = printer.resolution() / 72.0
                            bitmap = page.render(scale=scale)
                            pil_image = bitmap.to_pil().convert("RGBA")
                            data = pil_image.tobytes("raw", "RGBA")
                            image = QImage(
                                data,
                                pil_image.width,
                                pil_image.height,
                                pil_image.width * 4,
                                QImage.Format.Format_RGBA8888,
                            ).copy()
                            rect = painter.viewport()
                            target = rect
                            image_ratio = image.width() / image.height()
                            page_ratio = rect.width() / rect.height()
                            if image_ratio > page_ratio:
                                target.setHeight(
                                    max(1, int(rect.width() / image_ratio))
                                )
                            else:
                                target.setWidth(
                                    max(1, int(rect.height() * image_ratio))
                                )
                            target.moveCenter(painter.viewport().center())
                            painter.drawImage(target, image)
                        finally:
                            page.close()
                finally:
                    pdf.close()
            painter.end()
        except Exception as exc:
            QMessageBox.critical(self, "Print failed", str(exc))

    # ------------------------------------------------------------- merge
    def _on_merge(self) -> None:
        initial = [self._document.path] if self._document is not None else []
        dlg = MergeDialog(self, initial_paths=initial)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        inputs, out = dlg.result_data()
        self._status_label.setText(f"Merging {len(inputs)} file(s)\u2026")
        worker = Worker(lambda reporter, ins=inputs, o=out:
                        self._run_merge(ins, o, reporter))
        worker.signals.result.connect(self._on_merge_done)
        worker.signals.error.connect(self._on_merge_error)
        worker.signals.finished.connect(lambda: None)
        self._pool.start(worker)

    @staticmethod
    def _run_merge(inputs: list[MergeInput], out: Path, reporter) -> int:
        reporter.report(10, "Merging\u2026")
        n = merge(inputs, out)
        reporter.report(100, "Done")
        return n

    def _on_merge_done(self, total: object) -> None:
        self._status_label.setText(f"Merged into {total} page(s).")
        QMessageBox.information(self, "Merge done",
                                f"Merged successfully ({total} pages).")

    def _on_merge_error(self, trace: str) -> None:
        self._log.error("Merge failed: %s", trace)
        QMessageBox.critical(self, "Merge failed", trace)

    # ------------------------------------------------------------- split
    def _on_split(self) -> None:
        if self._document is None:
            QMessageBox.information(self, "Split", "Open a PDF first.")
            return
        dlg = SplitDialog(self._document.path, self._document.page_count, self)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        try:
            written = dlg.run_split()
        except Exception as exc:
            QMessageBox.critical(self, "Split failed", str(exc))
            return
        self._status_label.setText(f"Wrote {len(written)} file(s).")
        QMessageBox.information(
            self, "Split done",
            f"Wrote {len(written)} file(s)."
        )

    def _on_compress(self) -> None:
        if self._document is None:
            QMessageBox.information(self, "Compress", "Open a PDF first.")
            return
        dialog = CompressionDialog(self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        dpi = dialog.resolution()
        default = self._document.path.with_name(
            f"{self._document.path.stem}_compressed.pdf"
        )
        output, _ = QFileDialog.getSaveFileName(
            self,
            "Save compressed PDF",
            str(default),
            "PDF Files (*.pdf);;All Files (*)",
        )
        if not output:
            return
        target = Path(output)
        if target.resolve() == self._document.path.resolve():
            QMessageBox.warning(
                self,
                "Compress",
                "Choose a different filename so the original PDF is not replaced.",
            )
            return
        try:
            resized = self._document.compress_as(target, image_dpi=dpi)
        except Exception as exc:
            QMessageBox.critical(self, "Compress failed", str(exc))
            return
        if resized:
            message = f"{resized} embedded image(s) recompressed at {dpi} DPI."
        else:
            message = (
                "No embedded images could be reduced at this setting. "
                "The PDF may contain mostly text/vector graphics or already be optimized."
            )
        try:
            reduction = max(
                0.0,
                (1 - target.stat().st_size / self._document.path.stat().st_size) * 100,
            )
            message += f"\n\nSize reduction: {reduction:.1f}%."
            if reduction < 30:
                message += (
                    "\nThe 30% target was not reachable without rasterizing text "
                    "or visibly degrading quality."
                )
        except OSError:
            pass
        self._status_label.setText(f"Compressed PDF saved to {target.name}.")
        QMessageBox.information(self, "Compress done", message)

    def _open_path(self, path: Path) -> None:
        if not self._confirm_discard_unsaved():
            return
        if not path.exists():
            QMessageBox.warning(self, "File not found", f"The file does not exist:\n{path}")
            return
        if not path.is_file():
            QMessageBox.warning(self, "Not a file", f"The path is not a file:\n{path}")
            return
        if path.suffix.lower() != ".pdf":
            QMessageBox.warning(self, "Not a PDF", f"Not a PDF file:\n{path}")
            return

        if self._current_worker is not None:
            self._current_worker.cancel()
            self._pool.waitForDone(2000)

        self._current_path = path
        self._status_label.setText(f"Opening {path.name}\u2026")
        self._act_open.setEnabled(False)

        worker = Worker(lambda reporter, p=path: self._load_document(p, reporter))
        worker.signals.progress.connect(self._on_progress)
        worker.signals.result.connect(self._on_open_result)
        worker.signals.error.connect(self._on_open_error)
        worker.signals.cancelled.connect(self._on_open_cancelled)
        worker.signals.finished.connect(self._on_open_finished)
        self._current_worker = worker
        self._pool.start(worker)

    @staticmethod
    def _load_document(path: Path, reporter) -> PdfDocument:
        reporter.report(10, "Opening document\u2026")
        doc = PdfDocument(path)
        reporter.report(100, "Done")
        return doc

    @staticmethod
    def _load_document_with_pw(path: Path, password: str, reporter) -> PdfDocument:
        reporter.report(10, "Decrypting\u2026")
        doc = PdfDocument(path, password=password)
        reporter.report(100, "Done")
        return doc

    def _on_progress(self, percent: int, message: str) -> None:
        if message:
            self._status_label.setText(f"{message} ({percent}%)")

    def _on_open_result(self, payload: object) -> None:
        doc = payload
        assert isinstance(doc, PdfDocument)
        if self._document is not None:
            self._document.close()
        self._document = doc
        self._add_recent(doc.path)
        self._viewer.set_document(doc, password="")
        self._status_label.setText(
            f"{doc.path.name} \u2014 {doc.page_count} page(s)"
        )
        self.setWindowTitle(f"PDS \u2014 {doc.path.name}")
        self._update_edit_actions()

    def _on_open_error(self, trace: str) -> None:
        low = trace.lower()
        if "pdfpassworderror" in low or "requires a password" in low:
            self._prompt_password_and_retry()
            return
        if "not found" in low:
            msg = "The file could not be found."
        elif "corrupt" in low or "unreadable" in low or "pdfdocumenterror" in low:
            msg = "The PDF appears to be corrupt or unreadable."
        else:
            msg = "Could not open the PDF."
        self._status_label.setText(msg)
        self._log.error("Open failed: %s", trace)
        QMessageBox.critical(self, "Open failed", msg)

    def _prompt_password_and_retry(self) -> None:
        if self._current_path is None:
            return
        password, ok = QInputDialog.getText(
            self,
            "Password required",
            f"Enter password for {self._current_path.name}:",
            echo=QInputDialog.EchoMode.Password,
        )
        if not ok:
            self._status_label.setText("Open cancelled.")
            return
        self._status_label.setText(f"Opening {self._current_path.name}\u2026")
        self._act_open.setEnabled(False)
        worker = Worker(
            lambda reporter, p=self._current_path, pw=password: self._load_document_with_pw(
                p, pw, reporter
            )
        )
        worker.signals.progress.connect(self._on_progress)
        worker.signals.result.connect(self._on_open_result)
        worker.signals.error.connect(self._on_open_error)
        worker.signals.cancelled.connect(self._on_open_cancelled)
        worker.signals.finished.connect(self._on_open_finished)
        self._current_worker = worker
        self._pool.start(worker)

    def _on_open_cancelled(self) -> None:
        self._status_label.setText("Open cancelled.")

    def _on_open_finished(self) -> None:
        self._act_open.setEnabled(True)
        self._current_worker = None

    # ------------------------------------------------------------- edits
    def _target_pages(self) -> list[int]:
        sel = self._viewer.selected_pages()
        if sel:
            return sel
        if self._document is not None:
            return [self._viewer.current_page()]
        return []

    def _rotate_pages(self, angle: int) -> None:
        if self._document is None:
            return
        pages = self._target_pages()
        if not pages:
            self._status_label.setText("No pages to rotate.")
            return
        self._document.rotate_pages(pages, angle)
        self._viewer.refresh()
        self._status_label.setText(f"Rotated {len(pages)} page(s) by {angle}\u00b0.")
        self._update_edit_actions()

    def _rotate_all(self, angle: int) -> None:
        if self._document is None:
            return
        n = self._document.page_count
        self._document.rotate_all(angle)
        self._viewer.refresh()
        self._status_label.setText(f"Rotated all {n} page(s) by {angle}\u00b0.")
        self._update_edit_actions()

    def _orient(self, target: str, direction: str) -> None:
        if self._document is None:
            return
        rotated = self._document.orient_document(target, direction)
        self._viewer.refresh()
        if rotated == 0:
            self._status_label.setText(f"All pages are already {target}.")
        else:
            self._status_label.setText(
                f"Rotated {rotated} page(s) to {target} ({direction})."
            )
        self._update_edit_actions()

    def _orient_selected(self, target: str, direction: str) -> None:
        if self._document is None:
            return
        pages = self._target_pages()
        if not pages:
            return
        rotated = self._document.orient_document(target, direction, indices=pages)
        self._viewer.refresh()
        if rotated == 0:
            self._status_label.setText(f"Selected pages are already {target}.")
        else:
            self._status_label.setText(
                f"Rotated {rotated} page(s) to {target} ({direction})."
            )
        self._update_edit_actions()

    def _delete_pages(self) -> None:
        if self._document is None:
            return
        pages = self._target_pages()
        if not pages:
            self._status_label.setText("No pages to delete.")
            return
        self._document.delete_pages(pages)
        self._viewer.set_document(self._document)
        self._status_label.setText(f"Deleted {len(pages)} page(s).")
        self._update_edit_actions()

    def _update_edit_actions(self) -> None:
        has_doc = self._document is not None
        can_undo = self._document.can_undo if has_doc else False
        can_redo = self._document.can_redo if has_doc else False

        def _set(attr: str, enabled: bool) -> None:
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.setEnabled(enabled)
                except Exception:
                    pass

        # Actions
        _set("_act_save", has_doc)
        _set("_act_save_as", has_doc)
        _set("_act_print", has_doc)
        _set("_act_export_centred", has_doc)
        _set("_act_compress", has_doc)
        _set("_act_undo", can_undo)
        _set("_act_redo", can_redo)
        _set("_act_delete", has_doc)

        # Quick-band buttons
        _set("_btn_split", has_doc)
        _set("_btn_merge", True)
        _set("_btn_compress", has_doc)
        _set("_btn_print", has_doc)
        _set("_btn_save", has_doc)
        _set("_btn_rot_ccw", has_doc)
        _set("_btn_rot_cw", has_doc)
        _set("_btn_rot_180", has_doc)
        _set("_btn_undo", can_undo)
        _set("_btn_redo", can_redo)
        _set("_btn_delete", has_doc)
    def _on_undo(self) -> None:
        if self._document is not None and self._document.undo():
            self._viewer.refresh()
            self._status_label.setText("Undo")
            self._update_edit_actions()

    def _on_redo(self) -> None:
        if self._document is not None and self._document.redo():
            self._viewer.refresh()
            self._status_label.setText("Redo")
            self._update_edit_actions()

    def _on_about(self) -> None:
        from pds.ui.about import show_about
        show_about(self)






