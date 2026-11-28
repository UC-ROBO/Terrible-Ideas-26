"""
Drowsiness detection - proof of concept (Raspberry Pi + Arduino).

Camera or video -> MediaPipe Face Landmarker (landmarks, blendshapes, head pose)
       -> per-eye EAR, MAR, head pitch/yaw/roll
       -> time-weighted PERCLOS, long eye closures, blinks, yawns, head nods
       -> ALERT / TIRED / DROWSY (with hysteresis), escalating if the face is lost
          while the driver looked impaired
       -> status sent to an Arduino over USB serial

The decision logic lives in fatigue.py; this file handles the camera, the window and output.

Setup (Raspberry Pi OS 64-bit):
    sudo apt install espeak-ng          # offline text-to-speech
    pip install -r requirements.txt

Run:
    python drowsiness_poc.py                          # window, camera 0, auto-detect Arduino
    python drowsiness_poc.py --source 1               # another camera
    python drowsiness_poc.py --source drive.mp4       # replay a recording (uses its timestamps)
    python drowsiness_poc.py --headless               # no window (e.g. no monitor / over SSH)
    python drowsiness_poc.py --port /dev/ttyACM0      # pick the Arduino port explicitly
    python drowsiness_poc.py --no-serial              # run without an Arduino (laptop testing)
    python drowsiness_poc.py --no-tts                 # no spoken messages
    python drowsiness_poc.py --drive                  # also drive the robot with the keyboard
    python teleop.py                                  # just drive, no camera

Needs arduino_link.py, fatigue.py and teleop.py in the same folder.
The first run downloads the face landmarker model (~4 MB) next to this script.
For the first 3 seconds, look at the camera with your eyes open and mouth closed to calibrate.

Serial protocol: see arduino_link.py.

Keys (window mode):  q = quit   c = recalibrate
With --drive:        w/a/s/d or arrows = drive, x/space = stop, +/- = speed
"""

import argparse
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

# The pip OpenCV wheel's Qt window looks for fonts inside the package and warns when
# it can't find them. Point it at the system fonts instead (must happen before cv2 loads).
if sys.platform.startswith("linux") and Path("/usr/share/fonts").is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", "/usr/share/fonts")

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

from arduino_link import ArduinoLink
from fatigue import (CALIBRATING, DROWSY, LEFT_EYE, MOUTH, RIGHT_EYE, Config,
                     FatigueDetector, observation_from_landmarks)
from teleop import KeyboardTeleop

MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
MODEL_PATH = Path(__file__).with_name("face_landmarker.task")

# --------------------------------------------------------------------------- spoken messages
# One message is picked at random each time the status changes to that state.
# PLACEHOLDERS - replace or add as many lines as you like. To speak on another state
# (e.g. "ALERT" or "NO FACE"), just add a new key with its own list.
VOICE_MESSAGES = {
    "TIRED": [
        "Have a Redbull.",
        "YEET.",
        "Fly, you fool.",
    ],
    "DROWSY": [
        "You need this Redbull.",
        "Think Fast Chucklenuts.",
        "You look like hell.",
    ],
}
SPEECH_COOLDOWN = 5.0   # seconds; extra guard against repeats
SPEECH_RATE = 160       # words per minute (espeak-ng / say)

COLOURS = {  # BGR
    "ALERT": (80, 200, 80),
    "TIRED": (0, 165, 255),
    "DROWSY": (0, 0, 255),
    "CALIBRATING": (200, 200, 200),
    "NO FACE": (150, 150, 150),
}


# --------------------------------------------------------------------------- text to speech

class Speaker:
    """Speaks a random message from VOICE_MESSAGES when the status changes.

    Runs the OS speech engine as a background process, so the detector never pauses
    while it talks. Linux/Pi: espeak-ng (sudo apt install espeak-ng). macOS: built-in `say`.
    """

    def __init__(self, messages=VOICE_MESSAGES):
        self.messages = messages
        self.proc = None
        self.last_message = {}
        self.last_spoken_at = 0.0
        self.engine = self._find_engine()
        if self.engine is None:
            print("No speech engine found - messages will only be printed. "
                  "On the Pi: sudo apt install espeak-ng")

    @staticmethod
    def _find_engine():
        for name in ("espeak-ng", "espeak", "say"):
            if shutil.which(name):
                return name
        return None

    def pick(self, status):
        """Random message for this status, avoiding the one used last time."""
        options = self.messages.get(status)
        if not options:
            return None
        choices = [m for m in options if m != self.last_message.get(status)] or options
        msg = random.choice(choices)
        self.last_message[status] = msg
        return msg

    def on_status_change(self, status, prev_status):
        if status not in self.messages:
            return
        now = time.monotonic()
        escalating = status == "DROWSY" and prev_status != "DROWSY"
        if not escalating and now - self.last_spoken_at < SPEECH_COOLDOWN:
            return
        msg = self.pick(status)
        if msg:
            self.say(msg)
            self.last_spoken_at = now

    def say(self, text):
        print(f"Speaking: {text}")
        if self.engine is None:
            return
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()  # newer message wins (e.g. DROWSY interrupts TIRED)
        rate_flag = ["-r", str(SPEECH_RATE)] if self.engine == "say" else ["-s", str(SPEECH_RATE)]
        try:
            self.proc = subprocess.Popen(
                [self.engine, *rate_flag, text],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as e:
            print(f"Speech failed: {e}")

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


# --------------------------------------------------------------------------- frame sources

class CameraSource:
    """Reads the camera in a background thread and keeps only the newest frame.

    CAP_PROP_BUFFERSIZE is ignored by many V4L2 drivers, so reading in the main loop can
    return frames that are several hundred ms old. Draining the camera continuously here
    means the detector always gets the latest one, and a slow frame never piles up a queue.
    """

    def __init__(self, index, width, height):
        self.cap = cv2.VideoCapture(index)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not self.cap.isOpened():
            raise SystemExit(f"Couldn't open camera {index} (try --source 1).")
        self.mirror = True
        self._cond = threading.Condition()
        self._frame, self._t, self._seq, self._read_seq = None, 0.0, 0, 0
        self._running = True
        self._thread = threading.Thread(target=self._reader, name="camera", daemon=True)
        self._thread.start()

    def _reader(self):
        while self._running:
            ok, frame = self.cap.read()
            t = time.monotonic()
            with self._cond:
                if not ok:
                    self._running = False
                else:
                    self._frame, self._t, self._seq = frame, t, self._seq + 1
                self._cond.notify_all()

    def read(self, timeout=2.0):
        """(ok, frame, timestamp). Waits for a frame newer than the last one returned."""
        with self._cond:
            self._cond.wait_for(lambda: self._seq != self._read_seq or not self._running, timeout)
            if self._seq == self._read_seq:
                return False, None, None
            self._read_seq = self._seq
            return True, self._frame, self._t

    def release(self):
        self._running = False
        self._thread.join(timeout=1.0)
        self.cap.release()


class VideoFileSource:
    """Reads every frame of a recording in order, timestamped by the video, not the clock."""

    def __init__(self, path):
        self.cap = cv2.VideoCapture(str(path))
        if not self.cap.isOpened():
            raise SystemExit(f"Couldn't open video file {path}.")
        self.mirror = False
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.n = 0

    def read(self):
        ok, frame = self.cap.read()
        if not ok:
            return False, None, None
        t = self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        if t <= 0 and self.n:  # some containers don't report positions
            t = self.n / self.fps
        self.n += 1
        return True, frame, t

    def release(self):
        self.cap.release()


def open_source(source, width, height):
    if source.isdigit():
        return CameraSource(int(source), width, height)
    if source.startswith("/dev/video"):
        return CameraSource(source, width, height)
    if not Path(source).exists():
        raise SystemExit(f"--source {source!r} is neither a camera number nor an existing file.")
    return VideoFileSource(source)


# --------------------------------------------------------------------------- helpers

def ensure_model():
    if not MODEL_PATH.exists():
        print("Downloading face landmarker model...")
        urllib.request.urlretrieve(MODEL_URL, MODEL_PATH)


def put(frame, text, y, colour=(255, 255, 255), scale=0.6, thickness=1):
    cv2.putText(frame, text, (15, y), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, thickness, cv2.LINE_AA)


def darken(frame, x1, y1, x2, y2, alpha=0.55):
    """Dim a rectangle so text drawn on it stays readable, without outlining each line."""
    roi = frame[y1:y2, x1:x2]
    frame[y1:y2, x1:x2] = (roi * (1 - alpha)).astype(frame.dtype)


def parse_args():
    ap = argparse.ArgumentParser(description="Realtime drowsiness detector")
    ap.add_argument("--source", default="0",
                    help="camera number (0, 1, ...), /dev/videoN, or a video file (default 0)")
    ap.add_argument("--camera", dest="source", help=argparse.SUPPRESS)  # old name for --source
    ap.add_argument("--width", type=int, default=640, help="capture width (lower = faster)")
    ap.add_argument("--height", type=int, default=480, help="capture height")
    ap.add_argument("--port", help="Arduino serial port (default: auto-detect)")
    ap.add_argument("--no-serial", action="store_true", help="don't talk to an Arduino")
    ap.add_argument("--headless", action="store_true", help="no preview window")
    ap.add_argument("--no-tts", action="store_true", help="don't speak messages")
    ap.add_argument("--drive", action="store_true",
                    help="also drive the robot with the keyboard (see teleop.py for keys)")
    ap.add_argument("--hold", action="store_true", help="with --drive: only move while a key is held")
    ap.add_argument("--speed", type=int, default=150, help="with --drive: starting speed 0..255")
    return ap.parse_args()


def draw_hud(frame, res, pts, cfg, fps, arduino, teleop):
    h, w = frame.shape[:2]
    if pts is not None:
        for i in LEFT_EYE + RIGHT_EYE + MOUTH:
            cv2.circle(frame, tuple(pts[i].astype(int)), 2, (255, 255, 0), -1)
    status = res.status
    colour = COLOURS[status]
    darken(frame, 0, 0, min(w, 460), 290)
    darken(frame, 0, h - (60 if teleop else 35), min(w, 380), h)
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
    put(frame, f"q: quit  c: recalibrate  {fps:.0f} FPS  Arduino {link}",
        h - 15, (180, 180, 180), scale=0.5)
    if teleop:
        put(frame, f"Drive: {teleop.describe()}", h - 40, (255, 255, 255), scale=0.5)
    if status == DROWSY:
        cv2.rectangle(frame, (0, 0), (w - 1, h - 1), colour, 12)


# --------------------------------------------------------------------------- main

def main():
    args = parse_args()
    ensure_model()
    options = vision.FaceLandmarkerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=vision.RunningMode.VIDEO,
        num_faces=1,
        output_face_blendshapes=True,                # eyeBlinkLeft/Right, jawOpen, ...
        output_facial_transformation_matrixes=True,  # 4x4 matrix -> pitch / yaw / roll
    )

    source = open_source(args.source, args.width, args.height)
    arduino = None if args.no_serial else ArduinoLink(args.port)
    speaker = None if args.no_tts else Speaker()

    teleop = None
    if args.drive:
        if arduino is None:
            raise SystemExit("--drive needs the Arduino, so it can't be used with --no-serial.")
        teleop = KeyboardTeleop(args.speed, args.hold)
        has_terminal = teleop.start()  # keys typed in the terminal (works over SSH)
        if not has_terminal and args.headless:
            raise SystemExit("--drive --headless needs an interactive terminal for the keys.")
        print("Driving: w/a/s/d or arrows, x/space = stop, +/- = speed"
              + ("" if args.headless else " (keys work in the terminal or the camera window)"))

    cfg = Config()
    detector = FatigueDetector(cfg)
    last_ts = -1
    prev_status = None
    fps, fps_t, fps_n = 0.0, time.monotonic(), 0

    try:
        with vision.FaceLandmarker.create_from_options(options) as landmarker:
            while True:
                ok, frame, now = source.read()
                if not ok:
                    break
                if source.mirror:
                    frame = cv2.flip(frame, 1)
                h, w = frame.shape[:2]

                ts = max(last_ts + 1, int(now * 1000))  # must strictly increase
                last_ts = ts
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                result = landmarker.detect_for_video(
                    mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts
                )

                obs = pts = None
                if result.face_landmarks:
                    pts = np.array([(lm.x * w, lm.y * h) for lm in result.face_landmarks[0]])
                    blendshapes = ({c.category_name: c.score for c in result.face_blendshapes[0]}
                                   if result.face_blendshapes else None)
                    matrix = (result.facial_transformation_matrixes[0]
                              if result.facial_transformation_matrixes else None)
                    obs = observation_from_landmarks(pts, blendshapes, matrix)

                res = detector.update(now, obs)
                status = res.status

                # Output
                if arduino:
                    arduino.send(status)
                    if teleop:
                        arduino.drive(*teleop.wheel_speeds())
                if status != prev_status:
                    why = f" - {res.reason}" if res.reason else ""
                    print(f"{time.strftime('%H:%M:%S')}  {status}{why}"
                          f"  (PERCLOS {res.perclos * 100:.0f}%, yawns {res.yawns},"
                          f" nods {res.nods}, blinks {res.blink_rate:.0f}/min)")
                    if speaker:
                        speaker.on_status_change(status, prev_status)
                    prev_status = status

                wall = time.monotonic()
                fps_n += 1
                if wall - fps_t >= 1.0:
                    fps, fps_t, fps_n = fps_n / (wall - fps_t), wall, 0

                if args.headless:
                    continue

                draw_hud(frame, res, pts, cfg, fps, arduino, teleop)
                cv2.imshow("Drowsiness PoC", frame)
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("c"):
                    detector.reset()
                elif teleop and key != 255:
                    teleop.handle_key(chr(key))
    except KeyboardInterrupt:
        pass
    finally:
        if teleop:
            teleop.close()  # restores the terminal
        if arduino:  # close() also sends a stop to the motors
            arduino.close()
        if speaker:
            speaker.close()
        source.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
