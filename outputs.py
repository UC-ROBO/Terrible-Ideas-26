"""
Stage 5 - outputs: what happens with each FatigueResult.

    AlertOutputs   status -> Arduino (serial), speech, console line on every change
    Display        HUD window with the numbers behind the decision, plus key handling

Both only read the FrameRecord; nothing here feeds back into the earlier stages.
"""

import random
import shutil
import subprocess
import time

import cv2

from fatigue import CALIBRATING, DROWSY
from features import LEFT_EYE, MOUTH, RIGHT_EYE

COLOURS = {  # BGR
    "ALERT": (80, 200, 80),
    "TIRED": (0, 165, 255),
    "DROWSY": (0, 0, 255),
    "CALIBRATING": (200, 200, 200),
    "NO FACE": (150, 150, 150),
}


# --------------------------------------------------------------------------- speech

class Speaker:
    """Speaks a random message from the config when the status changes.

    Runs the OS speech engine as a background process, so the pipeline never pauses
    while it talks. Linux/Pi: espeak-ng (sudo apt install espeak-ng). macOS: built-in `say`.
    """

    def __init__(self, speech_cfg):
        self.cfg = speech_cfg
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
        options = self.cfg.messages.get(status)
        if not options:
            return None
        choices = [m for m in options if m != self.last_message.get(status)] or options
        msg = random.choice(choices)
        self.last_message[status] = msg
        return msg

    def on_status_change(self, status, prev_status):
        if status not in self.cfg.messages:
            return
        now = time.monotonic()
        escalating = status == DROWSY and prev_status != DROWSY
        if not escalating and now - self.last_spoken_at < self.cfg.cooldown:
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
        rate = str(self.cfg.rate)
        rate_flag = ["-r", rate] if self.engine == "say" else ["-s", rate]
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


# --------------------------------------------------------------------------- alerts

class AlertOutputs:
    """Sends the status to the Arduino, speaks and prints when it changes."""

    def __init__(self, arduino=None, speaker=None, teleop=None):
        self.arduino = arduino
        self.speaker = speaker
        self.teleop = teleop
        self.prev_status = None

    def update(self, res):
        if self.arduino:
            self.arduino.send(res.status)
            if self.teleop:
                self.arduino.drive(*self.teleop.wheel_speeds())
        if res.status != self.prev_status:
            why = f" - {res.reason}" if res.reason else ""
            print(f"{time.strftime('%H:%M:%S')}  {res.status}{why}"
                  f"  (PERCLOS {res.perclos * 100:.0f}%, yawns {res.yawns},"
                  f" nods {res.nods}, blinks {res.blink_rate:.0f}/min)")
            if self.speaker:
                self.speaker.on_status_change(res.status, self.prev_status)
            self.prev_status = res.status

    def close(self):
        if self.teleop:
            self.teleop.close()  # restores the terminal
        if self.arduino:  # close() also sends a stop to the motors
            self.arduino.close()
        if self.speaker:
            self.speaker.close()


# --------------------------------------------------------------------------- HUD window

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
