"""Custom Canvas telemetry widgets for WAVE SENSE."""

from __future__ import annotations

import tkinter as tk
from collections import deque
from dataclasses import dataclass
from typing import Iterable

from ui import styles


@dataclass
class GraphPoint:
    timestamp: float
    raw_rssi: float | None
    ema_rssi: float | None
    state: str
    event_severity: str | None = None


class StatePill(tk.Frame):
    """High-contrast semantic status pill with live indicator dot."""

    def __init__(self, master: tk.Misc, **kwargs: object) -> None:
        super().__init__(
            master,
            bg=styles.SLATE_TINT,
            highlightthickness=1,
            highlightbackground=styles.BORDER_STRONG,
            padx=12,
            pady=5,
            **kwargs,  # type: ignore[arg-type]
        )
        self._dot = tk.Canvas(
            self, width=10, height=10, bg=styles.SLATE_TINT, highlightthickness=0
        )
        self._dot.pack(side=tk.LEFT, padx=(0, 8))
        self._oval = self._dot.create_oval(1, 1, 9, 9, fill=styles.SLATE_OFF, outline="")

        self._label = tk.Label(
            self,
            text="IDLE",
            bg=styles.SLATE_TINT,
            fg=styles.SLATE_OFF,
            font=(styles.FONT_UI, 9, "bold"),
        )
        self._label.pack(side=tk.LEFT)

    def set_state(self, state_key: str) -> None:
        text, fg, bg = styles.STATE_STYLE.get(
            state_key, (state_key, styles.SLATE_OFF, styles.SLATE_TINT)
        )
        self.configure(bg=bg, highlightbackground=fg)
        self._dot.configure(bg=bg)
        self._dot.itemconfigure(self._oval, fill=fg)
        self._label.configure(text=text, bg=bg, fg=fg)


class MetricCard(tk.Frame):
    """Crisp tabular KPI tile with accent top line."""

    def __init__(
        self,
        master: tk.Misc,
        title: str,
        initial_value: str = "--",
        subtext: str = "",
        accent: str = styles.BLUE_SIGNAL,
    ) -> None:
        super().__init__(
            master,
            bg=styles.BG_PANEL,
            highlightthickness=1,
            highlightbackground=styles.BORDER_SUBTLE,
        )
        self._accent_bar = tk.Frame(self, bg=accent, height=2)
        self._accent_bar.pack(fill=tk.X)

        body = tk.Frame(self, bg=styles.BG_PANEL, padx=12, pady=8)
        body.pack(fill=tk.BOTH, expand=True)

        self._title = tk.Label(
            body,
            text=title.upper(),
            bg=styles.BG_PANEL,
            fg=styles.TEXT_MUTED,
            font=(styles.FONT_UI, 7, "bold"),
            anchor="w",
        )
        self._title.pack(fill=tk.X)

        self._value = tk.Label(
            body,
            text=initial_value,
            bg=styles.BG_PANEL,
            fg=styles.TEXT_PRIMARY,
            font=(styles.FONT_MONO, 15, "bold"),
            anchor="w",
        )
        self._value.pack(fill=tk.X, pady=(3, 1))

        self._sub = tk.Label(
            body,
            text=subtext,
            bg=styles.BG_PANEL,
            fg=styles.TEXT_SECONDARY,
            font=(styles.FONT_UI, 8),
            anchor="w",
        )
        self._sub.pack(fill=tk.X)

    def update_metric(
        self, value: str, subtext: str = "", value_color: str | None = None
    ) -> None:
        self._value.configure(text=value)
        if value_color is not None:
            self._value.configure(fg=value_color)
        self._sub.configure(text=subtext)

    def set_accent(self, color: str) -> None:
        self._accent_bar.configure(bg=color)


class ConfidenceGauge(tk.Canvas):
    """Horizontal segmented experimental signal-score bar."""

    def __init__(self, master: tk.Misc, height: int = 18) -> None:
        super().__init__(
            master,
            height=height,
            bg=styles.BG_INPUT,
            highlightthickness=1,
            highlightbackground=styles.BORDER_SUBTLE,
        )
        self._score = 0.0
        self._possible_thresh = 0.42
        self._confirm_thresh = 0.68
        self.bind("<Configure>", lambda _e: self._draw())

    def set_value(
        self, score: float, possible_thresh: float = 0.42, confirm_thresh: float = 0.68
    ) -> None:
        self._score = max(0.0, min(1.0, score))
        self._possible_thresh = max(0.0, min(1.0, possible_thresh))
        self._confirm_thresh = max(0.0, min(1.0, confirm_thresh))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())

        if self._score >= self._confirm_thresh:
            color = styles.RED_ALERT
        elif self._score >= self._possible_thresh:
            color = styles.ORANGE_WARN
        else:
            color = styles.GREEN_OK

        fill_w = int((w - 2) * self._score)
        if fill_w > 0:
            self.create_rectangle(1, 1, 1 + fill_w, h - 1, fill=color, outline="")

        # Threshold ticks
        px = int(1 + (w - 2) * self._possible_thresh)
        cx = int(1 + (w - 2) * self._confirm_thresh)
        self.create_line(px, 0, px, h, fill=styles.ORANGE_WARN, width=1, dash=(2, 2))
        self.create_line(cx, 0, cx, h, fill=styles.RED_ALERT, width=1, dash=(2, 2))


class LiveRssiGraph(tk.Canvas):
    """High-contrast real-time RSSI oscilloscope chart rendered on Tkinter Canvas."""

    def __init__(self, master: tk.Misc, max_points: int = 180) -> None:
        super().__init__(
            master,
            bg=styles.BG_INPUT,
            highlightthickness=1,
            highlightbackground=styles.BORDER_SUBTLE,
        )
        self._points: deque[GraphPoint] = deque(maxlen=max_points)
        self._baseline_mean: float | None = None
        self._baseline_sigma: float = 1.0
        self._possible_dev: float = 2.5
        self._confirm_dev: float = 4.0
        self.bind("<Configure>", lambda _e: self.redraw())

    def set_baseline(
        self,
        mean_dbm: float | None,
        sigma_dbm: float = 1.0,
        possible_dev: float = 2.5,
        confirm_dev: float = 4.0,
    ) -> None:
        self._baseline_mean = mean_dbm
        self._baseline_sigma = max(0.5, sigma_dbm)
        self._possible_dev = possible_dev
        self._confirm_dev = confirm_dev

    def push_point(self, point: GraphPoint) -> None:
        self._points.append(point)
        self.redraw()

    def set_points(self, points: Iterable[GraphPoint]) -> None:
        self._points.clear()
        for pt in points:
            self._points.append(pt)
        self.redraw()

    def clear(self) -> None:
        self._points.clear()
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 120 or h < 90:
            return

        pad_l, pad_r, pad_t, pad_b = 54, 62, 20, 26
        pw = w - pad_l - pad_r
        ph = h - pad_t - pad_b

        # Collect numeric bounds
        vals: list[float] = []
        for p in self._points:
            if p.raw_rssi is not None:
                vals.append(p.raw_rssi)
            if p.ema_rssi is not None:
                vals.append(p.ema_rssi)
        if self._baseline_mean is not None:
            vals.extend(
                [
                    self._baseline_mean - max(self._confirm_dev + 2.0, 4.0),
                    self._baseline_mean + max(self._confirm_dev + 2.0, 4.0),
                ]
            )

        if not vals:
            y_min, y_max = -85.0, -55.0
        else:
            lo = min(vals) - 2.0
            hi = max(vals) + 2.0
            if (hi - lo) < 14.0:
                mid = (hi + lo) / 2.0
                lo, hi = mid - 7.0, mid + 7.0
            y_min, y_max = max(-110.0, lo), min(-10.0, hi)

        def to_y(val: float) -> float:
            ratio = (val - y_min) / max(1e-6, y_max - y_min)
            return pad_t + ph - ratio * ph

        # Horizontal grid lines
        step = 2.0 if (y_max - y_min) <= 18 else 5.0
        tick = float(int(y_min // step) * step)
        while tick <= y_max + 0.01:
            if y_min <= tick <= y_max:
                y = to_y(tick)
                self.create_line(
                    pad_l, y, pad_l + pw, y, fill="#121C2B", width=1
                )
                self.create_text(
                    pad_l - 8,
                    y,
                    text=f"{tick:.0f}",
                    fill=styles.TEXT_MUTED,
                    font=(styles.FONT_MONO, 8),
                    anchor="e",
                )
            tick += step

        # Vertical grid lines
        for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
            x = pad_l + pw * frac
            self.create_line(x, pad_t, x, pad_t + ph, fill="#101927", width=1)

        # Y-axis label
        self.create_text(
            pad_l - 8,
            pad_t - 10,
            text="dBm",
            fill=styles.TEXT_MUTED,
            font=(styles.FONT_UI, 7, "bold"),
            anchor="e",
        )

        # Plot frame border
        self.create_rectangle(
            pad_l, pad_t, pad_l + pw, pad_t + ph, outline=styles.BORDER_SUBTLE, width=1
        )

        # Baseline ±1σ band and threshold rails
        if self._baseline_mean is not None:
            b_hi = min(y_max, self._baseline_mean + self._baseline_sigma)
            b_lo = max(y_min, self._baseline_mean - self._baseline_sigma)
            self.create_rectangle(
                pad_l + 1,
                to_y(b_hi),
                pad_l + pw - 1,
                to_y(b_lo),
                fill="#0C2136",
                outline="",
            )
            by = to_y(self._baseline_mean)
            self.create_line(
                pad_l, by, pad_l + pw, by, fill=styles.BLUE_DEEP, width=1, dash=(5, 4)
            )
            self.create_text(
                pad_l + pw + 6,
                by,
                text=f"BL {self._baseline_mean:.1f}",
                fill=styles.BLUE_SIGNAL,
                font=(styles.FONT_MONO, 7),
                anchor="w",
            )

            # Confirm deviation rails (subtle red dash)
            for sign in (-1, 1):
                c_val = self._baseline_mean + sign * self._confirm_dev
                if y_min <= c_val <= y_max:
                    cy = to_y(c_val)
                    self.create_line(
                        pad_l, cy, pad_l + pw, cy, fill="#4E1D23", width=1, dash=(3, 5)
                    )

        if len(self._points) == 0:
            self.create_text(
                pad_l + pw / 2,
                pad_t + ph / 2,
                text="Waiting for genuine Wi-Fi RSSI telemetry...",
                fill=styles.TEXT_MUTED,
                font=(styles.FONT_UI, 10),
            )
            return

        # Compute X positions
        n = len(self._points)
        denom = max(1, (self._points.maxlen or 180) - 1)
        start_offset = max(0, denom - (n - 1))

        def to_x(idx: int) -> float:
            return pad_l + ((start_offset + idx) / denom) * pw

        # Draw raw RSSI line (muted thin) and smoothed EMA trace (crisp signal blue)
        ema_coords: list[float] = []
        raw_segments: list[list[float]] = []
        current_seg: list[float] = []

        for idx, pt in enumerate(self._points):
            x = to_x(idx)
            if pt.raw_rssi is not None:
                y = to_y(pt.raw_rssi)
                current_seg.extend([x, y])
                # Small dot for discrete integer dBm samples
                dot_color = (
                    styles.RED_ALERT
                    if pt.state == "DETECTION_CONFIRMED"
                    else styles.ORANGE_WARN
                    if pt.state == "POSSIBLE_ACTIVITY"
                    else "#1F4B73"
                )
                self.create_oval(x - 1.5, y - 1.5, x + 1.5, y + 1.5, fill=dot_color, outline="")
            else:
                if len(current_seg) >= 4:
                    raw_segments.append(current_seg)
                current_seg = []

            if pt.ema_rssi is not None:
                ema_coords.extend([x, to_y(pt.ema_rssi)])

        if len(current_seg) >= 4:
            raw_segments.append(current_seg)

        for seg in raw_segments:
            self.create_line(*seg, fill="#28507A", width=1)

        if len(ema_coords) >= 4:
            # Subtle translucent-style polygon fill under trace
            fill_poly = [ema_coords[0], pad_t + ph - 1] + ema_coords + [ema_coords[-2], pad_t + ph - 1]
            self.create_polygon(*fill_poly, fill="#0A1D31", outline="")
            self.create_line(*ema_coords, fill=styles.BLUE_SIGNAL, width=2, smooth=False)

        # Event vertical markers
        for idx, pt in enumerate(self._points):
            if pt.event_severity in ("possible", "confirmed"):
                x = to_x(idx)
                mcol = styles.RED_ALERT if pt.event_severity == "confirmed" else styles.ORANGE_WARN
                self.create_line(x, pad_t, x, pad_t + ph, fill=mcol, width=1, dash=(2, 3))
                self.create_oval(x - 4, pad_t + 4, x + 4, pad_t + 12, fill=mcol, outline=styles.BG_INPUT)

        # Live end-point tag
        last = self._points[-1]
        if last.ema_rssi is not None:
            ly = to_y(last.ema_rssi)
            lx = to_x(n - 1)
            end_col = (
                styles.RED_ALERT
                if last.state == "DETECTION_CONFIRMED"
                else styles.ORANGE_WARN
                if last.state == "POSSIBLE_ACTIVITY"
                else styles.BLUE_SIGNAL
            )
            self.create_oval(lx - 4, ly - 4, lx + 4, ly + 4, fill=end_col, outline=styles.BG_INPUT, width=1)
            self.create_rectangle(
                pad_l + pw + 4,
                ly - 9,
                pad_l + pw + 58,
                ly + 9,
                fill=end_col,
                outline="",
            )
            self.create_text(
                pad_l + pw + 31,
                ly,
                text=f"{last.ema_rssi:.1f}",
                fill=styles.BG_CANVAS,
                font=(styles.FONT_MONO, 8, "bold"),
            )

        # Footer time window info
        if n >= 2:
            span = max(0.0, self._points[-1].timestamp - self._points[0].timestamp)
            self.create_text(
                pad_l,
                h - 10,
                text=f"Window: {span:.0f}s  ·  {n} real samples  ·  Raw dBm (dots) / Fast EMA (blue line)",
                fill=styles.TEXT_MUTED,
                font=(styles.FONT_UI, 8),
                anchor="w",
            )
        self.create_text(
            pad_l + pw,
            h - 10,
            text="Orange: possible  ·  Red: confirmed",
            fill=styles.TEXT_MUTED,
            font=(styles.FONT_UI, 8),
            anchor="e",
        )


def make_button(
    master: tk.Misc,
    text: str,
    command: object,
    bg: str = styles.BG_CONTROL,
    fg: str = styles.TEXT_PRIMARY,
    active_bg: str = "#1E304A",
    border: str = styles.BORDER_STRONG,
    padx: int = 12,
    pady: int = 5,
    bold: bool = True,
) -> tk.Button:
    """Create a crisp flat desktop button with no legacy 3D chrome."""
    return tk.Button(
        master,
        text=text,
        command=command,  # type: ignore[arg-type]
        bg=bg,
        fg=fg,
        activebackground=active_bg,
        activeforeground=styles.TEXT_PRIMARY,
        disabledforeground=styles.TEXT_MUTED,
        relief=tk.FLAT,
        bd=0,
        highlightthickness=1,
        highlightbackground=border,
        highlightcolor=border,
        cursor="hand2",
        padx=padx,
        pady=pady,
        font=(styles.FONT_UI, 8, "bold" if bold else "normal"),
    )
