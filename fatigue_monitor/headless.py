"""
Headless mode (`python app.py --headless`): the full pipeline and alerts with no window,
for a Raspberry Pi without a screen or reached over SSH. Status changes print to the
terminal; Ctrl+C stops. Needs no Qt / PySide6.
"""

import time

from fatigue_monitor.core.capture import open_source
from fatigue_monitor.core.fatigue import FatigueDetector
from fatigue_monitor.core.landmarks import FaceTracker
from fatigue_monitor.core.pipeline import Pipeline


def run(cfg, args, alerts, logger=None):
    if alerts.teleop:
        if not alerts.teleop.start():   # keys are read from the terminal
            raise SystemExit("--headless --drive needs an interactive terminal for the keys.")
        print("Driving: w/a/s/d or arrows, x/space = stop, +/- = speed")

    source = open_source(args.source, cfg.camera)
    detector = FatigueDetector(cfg.detector)
    print(f"Watching {source.description}. For the first {cfg.detector.calibration_seconds:g} s, "
          "look at the camera with your eyes open and mouth closed. Ctrl+C to stop.")
    try:
        with FaceTracker(cfg.model) as tracker:
            pipeline = Pipeline(source, tracker, detector)
            while True:
                record = pipeline.step()                      # stages 1-4
                if record is None:
                    break
                t = time.perf_counter()                       # stage 5
                alerts.update(record.result)
                if logger:
                    logger.write(record, {"output": (time.perf_counter() - t) * 1000})
    except KeyboardInterrupt:
        pass
    finally:
        source.release()
