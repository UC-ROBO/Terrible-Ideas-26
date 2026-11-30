"""
Driver Fatigue Monitor.

    python app.py                         # window, first camera, auto-detect the Arduino
    python app.py --source drive.mp4      # replay a recording at its real speed
    python app.py --fullscreen            # e.g. on the Pi's touchscreen (F11 toggles)
    python app.py --no-serial --no-tts    # laptop demo: no Arduino, no speech
    python app.py --headless              # no window: terminal only (Pi over SSH)
    python app.py --log run.csv           # also log every frame (.csv or .csv.gz)
    python app.py --drive                 # also drive the robot (w/a/s/d or arrows, x = stop)
    python app.py --no-notify             # no system notifications

All settings are in config.yaml. Window keys: Space start/stop, C recalibrate,
I how it works, D technical details, F11 fullscreen, Ctrl+Q quit.
"""

import os
import sys

from fatigue_monitor.config import ConfigError
from fatigue_monitor.runtime import build_config, build_logger, build_outputs, parse_args


def run_headless(args):
    from fatigue_monitor import headless

    try:
        cfg = build_config(args)
        alerts = build_outputs(cfg, args)
    except ConfigError as e:
        raise SystemExit(f"Config error: {e}")
    logger = build_logger(cfg, args)
    try:
        headless.run(cfg, args, alerts, logger)
    finally:
        alerts.close()
        if logger:
            logger.close()
    return 0


def run_window(args):
    # The pip OpenCV wheel points Qt at its own plugins when cv2 is imported, which can
    # break PySide6's window. Import cv2 first and drop that override.
    import cv2  # noqa: F401

    for var in ("QT_QPA_PLATFORM_PLUGIN_PATH", "QT_QPA_FONTDIR"):
        if "cv2" in os.environ.get(var, ""):
            del os.environ[var]

    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QMessageBox

    from fatigue_monitor.ui.main_window import MainWindow
    from fatigue_monitor.ui.theme import FONT_FAMILIES, STYLESHEET
    from fatigue_monitor.ui.tray import TrayNotifier, app_icon

    app = QApplication(sys.argv)
    app.setApplicationName("Driver Fatigue Monitor")
    app.setDesktopFileName("driver-fatigue-monitor")
    icon = app_icon()
    app.setWindowIcon(icon)
    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPointSize(11)
    app.setFont(font)
    app.setStyleSheet(STYLESHEET)

    try:
        cfg = build_config(args)
        tray = (TrayNotifier(icon, cfg.notifications.timeout)
                if TrayNotifier.supported() else None)
        alerts = build_outputs(cfg, args, notify_fallback=tray)
    except ConfigError as e:
        QMessageBox.critical(None, "Settings problem", f"There's a problem with the settings:\n\n{e}")
        return 1
    logger = build_logger(cfg, args)

    window = MainWindow(cfg, args.source, alerts, logger, alerts.teleop,
                        autostart=not args.no_autostart)
    window.showFullScreen() if args.fullscreen else window.show()
    try:
        return app.exec()
    finally:
        del window          # delete the window before the QApplication, in that order
        alerts.close()      # stops the motors and closes the serial port
        if logger:
            logger.close()


def main():
    args = parse_args()
    return run_headless(args) if args.headless else run_window(args)


if __name__ == "__main__":
    sys.exit(main())
