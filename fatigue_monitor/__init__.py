"""Driver fatigue monitor: camera -> MediaPipe face landmarks -> fatigue decision -> alerts.

    core/       the one-way pipeline (capture, landmarks, features, decision, logger)
    alerts/     what happens with each result (Arduino status, speech, system notifications)
    hardware/   Arduino serial link and keyboard driving
    ui/         the PySide6 desktop app
"""
