"""Conservative 6-state experimental RSSI movement detector for WAVE SENSE.

States:
    IDLE
    CALIBRATING
    MONITORING
    POSSIBLE_ACTIVITY
    DETECTION_CONFIRMED
    SENSOR_UNAVAILABLE

IMPORTANT: An RSSI-only detector is an experimental signal-change detector,
not a proven human presence or through-wall detector.
"""

from __future__ import annotations

from datetime import datetime, timezone

from config import DetectionConfig
from core.models import DetectionResult, DetectionState, SignalMetrics


class MovementDetector:
    """Temporal-consistency state machine for experimental RSSI anomalies."""

    def __init__(self, config: DetectionConfig | None = None) -> None:
        self.cfg = config or DetectionConfig()
        self.state: DetectionState = DetectionState.IDLE
        self._active: bool = False
        self._calibrating: bool = False
        self._baseline_ready: bool = False

        self._possible_streak: int = 0
        self._confirm_streak: int = 0
        self._calm_streak: int = 0
        self._event_latched: bool = False
        self._last_confirmed_ts: float = 0.0
        self._last_possible_ts: float = 0.0
        self._last_unavailable_ts: float = 0.0

    def set_monitoring(self, active: bool) -> None:
        self._active = active
        if not active:
            self._calibrating = False
            self.state = DetectionState.IDLE
            self._reset_streaks()
        elif not self._calibrating:
            self.state = DetectionState.MONITORING

    def set_calibrating(self, calibrating: bool) -> None:
        self._calibrating = calibrating
        self._reset_streaks()
        if calibrating:
            self.state = DetectionState.CALIBRATING
        elif self._active:
            self.state = DetectionState.MONITORING
        else:
            self.state = DetectionState.IDLE

    def set_baseline_ready(self, ready: bool) -> None:
        self._baseline_ready = ready
        if not ready:
            self._reset_streaks()

    def _reset_streaks(self) -> None:
        self._possible_streak = 0
        self._confirm_streak = 0
        self._calm_streak = 0
        self._event_latched = False

    def _iso(self, ts: float) -> str:
        return (
            datetime.fromtimestamp(ts, tz=timezone.utc)
            .astimezone()
            .isoformat(timespec="milliseconds")
        )

    def evaluate(self, metrics: SignalMetrics) -> DetectionResult:
        prev = self.state
        ts = metrics.timestamp
        iso = self._iso(ts)

        if self._calibrating:
            self.state = DetectionState.CALIBRATING
            label = "Calibrating baseline"
            detail = (
                "Collecting experimental reference RSSI samples. "
                "Does not prove the room is empty."
            )
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=0.0,
                quality=metrics.quality_score,
                label=label,
                detail=detail,
                new_event=False,
                event_severity=None,
                traffic_suppressed=False,
                bssid_roamed=metrics.bssid_changed,
            )

        if not self._active:
            self.state = DetectionState.IDLE
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=0.0,
                quality=metrics.quality_score,
                label="Monitoring paused",
                detail="Press Start Monitoring to begin RSSI analysis.",
                new_event=False,
                event_severity=None,
                traffic_suppressed=False,
                bssid_roamed=metrics.bssid_changed,
            )

        # Missing or invalid RSSI -> SENSOR_UNAVAILABLE (never trigger movement alarm)
        if metrics.raw_rssi_dbm is None or metrics.quality_score <= 0.0:
            self.state = DetectionState.SENSOR_UNAVAILABLE
            self._reset_streaks()
            new_unavail = (
                prev != DetectionState.SENSOR_UNAVAILABLE
                and (ts - self._last_unavailable_ts) > 5.0
            )
            if new_unavail:
                self._last_unavailable_ts = ts
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=0.0,
                quality=0.0,
                label="Sensor unavailable",
                detail=metrics.reason,
                new_event=new_unavail,
                event_severity="unavailable" if new_unavail else None,
                traffic_suppressed=False,
                bssid_roamed=False,
            )

        # BSSID roaming guard
        if metrics.bssid_changed:
            self._reset_streaks()
            self.state = DetectionState.MONITORING
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=0.0,
                quality=metrics.quality_score,
                label="AP roam detected (suppressed)",
                detail="Access-point BSSID changed; movement scoring suppressed briefly.",
                new_event=False,
                event_severity=None,
                traffic_suppressed=False,
                bssid_roamed=True,
            )

        # Require baseline before raising confirmed detections
        if not self._baseline_ready or metrics.baseline_mean_dbm is None:
            self.state = DetectionState.MONITORING
            self._reset_streaks()
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=metrics.confidence_score,
                quality=metrics.quality_score,
                label="Monitoring (no baseline)",
                detail="Calibrate a reference baseline before enabling anomaly detection.",
                new_event=False,
                event_severity=None,
                traffic_suppressed=metrics.traffic_burst,
                bssid_roamed=False,
            )

        # Quality gate
        if metrics.quality_score < self.cfg.min_quality:
            self._possible_streak = 0
            self._confirm_streak = 0
            self.state = DetectionState.MONITORING
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=metrics.confidence_score,
                quality=metrics.quality_score,
                label="Low measurement quality",
                detail=f"Quality {metrics.quality_score:.2f} below gate {self.cfg.min_quality:.2f}.",
                new_event=False,
                event_severity=None,
                traffic_suppressed=metrics.traffic_burst,
                bssid_roamed=False,
            )

        # Evaluate conservative evidence criteria
        possible_evidence = (
            metrics.confidence_score >= self.cfg.score_possible
            and (
                metrics.deviation_dbm >= self.cfg.deviation_possible_db
                or metrics.z_score >= self.cfg.zscore_possible
                or metrics.variability_ratio >= self.cfg.variability_ratio_possible
            )
        )

        confirm_evidence = (
            not metrics.traffic_burst
            and metrics.confidence_score >= self.cfg.score_confirm
            and metrics.deviation_dbm >= self.cfg.deviation_confirm_db
            and metrics.z_score >= self.cfg.zscore_confirm
        )

        if possible_evidence:
            self._possible_streak += 1
            self._calm_streak = 0
        else:
            self._possible_streak = max(0, self._possible_streak - 1)

        if confirm_evidence:
            self._confirm_streak += 1
            self._calm_streak = 0
        else:
            self._confirm_streak = 0

        if metrics.confidence_score <= self.cfg.release_score:
            self._calm_streak += 1
        else:
            self._calm_streak = 0

        # Release latch once environment settles back to baseline
        if self._calm_streak >= self.cfg.release_samples:
            self._event_latched = False
            self.state = DetectionState.MONITORING
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=metrics.confidence_score,
                quality=metrics.quality_score,
                label="Stable signal monitoring",
                detail=metrics.reason,
                new_event=False,
                event_severity=None,
                traffic_suppressed=metrics.traffic_burst,
                bssid_roamed=False,
            )

        new_event = False
        event_severity: str | None = None

        # Promote to DETECTION_CONFIRMED (experimental)
        if self._confirm_streak >= self.cfg.confirm_samples:
            self.state = DetectionState.DETECTION_CONFIRMED
            cooldown_ok = (ts - self._last_confirmed_ts) >= self.cfg.event_cooldown_seconds
            if not self._event_latched and cooldown_ok:
                self._event_latched = True
                self._last_confirmed_ts = ts
                new_event = True
                event_severity = "confirmed"
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=metrics.confidence_score,
                quality=metrics.quality_score,
                label="Experimental signal change confirmed",
                detail=(
                    f"Sustained RSSI change ({metrics.reason}). "
                    "Verify physically; RSSI cannot prove human presence."
                ),
                new_event=new_event,
                event_severity=event_severity,
                traffic_suppressed=False,
                bssid_roamed=False,
            )

        # Promote to POSSIBLE_ACTIVITY
        if self._possible_streak >= self.cfg.possible_confirm_samples:
            if self.state != DetectionState.DETECTION_CONFIRMED:
                self.state = DetectionState.POSSIBLE_ACTIVITY
                cooldown_ok = (ts - self._last_possible_ts) >= self.cfg.event_cooldown_seconds
                if prev == DetectionState.MONITORING and cooldown_ok:
                    self._last_possible_ts = ts
                    new_event = True
                    event_severity = "possible"
            label = (
                "Possible signal activity (traffic dampened)"
                if metrics.traffic_burst
                else "Possible signal activity"
            )
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=metrics.confidence_score,
                quality=metrics.quality_score,
                label=label,
                detail=metrics.reason,
                new_event=new_event,
                event_severity=event_severity,
                traffic_suppressed=metrics.traffic_burst,
                bssid_roamed=False,
            )

        # Stay in previous elevated state briefly while hysteresis unwinds
        if self.state in (
            DetectionState.POSSIBLE_ACTIVITY,
            DetectionState.DETECTION_CONFIRMED,
        ):
            return DetectionResult(
                timestamp=ts,
                iso_time=iso,
                state=self.state,
                previous_state=prev,
                confidence=metrics.confidence_score,
                quality=metrics.quality_score,
                label="Monitoring recovery to baseline",
                detail=f"{metrics.reason} (settle {self._calm_streak}/{self.cfg.release_samples})",
                new_event=False,
                event_severity=None,
                traffic_suppressed=metrics.traffic_burst,
                bssid_roamed=False,
            )

        self.state = DetectionState.MONITORING
        label = (
            "Normal monitoring (traffic burst ignored)"
            if metrics.traffic_burst
            else "Normal monitoring"
        )
        return DetectionResult(
            timestamp=ts,
            iso_time=iso,
            state=self.state,
            previous_state=prev,
            confidence=metrics.confidence_score,
            quality=metrics.quality_score,
            label=label,
            detail=metrics.reason,
            new_event=False,
            event_severity=None,
            traffic_suppressed=metrics.traffic_burst,
            bssid_roamed=False,
        )
