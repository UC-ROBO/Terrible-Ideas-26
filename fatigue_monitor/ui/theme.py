"""Catppuccin Mocha theme (same palette as the TensorFlow face-classifier app)."""

from fatigue_monitor.plain_language import BAD, GOOD, NEUTRAL, WARN

MOCHA = {
    "base":     "#1e1e2e",
    "mantle":   "#181825",
    "crust":    "#11111b",
    "text":     "#cdd6f4",
    "subtext1": "#bac2de",
    "subtext0": "#a6adc8",
    "surface0": "#313244",
    "surface1": "#45475a",
    "surface2": "#585b70",
    "overlay0": "#6c7086",
    "overlay1": "#7f849c",
    "blue":     "#89b4fa",
    "lavender": "#b4befe",
    "sapphire": "#74c7ec",
    "teal":     "#94e2d5",
    "green":    "#a6e3a1",
    "yellow":   "#f9e2af",
    "peach":    "#fab387",
    "red":      "#f38ba8",
    "mauve":    "#cba6f7",
}

LEVEL_COLOUR = {
    GOOD: MOCHA["green"],
    WARN: MOCHA["peach"],
    BAD: MOCHA["red"],
    NEUTRAL: MOCHA["blue"],
}

FONT_FAMILIES = ["Inter", "Noto Sans", "Cantarell", "Segoe UI", "Helvetica Neue", "sans-serif"]

M = MOCHA
STYLESHEET = f"""
QMainWindow, QWidget {{
    background-color: {M["base"]};
    color: {M["text"]};
    font-size: 14px;
}}
QToolTip {{
    background-color: {M["surface0"]};
    color: {M["text"]};
    border: 1px solid {M["surface2"]};
    padding: 6px;
}}

/* ---- header */
QWidget#header {{ background-color: {M["mantle"]}; border-bottom: 1px solid {M["surface0"]}; }}
QWidget#header QLabel {{ background: transparent; }}
QLabel#appTitle {{ font-size: 22px; font-weight: 700; color: {M["text"]}; }}
QLabel#appSubtitle {{ font-size: 13px; color: {M["subtext0"]}; }}
QLabel#sessionClock {{ font-size: 13px; color: {M["subtext1"]}; }}
QWidget#header QLabel#chip {{
    background-color: {M["surface0"]};
    color: {M["subtext1"]};
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 12px;
}}

/* ---- cards */
QFrame#card {{
    background-color: {M["mantle"]};
    border: 1px solid {M["surface0"]};
    border-radius: 14px;
}}
QFrame#card QLabel, QFrame#statusCard QLabel {{ background: transparent; }}
QLabel#cardTitle {{ font-size: 13px; color: {M["subtext0"]}; font-weight: 600; }}
QLabel#metricValue {{ font-size: 32px; font-weight: 700; }}
QLabel#metricUnit {{ font-size: 15px; color: {M["subtext0"]}; }}
QLabel#metricHint {{ font-size: 12px; color: {M["overlay1"]}; }}
QLabel#sectionTitle {{ font-size: 15px; font-weight: 700; color: {M["subtext1"]}; }}

QFrame#statusCard {{ border-radius: 18px; border: 2px solid {M["surface1"]};
                     background-color: {M["mantle"]}; }}
QLabel#statusCaption {{ font-size: 13px; font-weight: 600; letter-spacing: 1px; }}
QLabel#statusTitle {{ font-size: 40px; font-weight: 800; }}
QLabel#statusDetail {{ font-size: 16px; color: {M["text"]}; }}

QProgressBar {{
    background-color: {M["surface0"]};
    border: none;
    border-radius: 4px;
    max-height: 8px;
    min-height: 8px;
}}
QProgressBar::chunk {{ border-radius: 4px; background-color: {M["blue"]}; }}

/* ---- controls */
QPushButton {{
    background-color: {M["surface0"]};
    color: {M["text"]};
    border: 1px solid {M["surface1"]};
    border-radius: 10px;
    padding: 10px 16px;
    font-size: 14px;
    font-weight: 600;
}}
QPushButton:hover {{ background-color: {M["surface1"]}; }}
QPushButton:pressed {{ background-color: {M["surface2"]}; }}
QPushButton:checked {{ background-color: {M["surface1"]}; border-color: {M["lavender"]};
                       color: {M["lavender"]}; }}
QPushButton:disabled {{ color: {M["overlay0"]}; }}
QPushButton#primary {{ background-color: {M["blue"]}; color: {M["crust"]}; border: none; }}
QPushButton#primary:hover {{ background-color: {M["lavender"]}; }}
QPushButton#primary[running="true"] {{ background-color: {M["surface1"]}; color: {M["text"]}; }}

QComboBox {{
    background-color: {M["surface0"]};
    color: {M["text"]};
    border: 1px solid {M["surface1"]};
    border-radius: 10px;
    padding: 8px 12px;
    font-size: 14px;
}}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background-color: {M["surface0"]};
    color: {M["text"]};
    selection-background-color: {M["surface2"]};
    selection-color: {M["lavender"]};
    border: 1px solid {M["surface1"]};
}}
QCheckBox {{ spacing: 10px; font-size: 14px; background: transparent; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px;
                        border: 1px solid {M["surface2"]}; background: {M["surface0"]}; }}
QCheckBox::indicator:checked {{ background: {M["blue"]}; border-color: {M["blue"]}; }}

QListWidget {{
    background: transparent;
    border: none;
    font-size: 13px;
}}
QListWidget::item {{ padding: 6px 2px; border-bottom: 1px solid {M["surface0"]}; }}

QTextBrowser {{
    background-color: {M["mantle"]};
    border: none;
    font-size: 15px;
    padding: 8px;
}}

QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {M["surface1"]}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QSplitter::handle {{ background: transparent; }}
"""
