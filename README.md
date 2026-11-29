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

## Pipeline

Every frame flows one way through five stages, so each can be built, tested and benchmarked
on its own:

```
capture ──► landmarks ──► features ──► fatigue decision ──► outputs
(camera/     (MediaPipe)   (EAR, MAR,    (PERCLOS, blinks,    (Arduino, speech,
 video)                     pose,         yawns, nods,          console, HUD)
                            quality)      hysteresis)
     └──────────────── per-frame logger (values + time per stage) ───────────────┘
```

Capture and the Arduino serial link each run in their own thread, so a slow camera or a
reconnecting Arduino never freezes detection.

| File | Stage / role |
| --- | --- |
| `drowsiness_poc.py` | Entry point: reads the config and flags, wires the stages together |
| `capture.py` | 1. Camera (background thread, newest frame only) or video file (every frame) |
| `landmarks.py` | 2. MediaPipe Face Landmarker: landmarks, blendshapes, head-pose matrix |
| `features.py` | 3. EAR, MAR, pitch/yaw/roll, face brightness and tracking quality |
| `fatigue.py` | 4. Fatigue decision: PERCLOS, closures, blinks, yawns, nods, face-lost escalation |
| `outputs.py` | 5. Arduino status, speech, console log, HUD window |
| `pipeline.py` | Runs stages 1-4 for one frame and times each stage |
| `frame_logger.py` | Per-frame CSV log |
| `config.py`, `config.yaml` | All settings |
| `arduino_link.py` | Background-thread serial link with heartbeat and auto-reconnect |
| `teleop.py` | Keyboard driving of the robot |
| `drowsiness_actions/drowsiness_actions.ino` | Arduino sketch: motors, stepper, LEDs, buzzer |
| `test_*.py` | Unit tests (no camera, MediaPipe or Arduino needed) |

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
python drowsiness_poc.py --source drive.mp4     # replay a recording (uses the video's timestamps)
python drowsiness_poc.py --log run.csv          # log every frame (.csv or .csv.gz)
python drowsiness_poc.py --config night.yaml    # use other settings
python drowsiness_poc.py --headless             # no window (over SSH)
python drowsiness_poc.py --no-serial --no-tts   # laptop testing, no Arduino, no speech
python drowsiness_poc.py --drive                # also drive the robot from the keyboard
python teleop.py                                # just drive
```

For the first 3 seconds, look at the camera with your eyes open and mouth closed to calibrate.
Keys in the window: `q` quit, `c` recalibrate.

## Configuration

Every setting lives in `config.yaml`: thresholds, camera size, speech messages, serial timing,
teleop speeds and logging. Delete a key to fall back to its built-in default. A misspelt or
mistyped key stops the program with an error naming it, so a typo can't be silently ignored.
Command-line flags (`--width`, `--port`, `--no-serial`, `--log`, ...) override the file.

If the HUD's pitch goes negative when you look down, set `detector.pitch_sign: -1.0`.

## Per-frame log

`--log run.csv` (or `logging.path` in the config) writes one row per frame:

- the status and the numbers behind it (PERCLOS, closure time, blink rate, yawns, nods, ...)
- raw features: EAR for each eye, MAR, pitch / yaw / roll, the blendshape eye scores
- tracking quality: face size, fraction of the face in frame, landmark jitter
- lighting: face-region and whole-frame brightness (0-255), face contrast
- milliseconds spent in each stage (`ms_capture`, `ms_landmarks`, ...) and `ms_total`
- all 52 MediaPipe blendshapes (`bs_*`), unless `logging.blendshapes: false`

No images are ever stored. Logs are git-ignored because they describe real people's faces.
MediaPipe runs face detection and the landmark mesh in one call, so `ms_landmarks` covers both.

## Tests

```bash
python -m unittest discover -p "test_*.py" -v
```
