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
 video)                     pose,         yawns, nods,          notifications,
                            quality)      hysteresis)           app window)
     └──────────────── per-frame logger (values + time per stage) ───────────────┘
```

Capture and the Arduino serial link each run in their own thread, so a slow camera or a
reconnecting Arduino never freezes detection.

```
app.py                         Start here: the desktop app, or --headless for terminal only
config.yaml                    Every setting
fatigue_monitor/
  core/                        The pipeline
    capture.py                 1. Camera (background thread, newest frame only) or video file
    landmarks.py               2. MediaPipe Face Landmarker: landmarks, blendshapes, head pose
    features.py                3. EAR, MAR, pitch/yaw/roll, face brightness, tracking quality
    fatigue.py                 4. Decision: PERCLOS, closures, blinks, yawns, nods, face lost
    pipeline.py                Runs stages 1-4 for one frame and times each stage
    frame_logger.py            Per-frame CSV log
  alerts/                      5. Outputs
    outputs.py                 Sends each result to the Arduino, speech and notifications
    speech.py                  Spoken messages (espeak-ng / say)
    notify.py                  System notifications (notify-send / osascript / tray icon)
  hardware/
    arduino_link.py            Background-thread serial link, heartbeat, auto-reconnect
    teleop.py                  Keyboard driving of the robot
  ui/                          PySide6 desktop app (window, widgets, pipeline thread, tray)
  plain_language.py            Results in everyday words (shared by the app and notifications)
  config.py                    Loads config.yaml into typed settings
  runtime.py                   Command-line options and output setup shared by both modes
  headless.py                  Terminal-only mode
models/face_landmarker.task    MediaPipe model (downloaded if missing)
arduino/drowsiness_actions/    Arduino sketch: motors, stepper, LEDs, buzzer
tests/                         Unit tests (no camera, MediaPipe or Arduino needed)
archive/drowsiness_poc.py      The original proof of concept with its OpenCV HUD (reference only)
```

## Setup

On a Raspberry Pi (64-bit Raspberry Pi OS) or a laptop:

```bash
sudo apt install espeak-ng          # offline text-to-speech (optional)
sudo apt install libnotify-bin      # desktop notifications on Linux (usually already there)
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

The face landmarker model (~4 MB) downloads on the first run.

**Arduino:** install the "Adafruit Motor Shield library" (AFMotor, the original v1 library) and
upload `arduino/drowsiness_actions/drowsiness_actions.ino`. Wiring is described at the top of the sketch.
Use an **active** buzzer on A0: `tone()` would take over Timer2 and break the M1/M2 drive motors.

## Running it

```bash
python app.py                           # first camera, auto-detect the Arduino
python app.py --source drive.mp4        # replay a recording at its real speed
python app.py --no-serial --no-tts      # laptop demo: no Arduino, no speech
python app.py --fullscreen              # e.g. on the Pi's touchscreen
python app.py --headless                # no window: terminal only (a Pi over SSH, no screen)
python app.py --log run.csv             # log every frame (.csv or .csv.gz)
python app.py --config night.yaml       # use other settings
python app.py --drive                   # also drive the robot from the keyboard
python app.py --no-notify               # no system notifications
python -m fatigue_monitor.hardware.teleop   # just drive, no camera
```

For the first 3 seconds, look at the camera with your eyes open and mouth closed to calibrate.

Built for people who aren't engineers: a large status card ("Alert", "Getting tired", "Drowsy")
with the reason in plain words, six measurement cards coloured green / orange / red against the
detector's own thresholds, a two-minute timeline of eye openness and status, and a log of every
change. **How it works** explains the method in plain English; **Technical details** shows the raw
numbers (EAR, MAR, head pose, PERCLOS, per-stage timing) for engineers.

The pipeline, alerts and logger run in a background thread, so the window never slows detection
down. Cameras are listed by name, and a recording can be opened from the source menu.

Keys: `Space` start/stop, `C` recalibrate, `I` how it works, `D` technical details,
`F11` fullscreen, `Ctrl+Q` quit. With `--drive`: `w/a/s/d` or arrows, `x` stop, `+/-` speed.

## Notifications

When the driver becomes **Getting tired** or **Drowsy**, a system notification pops up with the
reason in plain words, e.g. *"Drowsy: Eyes have been closed for 1.8 seconds. Pull over safely and
take a break."* This works on its own, in both the window and `--headless` mode.

- **Linux / Raspberry Pi desktop:** `notify-send`. Drowsy is sent as critical, so it stays until
  dismissed; Getting tired disappears after `notifications.timeout` seconds.
- **macOS:** Notification Centre, with a sound for Drowsy.
- **Windows, or Linux without a notification service:** the app's tray icon.
- **A Pi reached only over SSH** has no desktop to show them on, so they're skipped.

A notification only fires when things get worse (Alert to Getting tired, Getting tired to Drowsy,
or straight to Drowsy). The same "Getting tired" won't repeat within `notifications.cooldown`
seconds (default 60); "Drowsy" always notifies. The **Pop-ups** box in the window turns them off
for the session; `notifications.enabled: false` or `--no-notify` turns them off entirely.

## Configuration

Every setting lives in `config.yaml`: thresholds, camera size, speech messages, serial timing,
notifications, teleop speeds and logging. Delete a key to fall back to its built-in default. A misspelt or
mistyped key stops the program with an error naming it, so a typo can't be silently ignored.
Command-line flags (`--width`, `--port`, `--no-serial`, `--log`, ...) override the file.

If the pitch in **Technical details** goes negative when you look down, set `detector.pitch_sign: -1.0`.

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
python -m unittest discover -s tests -v
```

The window tests in `tests/test_ui.py` run off-screen and are skipped if PySide6 isn't installed.
