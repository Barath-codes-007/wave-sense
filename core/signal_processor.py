"""Conservative RSSI signal processing engine for WAVE SENSE.

Implements:
- Median despiking
- Fast/slow exponential moving averages (EMA)
- Rolling moving average, standard deviation, and MAD-based noise estimation
- Baseline comparison and robust z-score
- Measurement quality assessment
- Network traffic-burst and BSSID-roaming separation
- Transparent, non-fabricated experimental confidence score
"""

from __future__ import annotations

import math
import statistics
from collections import deque

from config import DetectionConfig, SignalConfig
from core.models import BaselineProfile, ConnectionState, SignalMetrics, WifiSample


def compute_mad_sigma(values: list[float]) -> float:
    """Compute robust standard deviation estimate from Median Absolute Deviation."""
    if len(values) < 2:
        return 0.0
    med = statistics.median(values)
    abs_devs = [abs(v - med) for v in values]
    return 1.4826 * statistics.median(abs_devs)


class SignalProcessor:
    """Processes real Wi-Fi RSSI telemetry streams conservatively."""

    def __init__(
        self,
        signal_cfg: SignalConfig | None = None,
        detection_cfg: DetectionConfig | None = None,
    ) -> None:
        self.cfg = signal_cfg or SignalConfig()
        self.det_cfg = detection_cfg or DetectionConfig()
        self.baseline: BaselineProfile | None = None

        self._raw_window: deque[float] = deque(maxlen=max(3, self.cfg.median_window))
        self._filtered_history: deque[float] = deque(
            maxlen=max(6, self.cfg.rolling_window)
        )
        self._ema_fast: float | None = None
        self._ema_slow: float | None = None
        self._last_valid_ts: float | None = None
        self._last_bssid: str | None = None
        self._roam_cooldown: int = 0
        self._history_pairs: deque[tuple[float, float]] = deque(
            maxlen=max(30, self.cfg.history_size)
        )

    def reset_filters(self) -> None:
        """Clear transient smoothing buffers without deleting baseline."""
        self._raw_window.clear()
        self._filtered_history.clear()
        self._ema_fast = None
        self._ema_slow = None
        self._last_valid_ts = None
        self._roam_cooldown = 0
        self._history_pairs.clear()

    def set_baseline(self, baseline: BaselineProfile | None) -> None:
        self.baseline = baseline
        if baseline is not None and baseline.bssid:
            self._last_bssid = baseline.bssid.lower()

    def _clamp(self, value: float, low: float = 0.0, high: float = 1.0) -> float:
        return max(low, min(high, value))

    def process(self, sample: WifiSample) -> SignalMetrics:
        traffic_total = sample.traffic_rx_kbps + sample.traffic_tx_kbps
        traffic_burst = traffic_total >= self.cfg.traffic_burst_kbps

        # Reject invalid or disconnected samples honestly
        if (
            sample.connection_state != ConnectionState.CONNECTED
            or sample.rssi_dbm is None
            or not (
                self.cfg.min_valid_rssi <= sample.rssi_dbm <= self.cfg.max_valid_rssi
            )
        ):
            reason = (
                sample.error
                or f"Connection={sample.connection_state.value}, RSSI={sample.rssi_dbm}"
            )
            return SignalMetrics(
                timestamp=sample.timestamp,
                raw_rssi_dbm=float(sample.rssi_dbm)
                if sample.rssi_dbm is not None
                else None,
                filtered_rssi_dbm=None,
                ema_fast_dbm=self._ema_fast,
                ema_slow_dbm=self._ema_slow,
                moving_avg_dbm=None,
                rolling_std_dbm=0.0,
                mad_noise_dbm=0.0,
                baseline_mean_dbm=self.baseline.mean_rssi_dbm
                if self.baseline
                else None,
                deviation_dbm=0.0,
                z_score=0.0,
                variability_ratio=0.0,
                traffic_total_kbps=round(traffic_total, 1),
                traffic_burst=traffic_burst,
                bssid_changed=False,
                quality_score=0.0,
                confidence_score=0.0,
                anomaly_flag=False,
                reason=f"Measurement unavailable ({reason})",
            )

        raw = float(sample.rssi_dbm)

        # Detect AP roaming (BSSID change) — not human movement!
        bssid_changed = False
        cur_bssid = sample.bssid.lower() if sample.bssid else None
        if cur_bssid is not None:
            if self._last_bssid is not None and cur_bssid != self._last_bssid:
                bssid_changed = True
                self._roam_cooldown = self.det_cfg.roam_suppress_samples
                self._raw_window.clear()
                self._filtered_history.clear()
                self._ema_fast = raw
                self._ema_slow = raw
            self._last_bssid = cur_bssid

        if self._roam_cooldown > 0:
            if not bssid_changed:
                self._roam_cooldown -= 1

        # Temporal gap penalty
        gap_seconds = (
            sample.timestamp - self._last_valid_ts
            if self._last_valid_ts is not None
            else 0.5
        )
        self._last_valid_ts = sample.timestamp

        # Median despiking
        self._raw_window.append(raw)
        filtered = float(statistics.median(self._raw_window))
        self._filtered_history.append(filtered)
        self._history_pairs.append((sample.timestamp, raw))

        # Fast / slow EMAs
        if self._ema_fast is None or self._ema_slow is None:
            self._ema_fast = filtered
            self._ema_slow = filtered
        else:
            af = self.cfg.ema_fast_alpha
            al = self.cfg.ema_slow_alpha
            self._ema_fast = af * filtered + (1.0 - af) * self._ema_fast
            self._ema_slow = al * filtered + (1.0 - al) * self._ema_slow

        win = list(self._filtered_history)
        moving_avg = sum(win) / len(win)
        rolling_std = statistics.pstdev(win) if len(win) >= 2 else 0.0
        mad_noise = compute_mad_sigma(win)

        # Measurement quality (0.0 - 1.0)
        quality = 1.0
        if gap_seconds > 2.5:
            quality -= min(0.45, (gap_seconds - 2.5) * 0.12)
        if sample.source == "netsh":
            quality -= 0.10  # Higher polling jitter than direct wlanapi
        if sample.signal_percent is None:
            quality -= 0.05
        if len(win) < 3:
            quality -= 0.10
        if self._roam_cooldown > 0:
            quality -= 0.35
        quality = self._clamp(quality, 0.05, 1.0)

        # Compare against baseline if calibrated, otherwise report monitoring drift
        if self.baseline is not None:
            base_mean = self.baseline.mean_rssi_dbm
            base_sigma = max(
                self.baseline.effective_sigma, self.cfg.min_baseline_sigma
            )
            deviation = abs(self._ema_fast - base_mean)
            z_score = deviation / base_sigma
            local_noise = max(rolling_std, mad_noise)
            variability_ratio = local_noise / base_sigma
        else:
            base_mean = None
            base_sigma = max(rolling_std, self.cfg.min_baseline_sigma)
            deviation = abs(self._ema_fast - self._ema_slow)
            z_score = deviation / base_sigma
            variability_ratio = 1.0

        # Transparent experimental confidence score (NOT a probability of human presence)
        dev_norm = self._clamp(
            deviation / max(self.det_cfg.deviation_confirm_db * 1.4, 1.0)
        )
        z_norm = self._clamp(z_score / max(self.det_cfg.zscore_confirm * 1.3, 1.0))
        var_norm = self._clamp(
            (variability_ratio - 1.0)
            / max(self.det_cfg.variability_ratio_confirm - 0.8, 0.5)
        )

        # Weighted combination favoring sustained deviation + statistical rarity
        raw_score = 0.42 * z_norm + 0.36 * dev_norm + 0.22 * var_norm

        reasons: list[str] = []
        if bssid_changed or self._roam_cooldown > 0:
            raw_score *= 0.1
            reasons.append("AP BSSID roam guard active")
        if traffic_burst:
            raw_score *= self.cfg.traffic_penalty_factor
            reasons.append(f"High traffic ({traffic_total:.0f} kbps) dampening")

        confidence = self._clamp(raw_score * (0.55 + 0.45 * quality))
        if self.baseline is None:
            confidence *= 0.35  # Uncalibrated signals cannot be scored confidently
            reasons.append("No baseline calibrated")

        anomaly_flag = (
            self.baseline is not None
            and not bssid_changed
            and self._roam_cooldown == 0
            and (
                deviation >= self.det_cfg.deviation_possible_db
                or z_score >= self.det_cfg.zscore_possible
                or variability_ratio >= self.det_cfg.variability_ratio_possible
            )
        )

        if not reasons:
            if anomaly_flag:
                reasons.append(
                    f"Δ={deviation:.1f} dB, z={z_score:.2f}, var×={variability_ratio:.2f}"
                )
            else:
                reasons.append(
                    f"Within baseline band (Δ={deviation:.1f} dB, σ={rolling_std:.2f})"
                )

        # Protect against NaN/Inf
        if not math.isfinite(confidence):
            confidence = 0.0

        return SignalMetrics(
            timestamp=sample.timestamp,
            raw_rssi_dbm=raw,
            filtered_rssi_dbm=round(filtered, 3),
            ema_fast_dbm=round(self._ema_fast, 3),
            ema_slow_dbm=round(self._ema_slow, 3),
            moving_avg_dbm=round(moving_avg, 3),
            rolling_std_dbm=round(rolling_std, 3),
            mad_noise_dbm=round(mad_noise, 3),
            baseline_mean_dbm=round(base_mean, 3) if base_mean is not None else None,
            deviation_dbm=round(deviation, 3),
            z_score=round(z_score, 3),
            variability_ratio=round(variability_ratio, 3),
            traffic_total_kbps=round(traffic_total, 1),
            traffic_burst=traffic_burst,
            bssid_changed=bssid_changed,
            quality_score=round(quality, 3),
            confidence_score=round(confidence, 3),
            anomaly_flag=anomaly_flag,
            reason="; ".join(reasons),
        )

    def get_recent_raw_series(self) -> list[tuple[float, float]]:
        return list(self._history_pairs)
