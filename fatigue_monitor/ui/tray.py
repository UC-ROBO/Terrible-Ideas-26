"""App icon, and tray-icon notifications for systems without a notification command
(Windows, or a Linux desktop without notify-send)."""

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSystemTrayIcon

from fatigue_monitor.ui.theme import MOCHA


def app_icon(size=128):
    """An open eye on a dark rounded square, drawn in code so there's no image file."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 128
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(MOCHA["mantle"]))
    p.drawRoundedRect(QRectF(4 * s, 4 * s, 120 * s, 120 * s), 28 * s, 28 * s)
    eye = QPainterPath()
    eye.moveTo(QPointF(18 * s, 64 * s))
    eye.quadTo(QPointF(64 * s, 14 * s), QPointF(110 * s, 64 * s))
    eye.quadTo(QPointF(64 * s, 114 * s), QPointF(18 * s, 64 * s))
    p.setPen(QPen(QColor(MOCHA["teal"]), 7 * s))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(eye)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(MOCHA["blue"]))
    p.drawEllipse(QPointF(64 * s, 64 * s), 17 * s, 17 * s)
    p.end()
    return QIcon(pm)


class TrayNotifier(QObject):
    """Callable(title, body, urgent) for Notifier's fallback. Safe to call from the worker
    thread: the signal hands the message to the GUI thread, which owns the tray icon."""

    _show = Signal(str, str, bool)

    def __init__(self, icon, timeout_s=10.0, parent=None):
        super().__init__(parent)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Driver Fatigue Monitor")
        self.timeout_ms = int(timeout_s * 1000)
        self._show.connect(self._on_show)

    @staticmethod
    def supported():
        return QSystemTrayIcon.isSystemTrayAvailable()

    def __call__(self, title, body, urgent=False):
        self._show.emit(title, body, urgent)

    def _on_show(self, title, body, urgent):
        if not self.tray.isVisible():     # only take a tray slot once there's something to say
            self.tray.show()
        icon = (QSystemTrayIcon.MessageIcon.Critical if urgent
                else QSystemTrayIcon.MessageIcon.Warning)
        self.tray.showMessage(title, body, icon, 0 if urgent else self.timeout_ms)
