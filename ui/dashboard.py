"""Main WAVE SENSE desktop monitoring dashboard (Tkinter)."""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from datetime import datetime
from tkinter import messagebox, ttk

from config import AppConfig, EXPERIMENTS_DIR
from core.calibration import CalibrationManager
from core.experiment_manager import ExperimentManager, GROUND_TRUTH_LABELS
from core.hardware_probe import probe_hardware
from core.models import (
    BaselineProfile,
    ConnectionState,
    DetectionResult,
    DetectionState,
    HardwareReport,
    SignalMetrics,
    WifiSample,
)
from core.movement_detector import MovementDetector
from core.signal_processor import SignalProcessor
from core.wifi_collector import WifiCollector
from services.alarm import AlarmEvent, AlarmService
from services.database import DatabaseService
from services.export_service import export_all_to_csv, export_experiment_bundle
from ui import styles
from ui.components import ConfidenceGauge, GraphPoint, LiveRssiGraph, MetricCard, StatePill, make_button


@dataclass
class EngineSnapshot:
    sample: WifiSample
    metrics: SignalMetrics
    result: DetectionResult
    calibration_active: bool
    calibration_progress: float
    calibration_remaining: float
    calibration_message: str | None
    baseline: BaselineProfile | None
    experiment_active: bool
    experiment_count: int


class WaveSenseApp:
    """Complete interactive desktop dashboard with non-blocking telemetry engine."""

    def __init__(self, root: tk.Tk, config: AppConfig | None = None) -> None:
        self.root = root
        self.cfg = config or AppConfig.load()
        self.cfg.ensure_dirs()

        self.root.title("WAVE SENSE — Wi-Fi Movement Sensing & Audio Alert System")
        self.root.geometry("1340x820")
        self.root.minsize(1120, 700)
        styles.apply_ttk_styles(self.root)

        # Core services
        self.db = DatabaseService(
            retention_days=self.cfg.storage.retention_days,
            max_telemetry_rows=self.cfg.storage.max_telemetry_rows,
        )
        self.collector = WifiCollector(
            preferred_interface=self.cfg.collector.preferred_interface,
            bss_refresh_every_n=self.cfg.collector.bss_refresh_every_n,
            use_netsh_fallback=self.cfg.collector.use_netsh_fallback,
        )
        self.processor = SignalProcessor(self.cfg.signal, self.cfg.detection)
        self.detector = MovementDetector(self.cfg.detection)
        self.calibrator = CalibrationManager(self.cfg.calibration)
        self.experiments = ExperimentManager()
        self.alarm_queue: queue.Queue[AlarmEvent] = queue.Queue(maxsize=64)
        self.alarm = AlarmService(self.cfg.alarm, on_alarm=self._on_alarm_callback)

        if self.calibrator.current_baseline is not None:
            self.processor.set_baseline(self.calibrator.current_baseline)
            self.detector.set_baseline_ready(True)

        # Probe real hardware honestly
        self.hw_report: HardwareReport = probe_hardware()

        # Worker threading state
        self._ui_queue: queue.Queue[EngineSnapshot] = queue.Queue(maxsize=64)
        self._stop_event = threading.Event()
        self._cmd_lock = threading.Lock()
        self._monitoring_enabled = True
        self._pending_start_cal = False
        self._pending_reset_bl = False
        self._last_cal_msg: str | None = None
        self._last_event_time: str = "None yet"

        self._build_ui()
        self._load_initial_history()
        self._populate_hardware_tab()

        # Start collector thread
        self.detector.set_monitoring(True)
        if self.cfg.calibration.auto_calibrate_on_start and self.calibrator.current_baseline is None:
            self._queue_calibration_start()

        self._worker = threading.Thread(
            target=self._collector_loop, name="WaveSenseCollector", daemon=True
        )
        self._worker.start()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._ui_poll()

    # ------------------------------------------------------------------ UI Build
    def _build_ui(self) -> None:
        # 1) Top Header & Control Bar
        header = tk.Frame(
            self.root,
            bg=styles.BG_PANEL,
            highlightthickness=1,
            highlightbackground=styles.BORDER_SUBTLE,
            padx=16,
            pady=10,
        )
        header.pack(fill=tk.X)

        left_hdr = tk.Frame(header, bg=styles.BG_PANEL)
        left_hdr.pack(side=tk.LEFT, fill=tk.Y)

        title_row = tk.Frame(left_hdr, bg=styles.BG_PANEL)
        title_row.pack(anchor="w")
        tk.Label(
            title_row,
            text="WAVE SENSE",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_PRIMARY,
            font=(styles.FONT_UI, 15, "bold"),
        ).pack(side=tk.LEFT)
        tk.Label(
            title_row,
            text="  EXPERIMENTAL RSSI-ONLY · NO CSI",
            bg=styles.ORANGE_TINT,
            fg=styles.ORANGE_WARN,
            font=(styles.FONT_UI, 7, "bold"),
            padx=8,
            pady=2,
        ).pack(side=tk.LEFT, padx=(10, 0))

        self._subtitle_lbl = tk.Label(
            left_hdr,
            text="Device-free Wi-Fi signal-change monitor · Uses stock Windows Native Wifi API (zero driver modifications)",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_MUTED,
            font=(styles.FONT_UI, 8),
        )
        self._subtitle_lbl.pack(anchor="w", pady=(2, 0))

        right_hdr = tk.Frame(header, bg=styles.BG_PANEL)
        right_hdr.pack(side=tk.RIGHT)

        self._state_pill = StatePill(right_hdr)
        self._state_pill.pack(side=tk.LEFT, padx=(0, 12))

        self._btn_start = make_button(
            right_hdr, "Start Monitoring", self.start_monitoring,
            bg="#0D3324", fg=styles.GREEN_OK, border=styles.GREEN_OK, active_bg="#144A35"
        )
        self._btn_start.pack(side=tk.LEFT, padx=3)

        self._btn_stop = make_button(
            right_hdr, "Stop", self.stop_monitoring,
            bg="#2A1619", fg="#FCA5A5", border="#7F2932", active_bg="#3D1E22"
        )
        self._btn_stop.pack(side=tk.LEFT, padx=3)

        self._btn_cal = make_button(
            right_hdr, "Calibrate Baseline", self.start_calibration,
            bg=styles.CYAN_TINT, fg=styles.CYAN_CALIB, border=styles.CYAN_CALIB, active_bg="#0D3B47"
        )
        self._btn_cal.pack(side=tk.LEFT, padx=3)

        make_button(right_hdr, "Reset Baseline", self.reset_baseline).pack(side=tk.LEFT, padx=3)
        make_button(right_hdr, "Export CSV", self.export_csv).pack(side=tk.LEFT, padx=(3, 0))

        # 2) KPI Strip
        kpi_frame = tk.Frame(self.root, bg=styles.BG_CANVAS, padx=14, pady=10)
        kpi_frame.pack(fill=tk.X)
        for i in range(6):
            kpi_frame.columnconfigure(i, weight=1, uniform="kpi")

        self._kpi_rssi = MetricCard(kpi_frame, "Current RSSI", "-- dBm", "Waiting...", styles.BLUE_SIGNAL)
        self._kpi_rssi.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        self._kpi_signal = MetricCard(kpi_frame, "Signal Quality", "--%", "Link status", styles.GREEN_OK)
        self._kpi_signal.grid(row=0, column=1, sticky="nsew", padx=6)

        self._kpi_baseline = MetricCard(kpi_frame, "Baseline Ref", "Not set", "Run calibration", styles.CYAN_CALIB)
        self._kpi_baseline.grid(row=0, column=2, sticky="nsew", padx=6)

        self._kpi_dev = MetricCard(kpi_frame, "Deviation / Z", "-- dB", "z = --", styles.BLUE_DEEP)
        self._kpi_dev.grid(row=0, column=3, sticky="nsew", padx=6)

        self._kpi_score = MetricCard(kpi_frame, "Exp. Signal Score", "0%", "Quality: --", styles.ORANGE_WARN)
        self._kpi_score.grid(row=0, column=4, sticky="nsew", padx=6)

        self._kpi_traffic = MetricCard(kpi_frame, "Wi-Fi Traffic", "0 kbps", "Download guard idle", styles.SLATE_OFF)
        self._kpi_traffic.grid(row=0, column=5, sticky="nsew", padx=(6, 0))

        # 3) Main Split Workspace (Graph + Right Controls)
        main_split = tk.Frame(self.root, bg=styles.BG_CANVAS, padx=14)
        main_split.pack(fill=tk.BOTH, expand=True)
        main_split.columnconfigure(0, weight=7)
        main_split.columnconfigure(1, weight=3, minsize=340)
        main_split.rowconfigure(0, weight=1)

        # Left: Live Signal Graph Panel
        graph_panel = tk.Frame(
            main_split,
            bg=styles.BG_PANEL,
            highlightthickness=1,
            highlightbackground=styles.BORDER_SUBTLE,
            padx=12,
            pady=10,
        )
        graph_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        ghdr = tk.Frame(graph_panel, bg=styles.BG_PANEL)
        ghdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            ghdr,
            text="LIVE RSSI SIGNAL MONITOR",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_SECONDARY,
            font=(styles.FONT_UI, 8, "bold"),
        ).pack(side=tk.LEFT)
        self._graph_source_lbl = tk.Label(
            ghdr,
            text="Source: initializing",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_MUTED,
            font=(styles.FONT_MONO, 8),
        )
        self._graph_source_lbl.pack(side=tk.RIGHT)

        self.graph = LiveRssiGraph(graph_panel, max_points=180)
        self.graph.pack(fill=tk.BOTH, expand=True)

        # Calibration bar
        cal_bar_row = tk.Frame(graph_panel, bg=styles.BG_PANEL)
        cal_bar_row.pack(fill=tk.X, pady=(8, 0))
        self._cal_lbl = tk.Label(
            cal_bar_row,
            text="Baseline ready" if self.calibrator.current_baseline else "Baseline not calibrated",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_SECONDARY,
            font=(styles.FONT_UI, 8),
        )
        self._cal_lbl.pack(side=tk.LEFT)
        self._cal_progress = ttk.Progressbar(
            cal_bar_row,
            style="Wave.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            length=220,
        )
        self._cal_progress.pack(side=tk.RIGHT, padx=(10, 0))

        # Right: Movement Status + Audio Alert + System Info
        right_col = tk.Frame(main_split, bg=styles.BG_CANVAS)
        right_col.grid(row=0, column=1, sticky="nsew")

        # Movement Panel
        mv_panel = tk.Frame(
            right_col,
            bg=styles.BG_PANEL,
            highlightthickness=1,
            highlightbackground=styles.BORDER_SUBTLE,
            padx=12,
            pady=10,
        )
        mv_panel.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            mv_panel,
            text="MOVEMENT ANALYSIS",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_MUTED,
            font=(styles.FONT_UI, 7, "bold"),
            anchor="w",
        ).pack(fill=tk.X)
        self._mv_headline = tk.Label(
            mv_panel,
            text="Initializing...",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_PRIMARY,
            font=(styles.FONT_UI, 11, "bold"),
            anchor="w",
        )
        self._mv_headline.pack(fill=tk.X, pady=(3, 2))
        self._mv_detail = tk.Label(
            mv_panel,
            text="Collecting initial Wi-Fi measurements.",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_SECONDARY,
            font=(styles.FONT_UI, 8),
            anchor="w",
            justify=tk.LEFT,
            wraplength=310,
        )
        self._mv_detail.pack(fill=tk.X, pady=(0, 6))
        self._conf_gauge = ConfidenceGauge(mv_panel, height=16)
        self._conf_gauge.pack(fill=tk.X, pady=(0, 5))
        self._last_event_lbl = tk.Label(
            mv_panel,
            text="Last event: None yet",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_MUTED,
            font=(styles.FONT_MONO, 8),
            anchor="w",
        )
        self._last_event_lbl.pack(fill=tk.X)

        # Audio Alert Panel
        audio_panel = tk.Frame(
            right_col,
            bg=styles.BG_PANEL,
            highlightthickness=1,
            highlightbackground=styles.BORDER_SUBTLE,
            padx=12,
            pady=9,
        )
        audio_panel.pack(fill=tk.X, pady=(0, 8))
        ahdr = tk.Frame(audio_panel, bg=styles.BG_PANEL)
        ahdr.pack(fill=tk.X, pady=(0, 4))
        tk.Label(
            ahdr,
            text="AUDIO ALERT SYSTEM",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_MUTED,
            font=(styles.FONT_UI, 7, "bold"),
        ).pack(side=tk.LEFT)
        make_button(
            ahdr, "Test Beep", self.test_alarm_beep,
            bg=styles.BLUE_TINT, fg=styles.BLUE_SIGNAL, border=styles.BLUE_DEEP,
            padx=9, pady=2
        ).pack(side=tk.RIGHT)

        self._var_alarm_enabled = tk.BooleanVar(value=self.cfg.alarm.enabled)
        self._var_possible_sound = tk.BooleanVar(value=self.cfg.alarm.possible_sound_enabled)
        self._var_disconnect_sound = tk.BooleanVar(value=self.cfg.alarm.disconnect_notice_enabled)

        chk_opts = dict(
            bg=styles.BG_PANEL, fg=styles.TEXT_PRIMARY, selectcolor=styles.BG_INPUT,
            activebackground=styles.BG_PANEL, activeforeground=styles.TEXT_PRIMARY,
            font=(styles.FONT_UI, 8), highlightthickness=0, bd=0,
        )
        tk.Checkbutton(
            audio_panel, text="Enable confirmed movement beep",
            variable=self._var_alarm_enabled, command=self._sync_alarm_settings, **chk_opts
        ).pack(anchor="w")
        tk.Checkbutton(
            audio_panel, text="Enable soft ping on possible activity",
            variable=self._var_possible_sound, command=self._sync_alarm_settings, **chk_opts
        ).pack(anchor="w")
        tk.Checkbutton(
            audio_panel, text="Optional disconnect notice (off by default)",
            variable=self._var_disconnect_sound, command=self._sync_alarm_settings, **chk_opts
        ).pack(anchor="w")

        sliders = tk.Frame(audio_panel, bg=styles.BG_PANEL)
        sliders.pack(fill=tk.X, pady=(4, 0))
        sliders.columnconfigure(1, weight=1)

        self._var_vol = tk.DoubleVar(value=round(self.cfg.alarm.volume * 100))
        self._var_dur = tk.IntVar(value=self.cfg.alarm.duration_ms)
        self._var_cool = tk.DoubleVar(value=self.cfg.alarm.cooldown_seconds)

        for r, (lbl, var, lo, hi, res) in enumerate([
            ("Volume %", self._var_vol, 0, 100, 5),
            ("Beep ms", self._var_dur, 80, 600, 20),
            ("Cooldown s", self._var_cool, 2, 30, 1),
        ]):
            tk.Label(
                sliders, text=lbl, bg=styles.BG_PANEL, fg=styles.TEXT_SECONDARY,
                font=(styles.FONT_UI, 8), width=10, anchor="w"
            ).grid(row=r, column=0, sticky="w")
            tk.Scale(
                sliders, from_=lo, to=hi, resolution=res, orient=tk.HORIZONTAL,
                variable=var, command=lambda _v: self._sync_alarm_settings(),
                bg=styles.BG_PANEL, fg=styles.TEXT_PRIMARY, troughcolor=styles.BG_INPUT,
                activebackground=styles.BLUE_SIGNAL, highlightthickness=0, bd=0,
                showvalue=True, length=150, font=(styles.FONT_MONO, 7), sliderlength=14,
            ).grid(row=r, column=1, sticky="ew")

        self._alarm_status_lbl = tk.Label(
            audio_panel, text="Audio engine ready (winsound WAV)",
            bg=styles.BG_PANEL, fg=styles.TEXT_MUTED, font=(styles.FONT_MONO, 7), anchor="w"
        )
        self._alarm_status_lbl.pack(fill=tk.X, pady=(2, 0))

        # System Info Card
        sys_panel = tk.Frame(
            right_col,
            bg=styles.BG_PANEL,
            highlightthickness=1,
            highlightbackground=styles.BORDER_SUBTLE,
            padx=12,
            pady=9,
        )
        sys_panel.pack(fill=tk.BOTH, expand=True)
        tk.Label(
            sys_panel,
            text="SYSTEM & WI-FI ADAPTER",
            bg=styles.BG_PANEL,
            fg=styles.TEXT_MUTED,
            font=(styles.FONT_UI, 7, "bold"),
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 3))

        self._sys_vars: dict[str, tk.Label] = {}
        for key, label in [
            ("adapter", "Adapter"),
            ("driver", "Driver"),
            ("ssid", "SSID / Band"),
            ("channel", "Ch / Radio"),
            ("rate", "Rx / Tx Rate"),
            ("conn", "Status"),
            ("csi", "CSI Status"),
        ]:
            row = tk.Frame(sys_panel, bg=styles.BG_PANEL)
            row.pack(fill=tk.X, pady=1)
            tk.Label(
                row, text=f"{label}:", width=11, anchor="w",
                bg=styles.BG_PANEL, fg=styles.TEXT_MUTED, font=(styles.FONT_UI, 8)
            ).pack(side=tk.LEFT)
            val_lbl = tk.Label(
                row, text="--", anchor="w",
                bg=styles.BG_PANEL,
                fg=styles.ORANGE_WARN if key == "csi" else styles.TEXT_PRIMARY,
                font=(styles.FONT_MONO, 8),
            )
            val_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
            self._sys_vars[key] = val_lbl

        self._sys_vars["adapter"].configure(text=self.hw_report.adapter_name[:34])
        self._sys_vars["driver"].configure(text=f"{self.hw_report.driver_version} ({self.hw_report.driver_date})")
        self._sys_vars["csi"].configure(
            text="UNAVAILABLE (RSSI-only mode)" if not self.hw_report.csi_available else "AVAILABLE"
        )

        # 4) Lower Tabbed Console
        bottom = tk.Frame(self.root, bg=styles.BG_CANVAS, padx=14, pady=10)
        bottom.pack(fill=tk.X)

        self._tabs = ttk.Notebook(bottom)
        self._tabs.pack(fill=tk.X)

        # Tab 1: Detection History
        tab_log = tk.Frame(self._tabs, bg=styles.BG_PANEL, padx=8, pady=6)
        self._tabs.add(tab_log, text="Detection History")

        cols = ("time", "state", "severity", "score", "quality", "detail")
        self._tree = ttk.Treeview(
            tab_log, columns=cols, show="headings", height=6, style="Wave.Treeview"
        )
        for col, heading, width in [
            ("time", "Timestamp", 160),
            ("state", "State", 165),
            ("severity", "Severity", 90),
            ("score", "Score", 70),
            ("quality", "Quality", 70),
            ("detail", "Detail / Evidence", 680),
        ]:
            self._tree.heading(col, text=heading)
            self._tree.column(col, width=width, anchor="w")
        sb = ttk.Scrollbar(tab_log, orient=tk.VERTICAL, command=self._tree.yview, style="Wave.Vertical.TScrollbar")
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        # Tab 2: Controlled Experiments
        tab_exp = tk.Frame(self._tabs, bg=styles.BG_PANEL, padx=12, pady=10)
        self._tabs.add(tab_exp, text="Experiments (Ground Truth)")

        exp_top = tk.Frame(tab_exp, bg=styles.BG_PANEL)
        exp_top.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            exp_top, text="Experiment Name:", bg=styles.BG_PANEL,
            fg=styles.TEXT_SECONDARY, font=(styles.FONT_UI, 8)
        ).pack(side=tk.LEFT)
        self._exp_name_var = tk.StringVar(value="room-baseline-test")
        tk.Entry(
            exp_top, textvariable=self._exp_name_var, width=24,
            bg=styles.BG_INPUT, fg=styles.TEXT_PRIMARY, insertbackground=styles.TEXT_PRIMARY,
            relief=tk.FLAT, highlightthickness=1, highlightbackground=styles.BORDER_STRONG,
            font=(styles.FONT_MONO, 9),
        ).pack(side=tk.LEFT, padx=(6, 12))

        tk.Label(
            exp_top, text="Label:", bg=styles.BG_PANEL,
            fg=styles.TEXT_SECONDARY, font=(styles.FONT_UI, 8)
        ).pack(side=tk.LEFT)
        self._exp_label_var = tk.StringVar(value=GROUND_TRUTH_LABELS[0])
        lbl_menu = ttk.Combobox(
            exp_top, textvariable=self._exp_label_var, values=list(GROUND_TRUTH_LABELS),
            state="readonly", width=22,
        )
        lbl_menu.pack(side=tk.LEFT, padx=(6, 8))
        lbl_menu.bind("<<ComboboxSelected>>", lambda _e: self._update_exp_label())

        tk.Label(
            exp_top, text="Note:", bg=styles.BG_PANEL,
            fg=styles.TEXT_SECONDARY, font=(styles.FONT_UI, 8)
        ).pack(side=tk.LEFT)
        self._exp_note_var = tk.StringVar(value="")
        tk.Entry(
            exp_top, textvariable=self._exp_note_var, width=22,
            bg=styles.BG_INPUT, fg=styles.TEXT_PRIMARY, insertbackground=styles.TEXT_PRIMARY,
            relief=tk.FLAT, highlightthickness=1, highlightbackground=styles.BORDER_STRONG,
            font=(styles.FONT_UI, 9),
        ).pack(side=tk.LEFT, padx=(6, 10))
        make_button(exp_top, "Apply Label", self._update_exp_label, padx=8, pady=3).pack(side=tk.LEFT, padx=(0, 8))

        self._btn_exp_toggle = make_button(
            exp_top, "Start Experiment", self._toggle_experiment,
            bg=styles.BLUE_TINT, fg=styles.BLUE_SIGNAL, border=styles.BLUE_DEEP, padx=10, pady=3
        )
        self._btn_exp_toggle.pack(side=tk.LEFT)

        self._exp_summary_lbl = tk.Label(
            tab_exp,
            text=(
                "Use Experiment Mode to compare detector output against manually labelled ground-truth "
                "phases (stable room, controlled movement, wireless change, position change). "
                "Reports compute honest TP / FP / FN / Precision / Recall."
            ),
            bg=styles.BG_INPUT, fg=styles.TEXT_SECONDARY, font=(styles.FONT_MONO, 8),
            anchor="w", justify=tk.LEFT, padx=10, pady=10,
            highlightthickness=1, highlightbackground=styles.BORDER_SUBTLE,
        )
        self._exp_summary_lbl.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        # Tab 3: Hardware & CSI Report
        tab_hw = tk.Frame(self._tabs, bg=styles.BG_PANEL, padx=8, pady=6)
        self._tabs.add(tab_hw, text="Hardware & Limitations")
        self._hw_text = tk.Text(
            tab_hw, height=7, bg=styles.BG_INPUT, fg=styles.TEXT_PRIMARY,
            font=(styles.FONT_MONO, 8), relief=tk.FLAT, wrap=tk.WORD, padx=10, pady=8,
            highlightthickness=1, highlightbackground=styles.BORDER_SUBTLE,
        )
        self._hw_text.pack(fill=tk.BOTH, expand=True)

        # Tab 4: Detection Thresholds
        tab_cfg = tk.Frame(self._tabs, bg=styles.BG_PANEL, padx=12, pady=10)
        self._tabs.add(tab_cfg, text="Thresholds & Polling")

        grid = tk.Frame(tab_cfg, bg=styles.BG_PANEL)
        grid.pack(fill=tk.X)

        self._var_dev_poss = tk.DoubleVar(value=self.cfg.detection.deviation_possible_db)
        self._var_dev_conf = tk.DoubleVar(value=self.cfg.detection.deviation_confirm_db)
        self._var_z_conf = tk.DoubleVar(value=self.cfg.detection.zscore_confirm)
        self._var_conf_n = tk.IntVar(value=self.cfg.detection.confirm_samples)
        self._var_poll_ms = tk.IntVar(value=self.cfg.collector.poll_interval_ms)
        self._var_traffic_kb = tk.DoubleVar(value=self.cfg.signal.traffic_burst_kbps)

        fields = [
            ("Possible Δ RSSI (dB)", self._var_dev_poss, 1.0, 12.0, 0.5),
            ("Confirm Δ RSSI (dB)", self._var_dev_conf, 2.0, 18.0, 0.5),
            ("Confirm Z-score", self._var_z_conf, 1.5, 8.0, 0.1),
            ("Confirm persistence (samples)", self._var_conf_n, 2, 12, 1),
            ("Poll interval (ms)", self._var_poll_ms, 250, 2000, 50),
            ("Traffic guard (kbps)", self._var_traffic_kb, 500, 20000, 500),
        ]
        for idx, (lbl, var, lo, hi, res) in enumerate(fields):
            r, c = divmod(idx, 3)
            box = tk.Frame(grid, bg=styles.BG_PANEL, padx=10, pady=4)
            box.grid(row=r, column=c, sticky="ew")
            grid.columnconfigure(c, weight=1)
            tk.Label(
                box, text=lbl, bg=styles.BG_PANEL, fg=styles.TEXT_SECONDARY,
                font=(styles.FONT_UI, 8), anchor="w"
            ).pack(fill=tk.X)
            tk.Scale(
                box, from_=lo, to=hi, resolution=res, orient=tk.HORIZONTAL,
                variable=var, bg=styles.BG_PANEL, fg=styles.TEXT_PRIMARY,
                troughcolor=styles.BG_INPUT, activebackground=styles.BLUE_SIGNAL,
                highlightthickness=0, bd=0, font=(styles.FONT_MONO, 7),
            ).pack(fill=tk.X)

        make_button(
            tab_cfg, "Apply & Save Settings", self._save_detection_settings,
            bg=styles.BLUE_TINT, fg=styles.BLUE_SIGNAL, border=styles.BLUE_DEEP
        ).pack(anchor="e", pady=(6, 0))

    # ------------------------------------------------------------------ Helpers
    def _load_initial_history(self) -> None:
        for row in reversed(self.db.fetch_recent_events(limit=60)):
            self._insert_event_row(
                row.get("iso_time", ""),
                row.get("state", ""),
                row.get("severity") or "",
                f"{float(row.get('confidence') or 0.0) * 100:.0f}%",
                f"{float(row.get('quality') or 0.0) * 100:.0f}%",
                row.get("detail") or row.get("label") or "",
            )

    def _insert_event_row(
        self, iso_time: str, state: str, severity: str, score: str, quality: str, detail: str
    ) -> None:
        short_time = iso_time.replace("T", " ")[:19]
        self._tree.insert(
            "", 0, values=(short_time, state, severity or "info", score, quality, detail)
        )
        children = self._tree.get_children()
        if len(children) > 200:
            self._tree.delete(children[-1])

    def _populate_hardware_tab(self) -> None:
        r = self.hw_report
        lines = [
            f"Adapter         : {r.adapter_name}",
            f"Interface       : {r.interface_name}",
            f"Driver          : {r.driver_file} v{r.driver_version} ({r.driver_date}) — {r.driver_provider}",
            f"INF / IHV DLL   : {r.inf_name} | {r.ihv_dll_path}",
            f"IHV Exports     : {', '.join(r.ihv_exports) if r.ihv_exports else 'None reported'}",
            f"API Capabilities: wlanapi={r.wlanapi_available} | RSSI={r.rssi_supported} | Signal%={r.signal_percent_supported} | BSS={r.bss_list_supported} | Stats={r.statistics_supported}",
            f"Npcap / Hosted  : npcap={r.npcap_installed} | hosted_network={r.hosted_network_supported}",
            f"CSI Available   : {r.csi_available}  ({r.sensing_mode})",
            f"CSI Verdict     : {r.csi_reason}",
            "",
            "Known Limitations:",
        ]
        for lim in r.limitations:
            lines.append(f"  - {lim}")
        self._hw_text.configure(state=tk.NORMAL)
        self._hw_text.delete("1.0", tk.END)
        self._hw_text.insert("1.0", "\n".join(lines))
        self._hw_text.configure(state=tk.DISABLED)

    def _on_alarm_callback(self, event: AlarmEvent) -> None:
        try:
            self.alarm_queue.put_nowait(event)
        except queue.Full:
            pass

    # ------------------------------------------------------------------ Actions
    def start_monitoring(self) -> None:
        with self._cmd_lock:
            self._monitoring_enabled = True
            self.detector.set_monitoring(True)
        self._alarm_status_lbl.configure(text="Monitoring started")

    def stop_monitoring(self) -> None:
        with self._cmd_lock:
            self._monitoring_enabled = False
            self.calibrator.cancel()
            self.detector.set_monitoring(False)
        self._state_pill.set_state(DetectionState.IDLE.value)
        self._mv_headline.configure(text="Monitoring paused")
        self._mv_detail.configure(text="Press Start Monitoring to resume real-time RSSI analysis.")

    def _queue_calibration_start(self) -> None:
        with self._cmd_lock:
            self._pending_start_cal = True

    def start_calibration(self) -> None:
        with self._cmd_lock:
            self._monitoring_enabled = True
            self._pending_start_cal = True
        self._cal_lbl.configure(
            text="Starting calibration... (experimental baseline, not proof room is empty)"
        )

    def reset_baseline(self) -> None:
        with self._cmd_lock:
            self._pending_reset_bl = True
        self.graph.set_baseline(None)
        self._kpi_baseline.update_metric("Not set", "Run calibration")
        self._cal_lbl.configure(text="Baseline cleared. Recalibrate before anomaly detection.")
        self._cal_progress["value"] = 0

    def test_alarm_beep(self) -> None:
        self._sync_alarm_settings()
        self.alarm.test_beep()

    def _sync_alarm_settings(self) -> None:
        self.cfg.alarm.enabled = bool(self._var_alarm_enabled.get())
        self.cfg.alarm.possible_sound_enabled = bool(self._var_possible_sound.get())
        self.cfg.alarm.disconnect_notice_enabled = bool(self._var_disconnect_sound.get())
        self.cfg.alarm.volume = max(0.0, min(1.0, float(self._var_vol.get()) / 100.0))
        self.cfg.alarm.duration_ms = int(self._var_dur.get())
        self.cfg.alarm.cooldown_seconds = float(self._var_cool.get())
        self.cfg.save()

    def _save_detection_settings(self) -> None:
        self.cfg.detection.deviation_possible_db = float(self._var_dev_poss.get())
        self.cfg.detection.deviation_confirm_db = float(self._var_dev_conf.get())
        self.cfg.detection.zscore_confirm = float(self._var_z_conf.get())
        self.cfg.detection.confirm_samples = int(self._var_conf_n.get())
        self.cfg.collector.poll_interval_ms = int(self._var_poll_ms.get())
        self.cfg.signal.traffic_burst_kbps = float(self._var_traffic_kb.get())
        self.cfg.save()
        self._alarm_status_lbl.configure(text="Settings saved and applied")

    def export_csv(self) -> None:
        written = export_all_to_csv(self.db, EXPERIMENTS_DIR)
        first_dir = next(iter(written.values())).parent if written else EXPERIMENTS_DIR
        messagebox.showinfo(
            "WAVE SENSE Export Complete",
            f"Exported {len(written)} CSV files to:\n{first_dir}",
        )

    def _update_exp_label(self) -> None:
        self.experiments.set_ground_truth(
            self._exp_label_var.get(), self._exp_note_var.get()
        )

    def _toggle_experiment(self) -> None:
        if not self.experiments.active:
            name = self._exp_name_var.get().strip() or "experiment"
            exp_id = self.experiments.start(name, self._exp_label_var.get())
            self.experiments.set_ground_truth(
                self._exp_label_var.get(), self._exp_note_var.get()
            )
            self._btn_exp_toggle.configure(
                text="Stop & Report", bg="#2A1619", fg="#FCA5A5", highlightbackground="#7F2932"
            )
            self._exp_summary_lbl.configure(
                text=f"RECORDING Experiment '{name}' ({exp_id}) — Current ground truth: {self._exp_label_var.get()}"
            )
        else:
            entries = list(self.experiments.entries)
            summary = self.experiments.stop_and_summarize()
            self.db.save_experiment(summary, entries)
            paths = export_experiment_bundle(self.experiments, summary, entries, EXPERIMENTS_DIR)
            self._btn_exp_toggle.configure(
                text="Start Experiment", bg=styles.BLUE_TINT, fg=styles.BLUE_SIGNAL,
                highlightbackground=styles.BLUE_DEEP
            )
            prec = f"{summary.precision*100:.1f}%" if summary.precision is not None else "N/A"
            rec = f"{summary.recall*100:.1f}%" if summary.recall is not None else "N/A"
            std = f"{summary.std_rssi_dbm:.2f} dB" if summary.std_rssi_dbm is not None else "N/A"
            self._exp_summary_lbl.configure(
                text=(
                    f"Experiment '{summary.name}' saved ({summary.valid_samples} valid samples, σ={std})\n"
                    f"TP={summary.true_positives}  FP={summary.false_positives}  "
                    f"FN={summary.false_negatives}  TN={summary.true_negatives}  |  "
                    f"Precision={prec}  Recall={rec}\n"
                    f"Report: {paths['report']}"
                )
            )

    # ------------------------------------------------------------------ Worker Thread
    def _collector_loop(self) -> None:
        while not self._stop_event.is_set():
            t0 = time.monotonic()

            with self._cmd_lock:
                start_cal = self._pending_start_cal
                reset_bl = self._pending_reset_bl
                self._pending_start_cal = False
                self._pending_reset_bl = False
                monitoring = self._monitoring_enabled

            if reset_bl:
                self.calibrator.reset_baseline()
                self.processor.set_baseline(None)
                self.processor.reset_filters()
                self.detector.set_baseline_ready(False)
                self._last_cal_msg = None

            sample = self.collector.collect()

            if start_cal:
                if sample.connection_state == ConnectionState.CONNECTED:
                    self.calibrator.start(now=sample.timestamp)
                    self.detector.set_calibrating(True)
                    self._last_cal_msg = "Calibrating reference baseline..."
                else:
                    self._last_cal_msg = "Calibration waiting: Wi-Fi is not connected."

            # Handle active calibration
            cal_msg = self._last_cal_msg
            if self.calibrator.active:
                done, profile, msg = self.calibrator.add_sample(sample)
                if done:
                    self.detector.set_calibrating(False)
                    self._last_cal_msg = msg
                    cal_msg = msg
                    if profile is not None:
                        self.processor.set_baseline(profile)
                        self.detector.set_baseline_ready(True)
                        self.db.record_calibration(profile)

            metrics = self.processor.process(sample)
            result = self.detector.evaluate(metrics)

            # Persist real data only when monitoring or calibrating
            if monitoring or self.calibrator.active:
                self.db.record_telemetry(sample, metrics, result)

            if result.new_event:
                self.db.record_event(result)
                if result.event_severity == "confirmed":
                    self.alarm.trigger_confirmed(result.detail, now=sample.timestamp)
                elif result.event_severity == "possible":
                    self.alarm.trigger_possible(result.detail, now=sample.timestamp)
                elif result.event_severity == "unavailable":
                    self.alarm.trigger_sensor_unavailable(result.detail, now=sample.timestamp)

            if self.experiments.active:
                self.experiments.record(sample, metrics, result)

            snap = EngineSnapshot(
                sample=sample,
                metrics=metrics,
                result=result,
                calibration_active=self.calibrator.active,
                calibration_progress=self.calibrator.progress(sample.timestamp),
                calibration_remaining=self.calibrator.remaining_seconds(sample.timestamp),
                calibration_message=cal_msg,
                baseline=self.calibrator.current_baseline,
                experiment_active=self.experiments.active,
                experiment_count=len(self.experiments.entries),
            )
            try:
                self._ui_queue.put_nowait(snap)
            except queue.Full:
                try:
                    self._ui_queue.get_nowait()
                    self._ui_queue.put_nowait(snap)
                except queue.Empty:
                    pass

            interval_s = max(0.25, self.cfg.collector.poll_interval_ms / 1000.0)
            elapsed = time.monotonic() - t0
            self._stop_event.wait(max(0.05, interval_s - elapsed))

    # ------------------------------------------------------------------ UI Updates
    def _ui_poll(self) -> None:
        if self._stop_event.is_set():
            return

        # Drain alarm events
        while True:
            try:
                evt = self.alarm_queue.get_nowait()
            except queue.Empty:
                break
            self.db.record_alarm(evt)
            tag = "PLAYED" if evt.played else "MUTED"
            self._alarm_status_lbl.configure(
                text=f"[{evt.iso_time[11:19]}] {evt.kind.upper()} ({tag})"
            )

        # Drain snapshots
        latest: EngineSnapshot | None = None
        while True:
            try:
                snap = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            latest = snap
            self.graph.push_point(
                GraphPoint(
                    timestamp=snap.sample.timestamp,
                    raw_rssi=float(snap.sample.rssi_dbm)
                    if snap.sample.rssi_dbm is not None
                    else None,
                    ema_rssi=snap.metrics.ema_fast_dbm,
                    state=snap.result.state.value,
                    event_severity=snap.result.event_severity
                    if snap.result.new_event
                    else None,
                )
            )
            if snap.result.new_event:
                self._last_event_time = snap.result.iso_time.replace("T", " ")[:19]
                self._insert_event_row(
                    snap.result.iso_time,
                    snap.result.state.value,
                    snap.result.event_severity or "",
                    f"{snap.result.confidence * 100:.0f}%",
                    f"{snap.result.quality * 100:.0f}%",
                    snap.result.detail,
                )

        if latest is not None:
            self._render_snapshot(latest)

        self.root.after(80, self._ui_poll)

    def _render_snapshot(self, snap: EngineSnapshot) -> None:
        s = snap.sample
        m = snap.metrics
        r = snap.result

        # State pill & movement card
        self._state_pill.set_state(r.state.value)
        state_color = styles.STATE_STYLE.get(
            r.state.value, ("", styles.TEXT_PRIMARY, "")
        )[1]
        self._mv_headline.configure(text=r.label, fg=state_color)
        self._mv_detail.configure(text=r.detail)
        self._last_event_lbl.configure(text=f"Last event: {self._last_event_time}")
        self._conf_gauge.set_value(
            r.confidence,
            self.cfg.detection.score_possible,
            self.cfg.detection.score_confirm,
        )

        # Graph baseline overlay
        if snap.baseline is not None:
            self.graph.set_baseline(
                snap.baseline.mean_rssi_dbm,
                max(snap.baseline.effective_sigma, self.cfg.signal.min_baseline_sigma),
                self.cfg.detection.deviation_possible_db,
                self.cfg.detection.deviation_confirm_db,
            )
        else:
            self.graph.set_baseline(None)

        self._graph_source_lbl.configure(
            text=f"Source: {s.source} · Poll: {self.cfg.collector.poll_interval_ms} ms · {s.iso_time[11:19]}"
        )

        # KPI Cards
        if s.rssi_dbm is not None:
            self._kpi_rssi.update_metric(
                f"{s.rssi_dbm} dBm",
                f"EMA: {m.ema_fast_dbm:.1f} dBm" if m.ema_fast_dbm is not None else s.source,
                styles.BLUE_SIGNAL,
            )
        else:
            self._kpi_rssi.update_metric("N/A", s.error or "No RSSI", styles.SLATE_OFF)

        if s.signal_percent is not None:
            sig_col = (
                styles.GREEN_OK if s.signal_percent >= 55
                else styles.ORANGE_WARN if s.signal_percent >= 30
                else styles.RED_ALERT
            )
            self._kpi_signal.update_metric(f"{s.signal_percent}%", s.connection_state.value.title(), sig_col)
        else:
            self._kpi_signal.update_metric("--%", s.connection_state.value.title(), styles.SLATE_OFF)

        if snap.baseline is not None:
            b = snap.baseline
            self._kpi_baseline.update_metric(
                f"{b.mean_rssi_dbm:.1f} dBm",
                f"σ={b.std_rssi_dbm:.2f} dB · {b.stability_label.replace('_', ' ').title()}",
                styles.CYAN_CALIB,
            )
        else:
            self._kpi_baseline.update_metric("Not set", "Run calibration", styles.SLATE_OFF)

        self._kpi_dev.update_metric(
            f"Δ {m.deviation_dbm:.1f} dB",
            f"z = {m.z_score:.2f} · MAD σ = {m.mad_noise_dbm:.2f}",
            styles.ORANGE_WARN if m.anomaly_flag else styles.TEXT_PRIMARY,
        )

        score_col = (
            styles.RED_ALERT if r.confidence >= self.cfg.detection.score_confirm
            else styles.ORANGE_WARN if r.confidence >= self.cfg.detection.score_possible
            else styles.GREEN_OK
        )
        self._kpi_score.update_metric(
            f"{r.confidence * 100:.0f}%",
            f"Quality: {r.quality * 100:.0f}%",
            score_col,
        )

        traffic_sub = "Download guard ACTIVE" if m.traffic_burst else "Download guard idle"
        self._kpi_traffic.update_metric(
            f"{m.traffic_total_kbps:.0f} kbps",
            traffic_sub,
            styles.ORANGE_WARN if m.traffic_burst else styles.TEXT_PRIMARY,
        )

        # Calibration bar
        if snap.calibration_active:
            pct = snap.calibration_progress * 100.0
            self._cal_progress["value"] = pct
            self._cal_lbl.configure(
                text=(
                    f"Calibrating baseline ({pct:.0f}% · {snap.calibration_remaining:.0f}s left) "
                    "· Reference only, does not prove room is empty"
                ),
                fg=styles.CYAN_CALIB,
            )
        elif snap.baseline is not None:
            self._cal_progress["value"] = 100
            self._cal_lbl.configure(
                text=f"Baseline active ({snap.baseline.valid_count} samples, {snap.baseline.stability_label}) · Not proof room is empty",
                fg=styles.TEXT_SECONDARY,
            )
        else:
            self._cal_progress["value"] = 0
            self._cal_lbl.configure(
                text=snap.calibration_message or "No baseline calibrated.",
                fg=styles.ORANGE_WARN,
            )

        # System info
        self._sys_vars["ssid"].configure(
            text=f"{s.ssid or 'None'} ({s.band or '--'})"
        )
        self._sys_vars["channel"].configure(
            text=f"Ch {s.channel if s.channel is not None else '--'} · {s.radio_type or '--'}"
        )
        self._sys_vars["rate"].configure(
            text=f"{s.rx_rate_mbps or 0:.0f} / {s.tx_rate_mbps or 0:.0f} Mbps"
        )
        conn_col = (
            styles.GREEN_OK
            if s.connection_state == ConnectionState.CONNECTED
            else styles.RED_ALERT
        )
        self._sys_vars["conn"].configure(
            text=s.connection_state.value.upper(), fg=conn_col
        )

        # Experiment live counter
        if snap.experiment_active:
            self._exp_summary_lbl.configure(
                text=(
                    f"RECORDING '{self.experiments.experiment_name}' · "
                    f"{snap.experiment_count} real samples · "
                    f"Ground truth: {self.experiments.current_label} · "
                    f"RSSI: {s.rssi_dbm if s.rssi_dbm is not None else 'N/A'} dBm · "
                    f"Detector: {r.state.value}"
                )
            )

    def on_close(self) -> None:
        self._stop_event.set()
        if hasattr(self, "_worker") and self._worker.is_alive():
            self._worker.join(timeout=2.0)
        self.collector.close()
        self.alarm.shutdown()
        self.db.close()
        self.root.destroy()
