"""About dialog listing library licences."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget

_LICENCES = [
    ("Python 3.12", "Python Software Foundation Licence (PSF)"),
    ("PySide6", "LGPL v3 (Qt for Python)"),
    ("pypdfium2", "Apache 2.0 / BSD 3-Clause (PDFium)"),
    ("pikepdf", "Mozilla Public Licence 2.0"),
    ("Pillow", "Historical Permission Notice and Disclaimer (HPND)"),
]


def show_about(parent: QWidget | None = None) -> None:
    lines = ["PDS \u2014 PDF desktop tool", ""]
    lines.append("Built with these open-source libraries:")
    for name, licence in _LICENCES:
        lines.append(f"  \u2022 {name} \u2014 {licence}")
    lines.append("")
    lines.append(
        "This application is provided as-is. "
        "Source code and licences are available with the distribution."
    )
    QMessageBox.information(parent, "About PDS", "\n".join(lines))
