"""
Main window: live camera, a big status card, plain-language measurements, a two-minute
timeline and a log of every change. Technical numbers are one click away under Details.
"""

import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QMainWindow, QPushButton, QScrollArea,
                               QSizePolicy, QSplitter, QStackedWidget, QVBoxLayout,
                               QWidget)

from fatigue_monitor.core.capture import list_cameras
from fatigue_monitor.core.fatigue import CALIBRATING, DROWSY, NO_FACE, TIRED
from fatigue_monitor.ui.info_panel import InfoPanel
from fatigue_monitor.plain_language import METRIC_ORDER, describe, event_line, metrics
from fatigue_monitor.ui.theme import MOCHA
from fatigue_monitor.ui.widgets import EventLog, Legend, MetricCard, StatusCard, Timeline, VideoView
from fatigue_monitor.ui.worker import MonitorWorker

FILE_ITEM = "__file__"
ARROWS = {Qt.Key.Key_Up: "w", Qt.Key.Key_Down: "s", Qt.Key.Key_Left: "a", Qt.Key.Key_Right: "d"}


def card(*widgets, title=None, spacing=8):
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(16, 12, 16, 14)
    lay.setSpacing(spacing)
    if title:
        lab = QLabel(title)
        lab.setObjectName("sectionTitle")
        lay.addWidget(lab)
    for w in widgets:
        lay.addWidget(w)
    return frame


class MainWindow(QMainWindow):
    def __init__(self, cfg, source="0", alerts=None, logger=None, teleop=None, autostart=True):
        super().__init__()
        self.cfg = cfg
        self.alerts = alerts
        self.logger = logger
        self.teleop = teleop
        self.speaker = alerts.speaker if alerts else None
        notifier = alerts.notifier if alerts else None
        self.notifier = notifier if notifier is not None and notifier.available else None
        self.thread = None
        self.worker = None
        self.last_status = None
        self.session_start = None
        self.counts = {TIRED: 0, DROWSY: 0}
        self.source_label = ""
        self._restart = False
        self._current_source = None

        self.setWindowTitle("Driver Fatigue Monitor")
        self.resize(1360, 860)
        self._build()
        self._populate_sources(source)
        self._shortcuts()

        self.clock = QTimer(self, interval=500, timeout=self._tick)
        self.clock.start()
        self._tick()
        if autostart and self.source_combo.currentData() not in (None, FILE_ITEM):
            QTimer.singleShot(0, self.start)

    # ------------------------------------------------------------------ layout
    def _build(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_left())
        # Right pane: the dashboard, or the "How it works" text in its place
        self.right = QStackedWidget()
        self.dashboard = self._build_right()
        self.info = InfoPanel(self.cfg, on_close=lambda: self.info_btn.setChecked(False))
        self.right.addWidget(self.dashboard)
        self.right.addWidget(self.info)
        self.splitter.addWidget(self.right)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.info_btn.toggled.connect(self.info_toggled)
        self.details_btn.toggled.connect(self.details_toggled)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(16, 14, 16, 16)
        body_lay.addWidget(self.splitter)
        outer.addWidget(body, 1)
        self.setCentralWidget(root)

    def _build_header(self):
        header = QWidget()
        header.setObjectName("header")
        lay = QHBoxLayout(header)
        lay.setContentsMargins(22, 12, 22, 12)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel("Driver Fatigue Monitor")
        title.setObjectName("appTitle")
        subtitle = QLabel("Watches for the signs of tiredness that come before falling asleep")
        subtitle.setObjectName("appSubtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        lay.addLayout(titles)
        lay.addStretch(1)

        self.clock_label = QLabel("")
        self.clock_label.setObjectName("sessionClock")
        self.robot_chip = self._chip()
        self.sound_chip = self._chip()
        self.drive_chip = self._chip()
        self.drive_chip.setVisible(self.teleop is not None)
        for w in (self.clock_label, self.drive_chip, self.robot_chip, self.sound_chip):
            lay.addSpacing(10)
            lay.addWidget(w)
        lay.addSpacing(18)
        self.info_btn = QPushButton("How it works")
        self.info_btn.setCheckable(True)
        self.info_btn.setToolTip("A plain-English explanation of what the monitor does (I)")
        self.details_btn = QPushButton("Technical details")
        self.details_btn.setCheckable(True)
        self.details_btn.setToolTip("The raw numbers behind each decision (D)")
        lay.addWidget(self.info_btn)
        lay.addWidget(self.details_btn)
        return header

    @staticmethod
    def _chip():
        chip = QLabel("")
        chip.setObjectName("chip")
        return chip

    def _build_left(self):
        left = QWidget()
        lay = QVBoxLayout(left)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)

        self.video = VideoView()
        lay.addWidget(self.video, 1)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("primary")
        self.start_btn.setMinimumWidth(110)
        self.start_btn.clicked.connect(self.toggle_running)
        self.recal_btn = QPushButton("Recalibrate")
        self.recal_btn.setToolTip("Learn the current driver's normal, wide-awake face again (C)")
        self.recal_btn.clicked.connect(self.recalibrate)
        self.recal_btn.setEnabled(False)
        self.source_combo = QComboBox()
        self.source_combo.setToolTip("Which camera to watch, or a recorded video to replay")
        self.source_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.source_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source_combo.setMinimumContentsLength(12)
        self.source_combo.activated.connect(self._source_chosen)
        self.sound_box = QCheckBox("Voice")
        self.sound_box.setToolTip("Speak a warning out loud when the driver gets tired or drowsy")
        self.sound_box.setChecked(self.speaker is not None)
        self.sound_box.setEnabled(self.speaker is not None)
        if self.speaker is None:
            self.sound_box.setToolTip("Speech is turned off in the settings or no speech engine "
                                      "was found")
        self.sound_box.toggled.connect(self._sound_toggled)
        self.notify_box = QCheckBox("Pop-ups")
        self.notify_box.setChecked(self.notifier is not None)
        self.notify_box.setEnabled(self.notifier is not None)
        self.notify_box.setToolTip(
            "Pop up a system notification when the driver gets tired or drowsy"
            if self.notifier else "Notifications are turned off in the settings, or this "
            "system has no way to show them (Linux: install libnotify-bin)")
        self.notify_box.toggled.connect(self._notify_toggled)
        self.outline_box = QCheckBox("Face outline")
        self.outline_box.setToolTip("Draw the eye and mouth outlines the monitor is tracking")
        self.outline_box.setChecked(True)
        self.outline_box.toggled.connect(self._outline_toggled)
        for w in (self.start_btn, self.recal_btn, self.source_combo, self.sound_box,
                  self.notify_box, self.outline_box):
            controls.addWidget(w)
        lay.addLayout(controls)

        self.timeline = Timeline(window=120.0, closed_line=self.cfg.detector.close_ratio)
        timeline_head = QHBoxLayout()
        lab = QLabel("Last 2 minutes")
        lab.setObjectName("sectionTitle")
        timeline_head.addWidget(lab)
        timeline_head.addStretch(1)
        timeline_head.addWidget(Legend())
        head = QWidget()
        head.setLayout(timeline_head)
        head.layout().setContentsMargins(0, 0, 0, 0)

        # Bottom card: the timeline, or the technical numbers in its place
        self.details = QLabel("")
        self.details.setWordWrap(True)
        self.details.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setStyleSheet(f"font-family: monospace; font-size: 12px; "
                                   f"color: {MOCHA['subtext1']};")
        self.timeline_card = card(head, self.timeline, spacing=4)
        self.details_card = card(self.details, title="Technical details", spacing=4)
        self.bottom = QStackedWidget()
        self.bottom.addWidget(self.timeline_card)
        self.bottom.addWidget(self.details_card)
        self.bottom.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.details.setText("\n".join(["-"] * 9))      # size for the 9 lines it shows
        self.bottom.setFixedHeight(max(self.timeline_card.sizeHint().height(),
                                       self.details_card.sizeHint().height()))
        self.details.setText("")
        lay.addWidget(self.bottom)
        return left

    def _build_right(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(8, 0, 4, 0)
        lay.setSpacing(12)

        self.status_card = StatusCard()
        lay.addWidget(self.status_card)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.metric_cards = {}
        titles = dict(eyes="Eye openness", perclos="Eyes closed (recent)",
                      longest="Longest eye closure", blinks="Blinks per minute",
                      yawns="Yawns", nods="Head nods")
        for i, key in enumerate(METRIC_ORDER):
            self.metric_cards[key] = MetricCard(titles[key])
            grid.addWidget(self.metric_cards[key], i // 2, i % 2)
        lay.addLayout(grid)

        self.events = EventLog()
        self.events.setMinimumHeight(140)
        self.summary = QLabel("")
        self.summary.setObjectName("metricHint")
        events_card = card(self.summary, self.events, title="What happened")
        lay.addWidget(events_card, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(inner)
        scroll.setMinimumWidth(440)
        return scroll

    def _shortcuts(self):
        for keys, slot in (("C", self.recalibrate), ("F11", self.toggle_fullscreen),
                           ("Esc", self.leave_fullscreen), ("Ctrl+Q", self.close),
                           ("I", self.info_btn.toggle), ("D", self.details_btn.toggle)):
            QShortcut(QKeySequence(keys), self, activated=slot)
        if self.teleop is None:   # space drives (stops) the robot when teleop is on
            QShortcut(QKeySequence("Space"), self, activated=self.toggle_running)

    # ------------------------------------------------------------------ sources
    def _populate_sources(self, initial):
        self.source_combo.clear()
        for label, src in list_cameras():
            self.source_combo.addItem(f"Camera: {label}", src)
        initial = str(initial)
        if not initial.isdigit() and not initial.startswith("/dev/video"):
            self.source_combo.addItem(f"Video: {Path(initial).name}", initial)
        elif initial.startswith("/dev/video"):
            initial = initial.removeprefix("/dev/video")
        if self.source_combo.findData(initial) < 0:
            self.source_combo.addItem(f"Camera {initial}", initial)
        self.source_combo.addItem("Open a video file...", FILE_ITEM)
        self.source_combo.setCurrentIndex(self.source_combo.findData(initial))

    def _source_chosen(self, index):
        data = self.source_combo.itemData(index)
        if data == FILE_ITEM:
            path, _ = QFileDialog.getOpenFileName(
                self, "Replay a recording", str(Path.home()),
                "Videos (*.mp4 *.avi *.mkv *.mov *.webm);;All files (*)")
            if not path:
                self.source_combo.setCurrentIndex(
                    max(0, self.source_combo.findData(self._current_source)))
                return
            pos = self.source_combo.count() - 1
            self.source_combo.insertItem(pos, f"Video: {Path(path).name}", path)
            self.source_combo.setCurrentIndex(pos)
        if self.worker is not None:   # switch live: restart once the old source has closed
            self._restart = True
            self.stop()

    # ------------------------------------------------------------------ run / stop
    def toggle_running(self):
        if self.worker is None:
            self.start()
        else:
            self.stop()

    def start(self):
        if self.worker is not None:
            return
        src = self.source_combo.currentData()
        if src in (None, FILE_ITEM):
            return
        self._current_source = src
        self.source_label = (self.source_combo.currentText().split(": ", 1)[-1])
        self.timeline.clear()
        self.last_status = None
        self.session_start = time.monotonic()
        self.counts = {TIRED: 0, DROWSY: 0}
        if self.alerts:
            self.alerts.prev_status = None

        self.thread = QThread(self)
        self.worker = MonitorWorker(self.cfg, src, self.alerts, self.logger)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.frame_ready.connect(self.on_frame)
        self.worker.message.connect(self.on_message)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.on_finished)
        self.worker.failed.connect(self.thread.quit)
        self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self._thread_done)
        self.thread.start()

        self.start_btn.setText("Stop")
        self.start_btn.setProperty("running", True)
        self._restyle(self.start_btn)
        self.recal_btn.setEnabled(True)
        self.video.caption = ""
        self.events.add(None, f"Started watching {self.source_label}")

    def stop(self):
        if self.worker is not None:
            self.worker.stop()

    def _thread_done(self):
        if self.thread is not None:
            self.thread.deleteLater()
        if self.worker is not None:
            self.worker.deleteLater()
        self.thread = self.worker = None
        self.session_start = None
        self.start_btn.setText("Start")
        self.start_btn.setProperty("running", False)
        self._restyle(self.start_btn)
        self.recal_btn.setEnabled(False)
        if self.alerts and self.alerts.arduino:   # don't leave the buzzer on a stale DROWSY
            self.alerts.arduino.send(NO_FACE)
        if self._restart:
            self._restart = False
            self.start()

    def recalibrate(self):
        if self.worker is not None:
            self.worker.recalibrate()
            self.events.add(None, "Recalibrating for a new driver")

    # ------------------------------------------------------------------ worker signals
    def on_message(self, text):
        self.video.clear(text)
        self.status_card.set_idle("Starting...", text)

    def on_failed(self, text):
        self.video.clear("Couldn't start.\n" + text)
        self.status_card.set_idle("Not running", text)
        self.events.add(None, f"Problem: {text}")

    def on_finished(self, reason):
        if reason == "ended":
            self.video.clear("The video has finished.\nPress Start to watch it again.")
            self.status_card.set_idle("Finished", "The recording has ended.")
            self.events.add(None, "Video finished")
        else:
            self.video.clear("Monitoring is stopped.\nPress Start to begin again.")
            self.status_card.set_idle("Not running", "Press Start to begin monitoring.")
            self.events.add(None, "Stopped")

    def on_frame(self, f):
        res, d = f.result, self.cfg.detector
        self.video.caption = ("LIVE  •  " if f.source_live else "REPLAY  •  ") + \
            self.source_label
        self.video.set_frame(f.image, f.outlines, res.status)

        title, detail, _ = describe(res, d)
        self.status_card.set_state(res.status, title, detail, f.calibration)
        for m in metrics(res, d):
            self.metric_cards[m.key].set_metric(m)
        self.timeline.add(f.t, res.status, res.ratio)

        if res.status != self.last_status:
            if res.status in self.counts and self.last_status is not None:
                self.counts[res.status] += 1
            if not (res.status == CALIBRATING and self.last_status is None):
                self.events.add(res.status, event_line(res.status, res.reason, d))
            else:
                self.events.add(res.status, "Learning the driver's normal face")
            self.last_status = res.status
            self._update_summary()

        if self.details_card.isVisible():
            self.details.setText(self._details_text(f))
        if self.worker is not None:
            self.worker.frame_shown()

    # ------------------------------------------------------------------ small things
    def _update_summary(self):
        self.summary.setText(f"This session: {self.counts[TIRED]} tired warning(s), "
                             f"{self.counts[DROWSY]} drowsy warning(s)")

    def _tick(self):
        if self.session_start is not None:
            s = int(time.monotonic() - self.session_start)
            self.clock_label.setText(f"Monitoring for {s // 60:02d}:{s % 60:02d}")
        else:
            self.clock_label.setText("Not monitoring")
        arduino = self.alerts.arduino if self.alerts else None
        if arduino is None:
            self._set_chip(self.robot_chip, "Robot: off", MOCHA["overlay0"])
        elif arduino.connected:
            self._set_chip(self.robot_chip, "● Robot connected", MOCHA["green"])
        else:
            self._set_chip(self.robot_chip, "○ Robot not connected", MOCHA["peach"])
        on = self.alerts is not None and self.alerts.speaker is not None
        self._set_chip(self.sound_chip, "Sound on" if on else "Sound off",
                       MOCHA["green"] if on else MOCHA["overlay0"])
        if self.teleop:
            self._set_chip(self.drive_chip, f"Drive: {' '.join(self.teleop.describe().split())}",
                           MOCHA["mauve"])

    @staticmethod
    def _set_chip(chip, text, colour):
        chip.setText(text)
        chip.setStyleSheet(f"color: {colour};")

    @staticmethod
    def _restyle(widget):
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _details_text(self, f):
        r, d = f.result, self.cfg.detector

        def num(v, fmt):
            return "--" if v is None else format(v, fmt)
        t = f.timings
        stages = "  ".join(f"{k} {t[k]:.1f}" for k in
                           ("capture", "preprocess", "landmarks", "features", "decision", "output")
                           if k in t)
        lines = [
            f"status      {r.status}   reason: {r.reason or '-'}",
            f"EAR         {num(r.ear, '.3f')}   baseline {num(r.baseline_ear, '.3f')}"
            f"   ratio {num(r.ratio, '.2f')} (closed < {d.close_ratio}, open > {d.open_ratio})",
            f"eye source  {r.eye_source or '-'}   closed {r.closed}   closure {r.closure:.1f}s",
            f"MAR         {num(r.mar, '.2f')}   yawn > {num(r.yawn_threshold, '.2f')}"
            f"   yawning {r.yawning}",
            f"head pose   pitch {num(r.pitch, '+.0f')}  yaw {num(r.yaw, '+.0f')}"
            f"  roll {num(r.roll, '+.0f')}  (deg, vs calibration)",
            f"PERCLOS     {r.perclos * 100:.1f}% over {d.perclos_window:.0f}s"
            f"   valid {r.perclos_valid}",
            f"blinks      {r.blink_rate:.1f}/min  {r.blink_duration * 1000:.0f} ms"
            f"   lid speed {r.close_speed:.1f} / {r.reopen_speed:.1f}",
            f"speed       {f.fps:.1f} FPS   frame age {t.get('frame_age', 0):.0f} ms",
            f"stage ms    {stages}",
        ]
        return "\n".join(lines)

    # ------------------------------------------------------------------ toggles
    def info_toggled(self, on):
        self.right.setCurrentWidget(self.info if on else self.dashboard)

    def details_toggled(self, on):
        self.bottom.setCurrentWidget(self.details_card if on else self.timeline_card)
        if on and self.worker is None:
            self.details.setText("Numbers appear here while monitoring is running.")

    def _sound_toggled(self, on):
        if self.alerts:
            self.alerts.speaker = self.speaker if on else None
        self._tick()

    def _notify_toggled(self, on):
        if self.alerts:
            self.alerts.notifier = self.notifier if on else None

    def _outline_toggled(self, on):
        self.video.show_outlines = on
        self.video.update()

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def leave_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()

    def keyPressEvent(self, event):
        if self.teleop is not None:
            key = ARROWS.get(event.key()) or event.text()
            if key and self.teleop.handle_key(key):
                self._tick()
                return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self.worker is not None:
            self.worker.stop()
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait(3000)
        super().closeEvent(event)
