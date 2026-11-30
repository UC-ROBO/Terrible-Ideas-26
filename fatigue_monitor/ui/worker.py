"""
Runs the pipeline (stages 1-4), the alerts and the logger in a background thread.

The window never does detection work: it only paints what the worker hands it. Alerts
(Arduino, speech) and logging happen here for every frame, so they keep going even if the
window is busy or minimised. Only the newest frame is sent to the window; if it hasn't
painted the last one yet, the frame is skipped for display (never for detection).
"""

import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from fatigue_monitor.core.capture import open_source
from fatigue_monitor.core.fatigue import FatigueDetector
from fatigue_monitor.core.landmarks import FaceTracker
from fatigue_monitor.core.pipeline import Pipeline

# Closed outlines drawn over the video (MediaPipe face-mesh contour indices). These are
# for looks only; the measurements use the 6-point / 4-point sets in features.py.
OUTLINES = {
    "right_eye": [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246],
    "left_eye": [263, 249, 390, 373, 374, 380, 381, 382, 362, 398, 384, 385, 386, 387, 388, 466],
    "mouth": [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39,
              40, 185],
}


@dataclass
class UiFrame:
    image: QImage
    result: object            # FatigueResult
    t: float                  # pipeline time (s)
    outlines: dict = field(default_factory=dict)   # name -> [(x, y)] in image pixels
    calibration: float = 1.0  # 0..1
    fps: float = 0.0
    timings: dict = field(default_factory=dict)
    source_live: bool = True


class MonitorWorker(QObject):
    """Call run() in a QThread. Control it with stop() / recalibrate() from any thread."""

    frame_ready = Signal(object)    # UiFrame
    message = Signal(str)           # progress text while starting ("Loading face model...")
    failed = Signal(str)            # could not start / crashed
    finished = Signal(str)          # "stopped" or "ended" (video file finished)

    def __init__(self, cfg, source, alerts=None, logger=None):
        super().__init__()
        self.cfg = cfg
        self.source_spec = source
        self.alerts = alerts
        self.logger = logger
        self._running = True
        self._recalibrate = False
        self._shown = threading.Event()
        self._shown.set()

    # ----- called from the UI thread
    def stop(self):
        self._running = False

    def recalibrate(self):
        self._recalibrate = True

    def frame_shown(self):
        """The window painted the last frame; the next one may be sent."""
        self._shown.set()

    # ----- worker thread
    def run(self):
        source = None
        reason = "stopped"
        try:
            self.message.emit("Opening camera..." if str(self.source_spec).isdigit()
                              else "Opening video...")
            try:
                source = open_source(self.source_spec, self.cfg.camera)
            except SystemExit as e:          # capture.py reports problems this way
                reason = "failed"
                self.failed.emit(str(e))
                return
            self.message.emit("Loading the face model...")
            detector = FatigueDetector(self.cfg.detector)
            with FaceTracker(self.cfg.model) as tracker:
                reason = self._loop(Pipeline(source, tracker, detector), detector, source)
        except Exception as e:  # noqa: BLE001 - show any crash in the window, don't vanish
            self.failed.emit(f"{type(e).__name__}: {e}")
            reason = "failed"
        finally:
            if source is not None:
                source.release()
            if reason != "failed":
                self.finished.emit(reason)

    def _loop(self, pipeline, detector, source):
        fps, fps_t, fps_n = 0.0, time.monotonic(), 0
        play_start = None                        # video files play at their real speed
        while self._running:
            if self._recalibrate:
                self._recalibrate = False
                detector.reset()

            record = pipeline.step()
            if record is None:
                return "ended" if not source.live else "stopped"

            t = time.perf_counter()
            if self.alerts:
                self.alerts.update(record.result)
            extra = {"output": (time.perf_counter() - t) * 1000}
            if self.logger:
                self.logger.write(record, extra)

            now = time.monotonic()
            fps_n += 1
            if now - fps_t >= 1.0:
                fps, fps_t, fps_n = fps_n / (now - fps_t), now, 0

            if self._shown.is_set():
                self._shown.clear()
                self.frame_ready.emit(self._ui_frame(record, detector, fps, source,
                                                     dict(record.timings, **extra)))

            if not source.live:
                if play_start is None:
                    play_start = now - record.frame.t
                ahead = record.frame.t - (time.monotonic() - play_start)
                if ahead > 0:
                    time.sleep(min(ahead, 0.25))
        return "stopped"

    @staticmethod
    def _ui_frame(record, detector, fps, source, timings):
        img = record.image
        h, w = img.shape[:2]
        # QImage only wraps the numpy buffer, so copy it before the buffer is reused
        qimg = QImage(img.data, w, h, img.strides[0], QImage.Format.Format_BGR888).copy()
        outlines = {}
        if record.face is not None:
            pts = record.face.pts
            outlines = {name: [(float(pts[i][0]), float(pts[i][1])) for i in idx]
                        for name, idx in OUTLINES.items()}
        return UiFrame(qimg, record.result, record.frame.t, outlines,
                       detector.calibration_progress(record.frame.t), fps, timings, source.live)
