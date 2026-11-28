<h1 align="center">Real-Time Driver Fatigue Monitor built with MediaPipe</h1>
<h3 align="center">By Ruhan Shafi</h3>

Built upon the original work from UC ROBO & DEVS @ UNSW's Terrible Ideas Hackathon 2026 submission.

A Raspberry Pi watches the driver through a camera, works out how tired they look, and tells an
Arduino to warn them with LEDs, a buzzer and a stepper.

## How it works

- **MediaPipe Face Landmarker** gives 478 face landmarks, blendshapes (e.g. `eyeBlinkLeft`,
  `jawOpen`) and a head-pose matrix for every frame.
- **Signals:** per-eye Eye Aspect Ratio (EAR) against your calibrated open-eye baseline,
  time-weighted PERCLOS over 30 s, long eye closures, blink rate / duration / lid speed,
  yawns (Mouth Aspect Ratio against your calibrated resting mouth) and head nods.
- **Robustness:** EAR is smoothed with a one-euro filter and uses separate close / open
  thresholds. When you look down, eye closure comes from the blendshapes instead of EAR; when
  your head is turned, the eye facing the camera counts most; squinting during a yawn is ignored.
- **Status:** `ALERT`, `TIRED` or `DROWSY`. Escalation is immediate; stepping back down needs the
  lower level to hold for 3 s, so the status doesn't flicker.
- **Face lost while impaired:** if your face disappears while your eyes were closed, your head was
  dropping, or you were already `TIRED` / `DROWSY`, the monitor escalates to `DROWSY` instead of
  going quiet. A face lost while alert shows `NO FACE`.

| File | What it does |
| --- | --- |
| `drowsiness_poc.py` | Camera / video input, MediaPipe, window, speech, serial output |
| `fatigue.py` | All the fatigue logic (no camera needed, so it can be tested) |
| `arduino_link.py` | Background-thread serial link with heartbeat and auto-reconnect |
| `teleop.py` | Keyboard driving of the robot |
| `drowsiness_actions/drowsiness_actions.ino` | Arduino sketch: motors, stepper, LEDs, buzzer |
| `test_fatigue.py` | Unit tests for `fatigue.py` |

## Setup

On a Raspberry Pi (64-bit Raspberry Pi OS) or a laptop:

```bash
sudo apt install espeak-ng          # offline text-to-speech (optional)
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

The face landmarker model (~4 MB) downloads on the first run.

**Arduino:** install the "Adafruit Motor Shield library" (AFMotor, the original v1 library) and
upload `drowsiness_actions/drowsiness_actions.ino`. Wiring is described at the top of the sketch.
Use an **active** buzzer on A0: `tone()` would take over Timer2 and break the M1/M2 drive motors.

## Usage

```bash
python drowsiness_poc.py                        # camera 0, preview window, auto-detect Arduino
python drowsiness_poc.py --source 1             # another camera
python drowsiness_poc.py --source drive.mp4     # replay a recording
python drowsiness_poc.py --headless             # no window (over SSH)
python drowsiness_poc.py --no-serial --no-tts   # laptop testing, no Arduino, no speech
python drowsiness_poc.py --drive                # also drive the robot from the keyboard
python teleop.py                                # just drive
```

For the first 3 seconds, look at the camera with your eyes open and mouth closed to calibrate.
Keys in the window: `q` quit, `c` recalibrate.

If the HUD's pitch goes negative when you look down, set `pitch_sign = -1.0` in `Config` in
`fatigue.py`. All thresholds live in that `Config` class.

## Tests

```bash
python -m unittest test_fatigue -v
```
