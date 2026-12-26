"""Shared data models for WAVE SENSE."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class DetectionState(str, Enum):
    IDLE = "IDLE"
    CALIBRATING = "CALIBRATING"
    MONITORING = "MONITORING"
    POSSIBLE_ACTIVITY = "POSSIBLE_ACTIVITY"
    DETECTION_CONFIRMED = "DETECTION_CONFIRMED"
    SENSOR_UNAVAILABLE = "SENSOR_UNAVAILABLE"


class ConnectionState(str, Enum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class WifiSample:
    """Single real measurement collected from the Windows Wi-Fi subsystem."""

    timestamp: float
    iso_time: str
    interface_name: str
    adapter_description: str
    connection_state: ConnectionState
    ssid: str | None
    bssid: str | None
    rssi_dbm: int | None
    signal_percent: int | None
    band: str | None
    channel: int | None
    radio_type: str | None
    rx_rate_mbps: float | None
    tx_rate_mbps: float | None
    traffic_rx_kbps: float
    traffic_tx_kbps: float
    neighbor_count: int | None
    source: str  # "wlanapi" | "netsh" | "unavailable"
    csi_available: bool = False
    bss_load_util_pct: float | None = None
    error: str | None = None

    @property
    def is_valid_rssi(self) -> bool:
        return (
            self.connection_state == ConnectionState.CONNECTED
            and self.rssi_dbm is not None
            and -110 <= self.rssi_dbm <= -10
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["connection_state"] = self.connection_state.value
        return data


@dataclass(frozen=True)
class BaselineProfile:
    """Saved experimental signal reference baseline."""

    created_at: str
    duration_seconds: float
    sample_count: int
    valid_count: int
    mean_rssi_dbm: float
    median_rssi_dbm: float
    std_rssi_dbm: float
    mad_sigma_dbm: float
    min_rssi_dbm: float
    max_rssi_dbm: float
    mean_signal_pct: float | None
    mean_traffic_kbps: float
    ssid: str | None
    bssid: str | None
    channel: int | None
    band: str | None
    stability_label: str  # "STABLE" | "MODERATE_VARIABILITY" | "HIGH_VARIABILITY"
    notes: str = (
        "Experimental RSSI reference baseline collected during calibration. "
        "Does not prove the room is empty."
    )

    @property
    def effective_sigma(self) -> float:
        return max(self.std_rssi_dbm, self.mad_sigma_dbm)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BaselineProfile":
        return cls(
            created_at=str(data["created_at"]),
            duration_seconds=float(data["duration_seconds"]),
            sample_count=int(data["sample_count"]),
            valid_count=int(data["valid_count"]),
            mean_rssi_dbm=float(data["mean_rssi_dbm"]),
            median_rssi_dbm=float(data["median_rssi_dbm"]),
            std_rssi_dbm=float(data["std_rssi_dbm"]),
            mad_sigma_dbm=float(data["mad_sigma_dbm"]),
            min_rssi_dbm=float(data["min_rssi_dbm"]),
            max_rssi_dbm=float(data["max_rssi_dbm"]),
            mean_signal_pct=(
                float(data["mean_signal_pct"])
                if data.get("mean_signal_pct") is not None
                else None
            ),
            mean_traffic_kbps=float(data.get("mean_traffic_kbps", 0.0)),
            ssid=data.get("ssid"),
            bssid=data.get("bssid"),
            channel=int(data["channel"]) if data.get("channel") is not None else None,
            band=data.get("band"),
            stability_label=str(data.get("stability_label", "UNKNOWN")),
            notes=str(
                data.get(
                    "notes",
                    "Experimental RSSI reference baseline. Does not prove the room is empty.",
                )
            ),
        )


@dataclass(frozen=True)
class SignalMetrics:
    """Processed signal statistics derived from a real WifiSample."""

    timestamp: float
    raw_rssi_dbm: float | None
    filtered_rssi_dbm: float | None
    ema_fast_dbm: float | None
    ema_slow_dbm: float | None
    moving_avg_dbm: float | None
    rolling_std_dbm: float
    mad_noise_dbm: float
    baseline_mean_dbm: float | None
    deviation_dbm: float
    z_score: float
    variability_ratio: float
    traffic_total_kbps: float
    traffic_burst: bool
    bssid_changed: bool
    quality_score: float  # 0.0 - 1.0
    confidence_score: float  # 0.0 - 1.0 (experimental signal-change score)
    anomaly_flag: bool
    reason: str


@dataclass(frozen=True)
class DetectionResult:
    """Output of the movement detection state machine for one sample."""

    timestamp: float
    iso_time: str
    state: DetectionState
    previous_state: DetectionState
    confidence: float
    quality: float
    label: str
    detail: str
    new_event: bool
    event_severity: str | None  # None | "possible" | "confirmed" | "unavailable"
    traffic_suppressed: bool
    bssid_roamed: bool


@dataclass(frozen=True)
class HardwareReport:
    """Honest, live-verified Windows & Wi-Fi driver capability report."""

    checked_at: str
    adapter_name: str
    interface_name: str
    driver_provider: str
    driver_version: str
    driver_date: str
    driver_file: str
    inf_name: str
    ihv_dll_path: str
    ihv_exports: list[str]
    wlanapi_available: bool
    rssi_supported: bool
    signal_percent_supported: bool
    bss_list_supported: bool
    statistics_supported: bool
    npcap_installed: bool
    hosted_network_supported: bool
    csi_available: bool
    csi_reason: str
    sensing_mode: str
    recommended_poll_ms: int
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
