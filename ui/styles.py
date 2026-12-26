"""Design tokens and ttk styling for WAVE SENSE (Precision RF Console)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# Palette — Obsidian Navy RF Telemetry Console
BG_CANVAS = "#070B12"
BG_PANEL = "#0D1420"
BG_PANEL_ALT = "#111A29"
BG_CONTROL = "#152033"
BG_INPUT = "#0A101B"
BORDER_SUBTLE = "#1D2C42"
BORDER_STRONG = "#29405E"

TEXT_PRIMARY = "#E8EEF7"
TEXT_SECONDARY = "#9BB0C9"
TEXT_MUTED = "#657B96"

# Signal & Semantic Colors
BLUE_SIGNAL = "#38BDF8"
BLUE_DEEP = "#0284C7"
BLUE_FILL = "#0C2942"
BLUE_TINT = "#0B1F33"

CYAN_CALIB = "#06B6D4"
CYAN_TINT = "#07252E"

GREEN_OK = "#22C55E"
GREEN_TINT = "#0B261B"

ORANGE_WARN = "#F59E0B"
ORANGE_TINT = "#2A1D06"

RED_ALERT = "#EF4444"
RED_TINT = "#2E0F14"

SLATE_OFF = "#94A3B8"
SLATE_TINT = "#182230"

# Typography
FONT_UI = "Segoe UI"
FONT_MONO = "Consolas"

STATE_STYLE = {
    "IDLE": ("IDLE", SLATE_OFF, SLATE_TINT),
    "CALIBRATING": ("CALIBRATING", CYAN_CALIB, CYAN_TINT),
    "MONITORING": ("MONITORING", GREEN_OK, GREEN_TINT),
    "POSSIBLE_ACTIVITY": ("POSSIBLE ACTIVITY", ORANGE_WARN, ORANGE_TINT),
    "DETECTION_CONFIRMED": ("DETECTION CONFIRMED", RED_ALERT, RED_TINT),
    "SENSOR_UNAVAILABLE": ("SENSOR UNAVAILABLE", SLATE_OFF, SLATE_TINT),
}


def apply_ttk_styles(root: tk.Tk) -> None:
    """Configure ttk theme widgets to match the dark navy telemetry console."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    root.configure(bg=BG_CANVAS)

    style.configure(
        "TNotebook",
        background=BG_PANEL,
        borderwidth=0,
        tabmargins=[0, 0, 0, 0],
    )
    style.configure(
        "TNotebook.Tab",
        background=BG_CONTROL,
        foreground=TEXT_SECONDARY,
        padding=[14, 7],
        borderwidth=0,
        font=(FONT_UI, 9, "bold"),
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", BG_PANEL_ALT), ("active", "#1A2940")],
        foreground=[("selected", BLUE_SIGNAL), ("active", TEXT_PRIMARY)],
    )

    style.configure(
        "Wave.Treeview",
        background=BG_INPUT,
        fieldbackground=BG_INPUT,
        foreground=TEXT_PRIMARY,
        rowheight=24,
        borderwidth=0,
        font=(FONT_MONO, 9),
    )
    style.configure(
        "Wave.Treeview.Heading",
        background=BG_CONTROL,
        foreground=TEXT_SECONDARY,
        relief="flat",
        borderwidth=0,
        padding=[6, 5],
        font=(FONT_UI, 8, "bold"),
    )
    style.map(
        "Wave.Treeview",
        background=[("selected", BLUE_FILL)],
        foreground=[("selected", TEXT_PRIMARY)],
    )

    style.configure(
        "Wave.Horizontal.TProgressbar",
        troughcolor=BG_INPUT,
        background=CYAN_CALIB,
        bordercolor=BORDER_SUBTLE,
        lightcolor=CYAN_CALIB,
        darkcolor=CYAN_CALIB,
        thickness=10,
    )
    style.configure(
        "Wave.Vertical.TScrollbar",
        background=BG_CONTROL,
        troughcolor=BG_INPUT,
        bordercolor=BG_INPUT,
        arrowcolor=TEXT_MUTED,
        width=10,
    )
