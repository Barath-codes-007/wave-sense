"""WAVE SENSE — Laptop-Based Wi-Fi Movement Sensing & Audio Alert System."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from pathlib import Path

# Ensure workspace root is on sys.path regardless of cwd
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import AppConfig
from ui.dashboard import WaveSenseApp


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> int:
    _enable_dpi_awareness()
    cfg = AppConfig.load()
    root = tk.Tk()
    WaveSenseApp(root, config=cfg)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
