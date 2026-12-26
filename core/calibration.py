"""Baseline calibration manager for WAVE SENSE.

Collects an experimental RSSI reference profile over a configurable duration.
Explicitly warns that an empty-room baseline is only a statistical reference,
not proof that the environment is unoccupied.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from config import BASELINE_PATH, CalibrationConfig
from core.models import BaselineProfile, WifiSample
from core.signal_processor import compute_mad_sigma


class CalibrationManager:
    """Manages baseline collection, evaluation, saving, loading, and reset."""

    def __init__(
        self,
        config: CalibrationConfig | None = None,
        storage_path: Path = BASELINE_PATH,
    ) -> None:
        self.cfg = config or CalibrationConfig()
        self.storage_path = storage_path
        self.active: bool = False
        self._start_ts: float = 0.0
        self._samples: list[WifiSample] = []
        self.current_baseline: BaselineProfile | None = self.load()

    def start(self, now: float | None = None) -> None:
        self.active = True
        self._start_ts = time.time() if now is None else now
        self._samples = []

    def cancel(self) -> None:
        self.active = False
        self._samples = []

    def reset_baseline(self) -> None:
        self.current_baseline = None
        if self.storage_path.exists():
            try:
                self.storage_path.unlink()
            except OSError:
                pass

    @property
    def sample_count(self) -> int:
        return len(self._samples)

    @property
    def valid_sample_count(self) -> int:
        return sum(1 for s in self._samples if s.is_valid_rssi)

    def progress(self, now: float | None = None) -> float:
        if not self.active:
            return 1.0 if self.current_baseline is not None else 0.0
        cur = time.time() if now is None else now
        elapsed = max(0.0, cur - self._start_ts)
        return min(1.0, elapsed / max(1.0, float(self.cfg.duration_seconds)))

    def remaining_seconds(self, now: float | None = None) -> float:
        if not self.active:
            return 0.0
        cur = time.time() if now is None else now
        return max(0.0, float(self.cfg.duration_seconds) - (cur - self._start_ts))

    def add_sample(
        self, sample: WifiSample
    ) -> tuple[bool, BaselineProfile | None, str | None]:
        """Add one sample during calibration.

        Returns (finished, baseline_or_none, status_message_or_error).
        """
        if not self.active:
            return False, None, None

        self._samples.append(sample)
        elapsed = sample.timestamp - self._start_ts
        if elapsed < self.cfg.duration_seconds:
            return False, None, None

        # Finish calibration
        self.active = False
        valid = [s for s in self._samples if s.is_valid_rssi and s.rssi_dbm is not None]
        if len(valid) < self.cfg.min_valid_samples:
            msg = (
                f"Calibration failed: only {len(valid)} valid RSSI samples "
                f"(need at least {self.cfg.min_valid_samples}). Check Wi-Fi connection."
            )
            self._samples = []
            return True, None, msg

        rssi_vals = [float(s.rssi_dbm) for s in valid if s.rssi_dbm is not None]
        sig_vals = [
            float(s.signal_percent) for s in valid if s.signal_percent is not None
        ]
        traffic_vals = [s.traffic_rx_kbps + s.traffic_tx_kbps for s in valid]

        mean_rssi = sum(rssi_vals) / len(rssi_vals)
        med_rssi = float(statistics.median(rssi_vals))
        std_rssi = statistics.pstdev(rssi_vals) if len(rssi_vals) >= 2 else 0.0
        mad_sigma = compute_mad_sigma(rssi_vals)

        if std_rssi <= 1.2:
            stability = "STABLE"
        elif std_rssi <= self.cfg.max_acceptable_std_db:
            stability = "MODERATE_VARIABILITY"
        else:
            stability = "HIGH_VARIABILITY"

        last = valid[-1]
        profile = BaselineProfile(
            created_at=datetime.now(timezone.utc)
            .astimezone()
            .isoformat(timespec="seconds"),
            duration_seconds=round(elapsed, 1),
            sample_count=len(self._samples),
            valid_count=len(valid),
            mean_rssi_dbm=round(mean_rssi, 3),
            median_rssi_dbm=round(med_rssi, 3),
            std_rssi_dbm=round(std_rssi, 3),
            mad_sigma_dbm=round(mad_sigma, 3),
            min_rssi_dbm=min(rssi_vals),
            max_rssi_dbm=max(rssi_vals),
            mean_signal_pct=round(sum(sig_vals) / len(sig_vals), 1)
            if sig_vals
            else None,
            mean_traffic_kbps=round(sum(traffic_vals) / len(traffic_vals), 1),
            ssid=last.ssid,
            bssid=last.bssid,
            channel=last.channel,
            band=last.band,
            stability_label=stability,
            notes=(
                "Experimental RSSI reference baseline. Does not prove the room is empty. "
                f"Signal variability classified as {stability}."
            ),
        )
        self.current_baseline = profile
        self.save(profile)
        self._samples = []
        return True, profile, profile.notes

    def save(self, profile: BaselineProfile) -> None:
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self.storage_path.write_text(
                json.dumps(profile.to_dict(), indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def load(self) -> BaselineProfile | None:
        if not self.storage_path.exists():
            return None
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            return BaselineProfile.from_dict(raw)
        except (OSError, KeyError, ValueError, json.JSONDecodeError):
            return None
