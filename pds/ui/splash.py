"""Animated splash screen for PDS."""

from __future__ import annotations

from PySide6.QtCore import QPropertyAnimation, Qt, QTimer, QRect
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QSplashScreen

from pds.ui.icons import app_icon


class PdsSplash(QSplashScreen):
    """Splash screen with 'Made by Samir-bzr' text and a pulsing dot."""

    def __init__(self) -> None:
        pixmap = self._build_pixmap()
        super().__init__(pixmap, Qt.WindowType.WindowStaysOnTopHint)
        self._dot_phase = 0
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _build_pixmap(self) -> QPixmap:
        pm = QPixmap(460, 260)
        pm.fill(QColor(30, 144, 255))
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Big "PDS" title
        title_font = QFont()
        title_font.setBold(True)
        title_font.setPointSize(48)
        painter.setFont(title_font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(QRect(0, 30, 460, 80), Qt.AlignmentFlag.AlignCenter, "PDS")

        # Subtitle
        sub_font = QFont()
        sub_font.setPointSize(12)
        painter.setFont(sub_font)
        painter.setPen(QColor(230, 240, 255))
        painter.drawText(QRect(0, 110, 460, 30), Qt.AlignmentFlag.AlignCenter,
                         "PDF desktop tool")

        # "Made by Samir-bzr"
        made_font = QFont()
        made_font.setPointSize(11)
        made_font.setItalic(True)
        painter.setFont(made_font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(QRect(0, 200, 460, 30), Qt.AlignmentFlag.AlignCenter,
                         "Made by Samir-bzr")

        painter.end()
        return pm

    def _tick(self) -> None:
        self._dot_phase = (self._dot_phase + 1) % 12
        dots = "." * (self._dot_phase // 4)
        self.showMessage(f"Loading{dots}", Qt.AlignmentFlag.AlignBottom |
                         Qt.AlignmentFlag.AlignHCenter, QColor(255, 255, 255))


def show_splash() -> PdsSplash:
    """Create, show, and return the splash. Caller is responsible for closing it."""
    splash = PdsSplash()
    splash.show()
    QApplication.processEvents()
    return splash
