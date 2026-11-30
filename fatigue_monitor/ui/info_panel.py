"""'How it works' side panel: a plain-English explanation for people seeing it for the first time."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout, QWidget

from fatigue_monitor.ui.theme import MOCHA


def info_html(cfg):
    d = cfg.detector
    m = MOCHA
    return f"""
<style>
  h2 {{ color: {m['lavender']}; margin-top: 18px; margin-bottom: 4px; }}
  p, li {{ color: {m['text']}; line-height: 140%; }}
  .good {{ color: {m['green']}; font-weight: 700; }}
  .warn {{ color: {m['peach']}; font-weight: 700; }}
  .bad  {{ color: {m['red']}; font-weight: 700; }}
  .dim  {{ color: {m['subtext0']}; }}
</style>

<h2>What is this?</h2>
<p>A camera watches the driver's face and looks for the signs of tiredness that
come before falling asleep at the wheel. When it sees them, it warns the driver with
lights, a buzzer and a spoken message.</p>

<h2>How does it see the face?</h2>
<p>Google's <b>MediaPipe</b> finds 478 points on the face many times a second: the
outline of each eye, the lips, the nose and so on. From those points the monitor measures
how open the eyes are, how wide the mouth is, and which way the head is pointing.
<span class="dim">No pictures are stored, only these measurements.</span></p>

<h2>Getting to know you</h2>
<p>Everyone's eyes are a different shape, so for the first {d.calibration_seconds:g} seconds
the monitor learns what <i>your</i> eyes look like when wide awake. Look at the camera
with your eyes open and mouth closed. Press <b>Recalibrate</b> if someone else sits down.</p>

<h2>What it looks for</h2>
<ul>
<li><b>Eyes closed for a long time</b>: closed for more than {d.long_closure:g} seconds is
a "microsleep".</li>
<li><b>Eyes closed a lot</b>: the share of the last {d.perclos_window:.0f} seconds the eyes
were shut. Researchers call this PERCLOS; it is one of the most reliable signs of
drowsiness.</li>
<li><b>Yawning</b>: {d.yawns_tired} or more yawns in {d.yawn_window:.0f} seconds.</li>
<li><b>Head nodding</b>: the head dropping forward and jerking back up.</li>
<li><b>Blinking</b>: tired people blink more slowly. This is shown, but not yet used to
decide.</li>
</ul>

<h2>What the colours mean</h2>
<p><span class="good">Alert</span>: no signs of tiredness.<br>
<span class="warn">Getting tired</span>: eyes closed {d.perclos_tired * 100:.0f}% of the time,
repeated yawning or a head nod. Time to plan a break.<br>
<span class="bad">Drowsy</span>: a microsleep, eyes closed {d.perclos_drowsy * 100:.0f}% of
the time, or repeated nodding. Pull over.</p>
<p>A warning goes up straight away, but only comes back down after things have looked
better for {d.status_min_hold:g} seconds, so it doesn't flicker on and off. If the face
disappears from view while the driver already looked drowsy (for example the head dropped),
the monitor treats it as <span class="bad">Drowsy</span>, not as "no driver".</p>

<h2>Limits</h2>
<p class="dim">This is a research prototype, not a safety device. Strong sunglasses, very
low light or a camera that can't see the eyes will stop it from working. It cannot tell
how tired someone feels, only how tired they look.</p>
"""


class InfoPanel(QWidget):
    def __init__(self, cfg, on_close, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        title = QLabel("How it works")
        title.setObjectName("sectionTitle")
        close = QPushButton("Close")
        close.clicked.connect(on_close)
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(close)
        lay.addLayout(head)
        text = QTextBrowser()
        text.setOpenExternalLinks(True)
        text.setHtml(info_html(cfg))
        text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        lay.addWidget(text, 1)
