"""
Setup shared by the desktop app and headless mode: command-line options, the config with
those options applied, and the outputs (Arduino, speech, notifications, logger).
"""

import argparse

from fatigue_monitor.alerts.notify import Notifier
from fatigue_monitor.alerts.outputs import AlertOutputs
from fatigue_monitor.alerts.speech import Speaker
from fatigue_monitor.config import ConfigError, load_config, resolve_path
from fatigue_monitor.core.frame_logger import FrameLogger
from fatigue_monitor.hardware.arduino_link import ArduinoLink
from fatigue_monitor.hardware.teleop import KeyboardTeleop


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Driver Fatigue Monitor")
    ap.add_argument("--config", help="settings file (default: config.yaml in the project folder)")
    ap.add_argument("--source", default="0",
                    help="camera number (0, 1, ...), /dev/videoN, or a video file (default 0)")
    ap.add_argument("--headless", action="store_true",
                    help="no window: run in the terminal (e.g. a Pi without a screen, over SSH)")
    ap.add_argument("--width", type=int, help="capture width (default: from config)")
    ap.add_argument("--height", type=int, help="capture height (default: from config)")
    ap.add_argument("--log", help="per-frame CSV log (.csv or .csv.gz); overrides the config")
    ap.add_argument("--port", help="Arduino serial port (default: from config, else auto-detect)")
    ap.add_argument("--no-serial", action="store_true", help="don't talk to an Arduino")
    ap.add_argument("--no-tts", action="store_true", help="don't speak messages")
    ap.add_argument("--no-notify", action="store_true", help="no system notifications")
    ap.add_argument("--fullscreen", action="store_true", help="window: start full screen")
    ap.add_argument("--no-autostart", action="store_true",
                    help="window: wait for Start instead of opening the camera straight away")
    ap.add_argument("--drive", action="store_true", help="also drive the robot with the keyboard")
    ap.add_argument("--hold", action="store_true", help="with --drive: only move while a key is held")
    ap.add_argument("--speed", type=int, help="with --drive: starting speed 0..255")
    return ap.parse_args(argv)


def build_config(args):
    """The config file with command-line flags applied on top. Raises ConfigError."""
    cfg = load_config(args.config)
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
    if args.no_notify:
        cfg.notifications.enabled = False
    if args.drive and not cfg.serial.enabled:
        raise ConfigError("--drive needs the Arduino, so it can't be used with --no-serial.")
    return cfg


def build_outputs(cfg, args, notify_fallback=None):
    """AlertOutputs with whichever of Arduino / teleop / speech / notifications are on.

    notify_fallback: callable(title, body, urgent) used when the OS has no notification
    command (the desktop app passes its tray icon).
    """
    try:
        notifier = (Notifier(cfg.notifications, cfg.detector, notify_fallback)
                    if cfg.notifications.enabled else None)
    except ValueError as e:
        raise ConfigError(str(e)) from None
    arduino = ArduinoLink(cfg.serial.port, cfg.serial) if cfg.serial.enabled else None
    teleop = KeyboardTeleop(args.speed, args.hold, cfg.teleop) if args.drive else None
    speaker = Speaker(cfg.speech) if cfg.speech.enabled else None
    return AlertOutputs(arduino, speaker, teleop, notifier)


def build_logger(cfg, args):
    path = args.log or (str(resolve_path(cfg.logging.path)) if cfg.logging.path else None)
    if not path:
        return None
    print(f"Logging every frame to {path}")
    return FrameLogger(path, cfg.logging.flush_every, cfg.logging.blendshapes)
