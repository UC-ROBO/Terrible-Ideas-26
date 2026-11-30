"""Display-only widgets. None of them know about the detector; they show what they're given."""

import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QProgressBar, QSizePolicy, QVBoxLayout, QWidget)

from fatigue_monitor.core.fatigue import ALERT, CALIBRATING, DROWSY, NO_FACE, TIRED
from fatigue_monitor.plain_language import NEUTRAL, status_text
from fatigue_monitor.ui.theme import LEVEL_COLOUR, MOCHA


def status_colour(status):
    return QColor(LEVEL_COLOUR[status_text(status).level])


def scaled_font(font, factor, bold=False):
    """A copy of `font` `factor` times the size (works for point- and pixel-sized fonts)."""
    f = QFont(font)
    if f.pointSizeF() > 0:
        f.setPointSizeF(f.pointSizeF() * factor)
    else:
        f.setPixelSize(max(1, round(f.pixelSize() * factor)))
    f.setBold(bold)
    return f


# --------------------------------------------------------------------------- video

class VideoView(QWidget):
    """Camera picture with rounded corners, face outlines and a status-coloured frame."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.image = None
        self.outlines = {}
        self.status = None
        self.caption = ""
        self.placeholder = "Press Start to begin monitoring"
        self.show_outlines = True
        self._pulse = 0.0
        self._timer = QTimer(self, interval=40, timeout=self._tick)

    def set_frame(self, image, outlines, status):
        self.image, self.outlines = image, outlines
        if status != self.status:
            self.status = status
            if status == DROWSY:
                self._timer.start()
            else:
                self._timer.stop()
                self._pulse = 0.0
        self.update()

    def clear(self, placeholder):
        self.image, self.outlines, self.status = None, {}, None
        self.placeholder = placeholder
        self._timer.stop()
        self.update()

    def _tick(self):
        self._pulse = (time.monotonic() * 2.0) % 2.0
        self.update()

    def _target(self):
        """Where the picture goes: as large as fits, centred, aspect kept."""
        area = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        if self.image is None:
            return area
        iw, ih = self.image.width(), self.image.height()
        scale = min(area.width() / iw, area.height() / ih)
        w, h = iw * scale, ih * scale
        return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        target = self._target()
        clip = QPainterPath()
        clip.addRoundedRect(target, 16, 16)

        if self.image is None:
            p.fillPath(clip, QColor(MOCHA["mantle"]))
            p.setPen(QColor(MOCHA["overlay1"]))
            p.setFont(scaled_font(self.font(), 1.3))
            p.drawText(target, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       self.placeholder)
            return

        p.save()
        p.setClipPath(clip)
        p.drawImage(target, self.image)
        if self.show_outlines and self.outlines:
            sx = target.width() / self.image.width()
            pen = QPen(QColor(MOCHA["teal"]), 2)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for pts in self.outlines.values():
                poly = QPolygonF([QPointF(target.x() + x * sx, target.y() + y * sx)
                                  for x, y in pts])
                p.drawPolygon(poly)
        if self.caption:
            self._draw_caption(p, target)
        p.restore()

        if self.status is not None:
            colour = status_colour(self.status)
            width = 3
            if self.status == DROWSY:
                width = 6 + 4 * abs(1.0 - self._pulse)
            pen = QPen(colour, width)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(target.adjusted(width / 2, width / 2, -width / 2, -width / 2),
                              16, 16)

    def _draw_caption(self, p, target):
        p.setFont(scaled_font(self.font(), 0.9, bold=True))
        metrics = p.fontMetrics()
        w = metrics.horizontalAdvance(self.caption) + 20
        box = QRectF(target.x() + 12, target.y() + 12, w, metrics.height() + 10)
        bg = QColor(MOCHA["crust"])
        bg.setAlpha(190)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        p.setPen(QColor(MOCHA["text"]))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, self.caption)


# --------------------------------------------------------------------------- status card

class StatusCard(QFrame):
    """The big "how is the driver doing" panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("statusCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 20)
        lay.setSpacing(4)
        self.caption = QLabel("DRIVER STATUS")
        self.caption.setObjectName("statusCaption")
        self.title = QLabel("Not running")
        self.title.setObjectName("statusTitle")
        self.title.setWordWrap(True)
        self.detail = QLabel("Press Start to begin monitoring.")
        self.detail.setObjectName("statusDetail")
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(48)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.hide()
        lay.addWidget(self.caption)
        lay.addWidget(self.title)
        lay.addWidget(self.detail)
        lay.addWidget(self.progress)
        self._status = None
        self._apply_colour(QColor(MOCHA["overlay1"]))

    def set_state(self, status, title, detail, calibration=1.0):
        self.title.setText(title)
        self.detail.setText(detail)
        calibrating = status == CALIBRATING
        self.progress.setVisible(calibrating)
        if calibrating:
            self.progress.setValue(int(calibration * 100))
        if status != self._status:
            self._status = status
            self._apply_colour(status_colour(status) if status else QColor(MOCHA["overlay1"]),
                               filled=status == DROWSY)

    def set_idle(self, title, detail):
        self._status = None
        self.progress.hide()
        self.title.setText(title)
        self.detail.setText(detail)
        self._apply_colour(QColor(MOCHA["overlay1"]))

    def _apply_colour(self, colour, filled=False):
        c = colour.name()
        tint = QColor(colour)
        tint.setAlpha(60 if filled else 22)
        rgba = f"rgba({tint.red()},{tint.green()},{tint.blue()},{tint.alpha()})"
        self.setStyleSheet(f"QFrame#statusCard {{ border-color: {c}; background-color: {rgba}; }}"
                           f"QLabel#statusTitle, QLabel#statusCaption {{ color: {c}; }}"
                           f"QProgressBar::chunk {{ background-color: {c}; }}")


# --------------------------------------------------------------------------- metric card

class MetricCard(QFrame):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("cardTitle")
        row = QHBoxLayout()
        row.setSpacing(4)
        self.value = QLabel("--")
        self.value.setObjectName("metricValue")
        self.unit = QLabel("")
        self.unit.setObjectName("metricUnit")
        row.addWidget(self.value, 0, Qt.AlignmentFlag.AlignBaseline)
        row.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignBaseline)
        row.addStretch(1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.hint = QLabel("")
        self.hint.setObjectName("metricHint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.title)
        lay.addLayout(row)
        lay.addWidget(self.bar)
        lay.addWidget(self.hint)
        lay.addStretch(1)
        self._level = None

    def set_metric(self, m):
        self.value.setText(m.value)
        self.unit.setText(m.unit)
        self.hint.setText(m.hint)
        self.bar.setVisible(m.fraction is not None)
        if m.fraction is not None:
            self.bar.setValue(int(m.fraction * 100))
        if m.level != self._level:
            self._level = m.level
            c = LEVEL_COLOUR[m.level] if m.level != NEUTRAL else MOCHA["text"]
            bar = LEVEL_COLOUR[m.level]
            self.setStyleSheet(f"QLabel#metricValue {{ color: {c}; }}"
                               f"QProgressBar::chunk {{ background-color: {bar}; }}")


# --------------------------------------------------------------------------- timeline

class Timeline(QWidget):
    """Last couple of minutes: a status band plus a line of how open the eyes were."""

    BAND = 14
    TOP = 1.2          # eye openness at the top of the plot (100% = your normal)

    def __init__(self, window=120.0, closed_line=0.65, parent=None):
        super().__init__(parent)
        self.window = window
        self.closed_line = closed_line
        self.samples = deque()          # (t, status, ratio | None)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(150)

    def add(self, t, status, ratio):
        if self.samples and t < self.samples[-1][0]:   # source restarted
            self.samples.clear()
        self.samples.append((t, status, ratio))
        while self.samples and t - self.samples[0][0] > self.window:
            self.samples.popleft()
        self.update()

    def clear(self):
        self.samples.clear()
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(60, 10, -8, -20)
        p.setFont(scaled_font(self.font(), 0.85))

        # Axes and labels
        plot = QRectF(r.x(), r.y(), r.width(), r.height() - self.BAND - 12)
        band = QRectF(r.x(), plot.bottom() + 12, r.width(), self.BAND)
        p.setPen(QColor(MOCHA["overlay1"]))
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        y_open = plot.bottom() - plot.height() / self.TOP
        p.drawText(QRectF(0, y_open - 8, r.x() - 8, 16), right, "Open")
        p.drawText(QRectF(0, plot.bottom() - 8, r.x() - 8, 16), right, "Closed")
        p.drawText(QRectF(0, band.center().y() - 8, r.x() - 8, 16), right, "Status")
        p.drawText(QRectF(r.right() - 60, r.bottom() + 3, 60, 16),
                   Qt.AlignmentFlag.AlignRight, "now")
        p.drawText(QRectF(r.x(), r.bottom() + 3, 120, 16), Qt.AlignmentFlag.AlignLeft,
                   f"{self.window / 60:.0f} min ago")

        grid = QPen(QColor(MOCHA["surface1"]), 1, Qt.PenStyle.DashLine)
        p.setPen(grid)
        y_closed = plot.bottom() - self.closed_line / self.TOP * plot.height()
        p.drawLine(QPointF(plot.left(), y_closed), QPointF(plot.right(), y_closed))
        p.setPen(QPen(QColor(MOCHA["surface0"]), 1, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(plot.left(), y_open), QPointF(plot.right(), y_open))
        p.setPen(QPen(QColor(MOCHA["surface0"]), 1))
        p.drawLine(plot.bottomLeft(), plot.bottomRight())

        if not self.samples:
            return
        t_end = self.samples[-1][0]
        x_of = lambda t: plot.right() - (t_end - t) / self.window * plot.width()  # noqa: E731

        # Status band: one coloured block per run of the same status
        p.setPen(Qt.PenStyle.NoPen)
        run_start, run_status = self.samples[0][0], self.samples[0][1]
        for t, status, _ in list(self.samples)[1:] + [(t_end, None, None)]:
            if status != run_status:
                x0, x1 = x_of(run_start), max(x_of(t), x_of(run_start) + 1)
                colour = status_colour(run_status)
                if run_status in (NO_FACE, CALIBRATING):
                    colour.setAlpha(110)
                p.setBrush(colour)
                p.drawRect(QRectF(x0, band.top(), x1 - x0, band.height()))
                run_start, run_status = t, status

        # Eye openness line, broken where there was no reading
        pen = QPen(QColor(MOCHA["sapphire"]), 2)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        path, drawing, last_t = QPainterPath(), False, None
        for t, _, ratio in self.samples:
            if ratio is None or (last_t is not None and t - last_t > 0.5):
                drawing = False
            if ratio is not None:
                y = plot.bottom() - min(self.TOP, max(0.0, ratio)) / self.TOP * plot.height()
                pt = QPointF(x_of(t), y)
                if drawing:
                    path.lineTo(pt)
                else:
                    path.moveTo(pt)
                    drawing = True
            last_t = t
        p.drawPath(path)


# --------------------------------------------------------------------------- legend / events

class Legend(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        for status in (ALERT, TIRED, DROWSY, NO_FACE):
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {status_colour(status).name()}; background: transparent;")
            text = QLabel(status_text(status).title)
            text.setObjectName("metricHint")
            lay.addWidget(dot)
            lay.addWidget(text)
            lay.addSpacing(4)
        line = QLabel("—")
        line.setStyleSheet(f"color: {MOCHA['sapphire']}; font-weight: 800; background: transparent;")
        lab = QLabel("Eye openness")
        lab.setObjectName("metricHint")
        lay.addWidget(line)
        lay.addWidget(lab)
        lay.addStretch(1)


class EventLog(QListWidget):
    """Newest first. Each status change gets a time, a coloured dot and a plain sentence."""

    def __init__(self, limit=200, parent=None):
        super().__init__(parent)
        self.limit = limit
        self.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWordWrap(True)

    def add(self, status, text):
        item = QListWidgetItem(f"{time.strftime('%H:%M:%S')}   {text}")
        item.setForeground(status_colour(status) if status else QColor(MOCHA["subtext0"]))
        self.insertItem(0, item)
        while self.count() > self.limit:
            self.takeItem(self.count() - 1)
