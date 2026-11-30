"""
ARCHIVED - the original proof of concept, kept for reference.

Replaced by app.py: the desktop app, or `python app.py --headless` for the same terminal-only
use. This file still runs (python archive/drowsiness_poc.py ...) and uses the current
pipeline, but with the old OpenCV HUD window below instead of the desktop app.

Drowsiness detection - proof of concept (Raspberry Pi + Arduino).

A one-way pipeline (see pipeline.py):
    capture -> landmarks (MediaPipe) -> features -> fatigue decision -> outputs
with a per-frame CSV logger recording every stage's output and timing.

Setup (Raspberry Pi OS 64-bit):
    sudo apt install espeak-ng          # offline text-to-speech
    pip install -r requirements.txt

Run:
    python drowsiness_poc.py                          # window, camera 0, auto-detect Arduino
    python drowsiness_poc.py --source 1               # another camera
    python drowsiness_poc.py --source drive.mp4       # replay a recording (uses its timestamps)
    python drowsiness_poc.py --log run.csv            # log every frame (.csv or .csv.gz)
    python drowsiness_poc.py --config my.yaml         # other settings (default: config.yaml)
    python drowsiness_poc.py --headless               # no window (e.g. no monitor / over SSH)
    python drowsiness_poc.py --port /dev/ttyACM0      # pick the Arduino port explicitly
    python drowsiness_poc.py --no-serial              # run without an Arduino (laptop testing)
    python drowsiness_poc.py --no-tts                 # no spoken messages
    python drowsiness_poc.py --drive                  # also drive the robot with the keyboard
    python teleop.py                                  # just drive, no camera

All tunables are in config.yaml. The first run downloads the face landmarker model (~4 MB).
For the first 3 seconds, look at the camera with your eyes open and mouth closed to calibrate.

Keys (window mode):  q = quit   c = recalibrate
With --drive:        w/a/s/d or arrows = drive, x/space = stop, +/- = speed
"""

import argparse
import os
import sys
import time
from pathlib import Path

# The pip OpenCV wheel's Qt window looks for fonts inside the package and warns when
# it can't find them. Point it at the system fonts instead (must happen before cv2 loads).
if sys.platform.startswith("linux") and Path("/usr/share/fonts").is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", "/usr/share/fonts")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder

import cv2  # noqa: E402

from fatigue_monitor.hardware.arduino_link import ArduinoLink  # noqa: E402
from fatigue_monitor.core.capture import open_source  # noqa: E402
from fatigue_monitor.config import ConfigError, load_config, resolve_path  # noqa: E402
from fatigue_monitor.core.fatigue import FatigueDetector  # noqa: E402
from fatigue_monitor.core.frame_logger import FrameLogger  # noqa: E402
from fatigue_monitor.core.landmarks import FaceTracker  # noqa: E402
from fatigue_monitor.alerts.outputs import AlertOutputs  # noqa: E402
from fatigue_monitor.alerts.speech import Speaker  # noqa: E402
from fatigue_monitor.core.fatigue import CALIBRATING, DROWSY  # noqa: E402
from fatigue_monitor.core.features import LEFT_EYE, MOUTH, RIGHT_EYE  # noqa: E402
from fatigue_monitor.core.pipeline import Pipeline  # noqa: E402
from fatigue_monitor.hardware.teleop import KeyboardTeleop  # noqa: E402


# --------------------------------------------------------------------------- old HUD window

COLOURS = {  # BGR
    "ALERT": (80, 200, 80),
    "TIRED": (0, 165, 255),
    "DROWSY": (0, 0, 255),
    "CALIBRATING": (200, 200, 200),
    "NO FACE": (150, 150, 150),
}


def put(frame, text, y, colour=(255, 255, 255), scale=0.6, thickness=1):
    cv2.putText(frame, text, (15, y), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, thickness, cv2.LINE_AA)


def darken(frame, x1, y1, x2, y2, alpha=0.55):
    """Dim a rectangle so text drawn on it stays readable, without outlining each line."""
    roi = frame[y1:y2, x1:x2]
    frame[y1:y2, x1:x2] = (roi * (1 - alpha)).astype(frame.dtype)


class Display:
    """Draws the HUD and reads keys. show() returns "quit", "recalibrate" or None."""

    WINDOW = "Drowsiness PoC"

    def __init__(self, detector_cfg, arduino=None, teleop=None):
        self.cfg = detector_cfg
        self.arduino = arduino
        self.teleop = teleop
        self.fps, self._fps_t, self._fps_n = 0.0, time.monotonic(), 0

    def show(self, record):
        now = time.monotonic()
        self._fps_n += 1
        if now - self._fps_t >= 1.0:
            self.fps, self._fps_t, self._fps_n = self._fps_n / (now - self._fps_t), now, 0

        frame = record.image.copy()
        pts = record.face.pts if record.face is not None else None
        self.draw_hud(frame, record.result, pts, record.timings.get("landmarks"))
        cv2.imshow(self.WINDOW, frame)
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            return "quit"
        if key == ord("c"):
            return "recalibrate"
        if self.teleop and key != 255:
            self.teleop.handle_key(chr(key))
        return None

    def draw_hud(self, frame, res, pts, landmarks_ms=None):
        cfg, arduino, teleop = self.cfg, self.arduino, self.teleop
        h, w = frame.shape[:2]
        if pts is not None:
            for i in LEFT_EYE + RIGHT_EYE + MOUTH:
                cv2.circle(frame, tuple(pts[i].astype(int)), 2, (255, 255, 0), -1)
        status = res.status
        colour = COLOURS[status]
        darken(frame, 0, 0, min(w, 460), 290)
        darken(frame, 0, h - (60 if teleop else 35), min(w, 420), h)
        put(frame, status, 40, colour, scale=1.1, thickness=2)
        if res.reason:
            put(frame, res.reason, 65, colour)
        if status == CALIBRATING:
            put(frame, "Look at the camera, eyes open, mouth closed", 65)
        if res.ear is not None:
            base_txt = f" (baseline {res.baseline_ear:.3f})" if res.baseline_ear else ""
            put(frame, f"EAR {res.ear:.3f}{base_txt}", 95)
        if res.ratio is not None:
            put(frame, f"Eye open {res.ratio * 100:.0f}%  [{res.eye_source}]"
                + ("  CLOSED" if res.closed else ""), 120)
        if res.mar is not None:
            thr = f" / yawn > {res.yawn_threshold:.2f}" if res.yawn_threshold else ""
            put(frame, f"MAR {res.mar:.2f}{thr}", 145)
        if res.pitch is not None:
            put(frame, f"Pitch {res.pitch:+.0f}  yaw {res.yaw:+.0f}  roll {res.roll:+.0f}", 170)
        perclos = f"{res.perclos * 100:.0f}%" if res.perclos_valid else "warming up"
        put(frame, f"PERCLOS ({int(cfg.perclos_window)}s) {perclos}", 195)
        put(frame, f"Eyes closed {res.closure:.1f}s  (longest {res.longest_closure:.1f}s)", 220)
        put(frame, f"Blinks {res.blink_rate:.0f}/min  {res.blink_duration * 1000:.0f} ms"
            f"  lid {res.close_speed:.1f}/{res.reopen_speed:.1f}", 245)
        put(frame, f"Yawns {res.yawns}  nods {res.nods}  (last {int(cfg.yawn_window)}s)", 270)
        link = "off" if not arduino else ("ok" if arduino.connected else "--")
        lm = f"  mesh {landmarks_ms:.0f} ms" if landmarks_ms is not None else ""
        put(frame, f"q: quit  c: recalibrate  {self.fps:.0f} FPS{lm}  Arduino {link}",
            h - 15, (180, 180, 180), scale=0.5)
        if teleop:
            put(frame, f"Drive: {teleop.describe()}", h - 40, (255, 255, 255), scale=0.5)
        if status == DROWSY:
            cv2.rectangle(frame, (0, 0), (w - 1, h - 1), colour, 12)

    def close(self):
        cv2.destroyAllWindows()


# --------------------------------------------------------------------------- main

def parse_args():
    ap = argparse.ArgumentParser(description="Realtime drowsiness detector")
    ap.add_argument("--config", help="settings file (default: config.yaml next to this script)")
    ap.add_argument("--source", default="0",
                    help="camera number (0, 1, ...), /dev/videoN, or a video file (default 0)")
    ap.add_argument("--camera", dest="source", help=argparse.SUPPRESS)  # old name for --source
    ap.add_argument("--width", type=int, help="capture width (default: from config)")
    ap.add_argument("--height", type=int, help="capture height (default: from config)")
    ap.add_argument("--log", help="per-frame CSV log (.csv or .csv.gz); overrides the config")
    ap.add_argument("--port", help="Arduino serial port (default: from config, else auto-detect)")
    ap.add_argument("--no-serial", action="store_true", help="don't talk to an Arduino")
    ap.add_argument("--headless", action="store_true", help="no preview window")
    ap.add_argument("--no-tts", action="store_true", help="don't speak messages")
    ap.add_argument("--drive", action="store_true",
                    help="also drive the robot with the keyboard (see teleop.py for keys)")
    ap.add_argument("--hold", action="store_true", help="with --drive: only move while a key is held")
    ap.add_argument("--speed", type=int, help="with --drive: starting speed 0..255")
    return ap.parse_args()


def build_config(args):
    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        raise SystemExit(f"Config error: {e}")
    # Command-line flags win over the file
    if args.width:
        cfg.camera.width = args.width
    if args.height:
        cfg.camera.height = args.height
    if args.port:
        cfg.serial.port = args.port
    if args.no_serial:
        cfg.serial.enabled = False
    if args.no_tts:
        cfg.speech.enabled = False
    return cfg


def main():
    args = parse_args()
    cfg = build_config(args)

    # Stage 5 sinks first, so --drive errors show before the camera opens
    arduino = ArduinoLink(cfg.serial.port, cfg.serial) if cfg.serial.enabled else None
    teleop = None
    if args.drive:
        if arduino is None:
            raise SystemExit("--drive needs the Arduino, so it can't be used with --no-serial.")
        teleop = KeyboardTeleop(args.speed, args.hold, cfg.teleop)
        has_terminal = teleop.start()  # keys typed in the terminal (works over SSH)
        if not has_terminal and args.headless:
            raise SystemExit("--drive --headless needs an interactive terminal for the keys.")
        print("Driving: w/a/s/d or arrows, x/space = stop, +/- = speed"
              + ("" if args.headless else " (keys work in the terminal or the camera window)"))
    alerts = AlertOutputs(arduino, Speaker(cfg.speech) if cfg.speech.enabled else None, teleop)
    display = None if args.headless else Display(cfg.detector, arduino, teleop)

    log_path = args.log or (str(resolve_path(cfg.logging.path)) if cfg.logging.path else None)
    logger = (FrameLogger(log_path, cfg.logging.flush_every, cfg.logging.blendshapes)
              if log_path else None)
    if logger:
        print(f"Logging every frame to {log_path}")

    source = open_source(args.source, cfg.camera)
    detector = FatigueDetector(cfg.detector)
    try:
        with FaceTracker(cfg.model) as tracker:
            pipeline = Pipeline(source, tracker, detector)
            while True:
                record = pipeline.step()                      # stages 1-4
                if record is None:
                    break

                t = time.perf_counter()                       # stage 5
                alerts.update(record.result)
                extra = {"output": (time.perf_counter() - t) * 1000}
                action = None
                if display:
                    t = time.perf_counter()
                    action = display.show(record)
                    extra["display"] = (time.perf_counter() - t) * 1000
                if logger:
                    logger.write(record, extra)

                if action == "quit":
                    break
                if action == "recalibrate":
                    detector.reset()
    except KeyboardInterrupt:
        pass
    finally:
        alerts.close()
        if logger:
            logger.close()
        source.release()
        if display:
            display.close()


if __name__ == "__main__":
    main()
