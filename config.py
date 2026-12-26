"""WAVE SENSE configuration and persistent settings."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
EXPERIMENTS_DIR = BASE_DIR / "experiments"
ASSETS_DIR = BASE_DIR / "assets"

CONFIG_PATH = DATA_DIR / "settings.json"
BASELINE_PATH = DATA_DIR / "baseline.json"
DB_PATH = DATA_DIR / "wave_sense.db"
HARDWARE_REPORT_PATH = DATA_DIR / "hardware_report.json"


@dataclass
class CollectorConfig:
    poll_interval_ms: int = 500
    bss_refresh_every_n: int = 4
    stale_after_seconds: float = 3.0
    preferred_interface: str = "Wi-Fi"
    use_netsh_fallback: bool = True


@dataclass
class SignalConfig:
    history_size: int = 240  # ~2 min at 500 ms
    median_window: int = 3
    ema_fast_alpha: float = 0.35
    ema_slow_alpha: float = 0.08
    rolling_window: int = 12
    min_baseline_sigma: float = 1.0  # Integer dBm floor avoids div-by-zero
    traffic_burst_kbps: float = 2500.0  # Suppress heavy download bursts
    traffic_penalty_factor: float = 0.45
    min_valid_rssi: float = -110.0
    max_valid_rssi: float = -10.0


@dataclass
class DetectionConfig:
    min_quality: float = 0.55
    deviation_possible_db: float = 2.5
    deviation_confirm_db: float = 4.0
    zscore_possible: float = 2.2
    zscore_confirm: float = 3.2
    variability_ratio_possible: float = 1.8
    variability_ratio_confirm: float = 2.6
    score_possible: float = 0.42
    score_confirm: float = 0.68
    possible_confirm_samples: int = 2
    confirm_samples: int = 4
    release_score: float = 0.30
    release_samples: int = 4
    event_cooldown_seconds: float = 6.0
    roam_suppress_samples: int = 4


@dataclass
class CalibrationConfig:
    duration_seconds: int = 20
    min_valid_samples: int = 16
    max_acceptable_std_db: float = 5.0
    auto_calibrate_on_start: bool = True


@dataclass
class AlarmConfig:
    enabled: bool = True
    possible_sound_enabled: bool = True
    disconnect_notice_enabled: bool = False  # Never alarm on missing data by default
    volume: float = 0.75  # 0.0 - 1.0
    duration_ms: int = 220
    cooldown_seconds: float = 8.0
    possible_freq_hz: int = 620
    confirm_freq_high_hz: int = 1320
    confirm_freq_low_hz: int = 1040
    disconnect_freq_hz: int = 380


@dataclass
class StorageConfig:
    db_enabled: bool = True
    retention_days: int = 30
    max_telemetry_rows: int = 250_000


@dataclass
class AppConfig:
    collector: CollectorConfig = field(default_factory=CollectorConfig)
    signal: SignalConfig = field(default_factory=SignalConfig)
    detection: DetectionConfig = field(default_factory=DetectionConfig)
    calibration: CalibrationConfig = field(default_factory=CalibrationConfig)
    alarm: AlarmConfig = field(default_factory=AlarmConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)

    def ensure_dirs(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        EXPERIMENTS_DIR.mkdir(parents=True, exist_ok=True)
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "AppConfig":
        cfg = cls()
        cfg.ensure_dirs()
        if not path.exists():
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cfg

        def _merge(obj: object, data: object) -> None:
            if not isinstance(data, dict):
                return
            for key, val in data.items():
                if hasattr(obj, key):
                    current = getattr(obj, key)
                    if type(val) is type(current) or (
                        isinstance(current, float) and isinstance(val, (int, float))
                    ):
                        setattr(obj, key, type(current)(val))

        _merge(cfg.collector, raw.get("collector"))
        _merge(cfg.signal, raw.get("signal"))
        _merge(cfg.detection, raw.get("detection"))
        _merge(cfg.calibration, raw.get("calibration"))
        _merge(cfg.alarm, raw.get("alarm"))
        _merge(cfg.storage, raw.get("storage"))
        return cfg
