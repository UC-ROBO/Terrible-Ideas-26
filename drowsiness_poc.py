"""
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

from arduino_link import ArduinoLink  # noqa: E402
from capture import open_source  # noqa: E402
from config import ConfigError, load_config, resolve_path  # noqa: E402
from fatigue import FatigueDetector  # noqa: E402
from frame_logger import FrameLogger  # noqa: E402
from landmarks import FaceTracker  # noqa: E402
from outputs import AlertOutputs, Display, Speaker  # noqa: E402
from pipeline import Pipeline  # noqa: E402
from teleop import KeyboardTeleop  # noqa: E402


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
