"""Tests for core.calibration."""

from pathlib import Path

from config import CalibrationConfig
from core.calibration import CalibrationManager
from core.models import ConnectionState, WifiSample


def _sample(ts: float, rssi: int | None) -> WifiSample:
    return WifiSample(
        timestamp=ts,
        iso_time="2026-12-26T22:00:00.000+05:30",
        interface_name="Wi-Fi",
        adapter_description="MT7902",
        connection_state=ConnectionState.CONNECTED if rssi is not None else ConnectionState.DISCONNECTED,
        ssid="TestAP",
        bssid="02:00:00:00:00:01",
        rssi_dbm=rssi,
        signal_percent=66 if rssi is not None else None,
        band="2.4 GHz",
        channel=1,
        radio_type="802.11n",
        rx_rate_mbps=52.0,
        tx_rate_mbps=65.0,
        traffic_rx_kbps=5.0,
        traffic_tx_kbps=2.0,
        neighbor_count=2,
        source="wlanapi",
    )


def test_calibration_save_load_reset(tmp_path: Path):
    bl_path = tmp_path / "baseline.json"
    cfg = CalibrationConfig(duration_seconds=4, min_valid_samples=5)
    cm = CalibrationManager(cfg, storage_path=bl_path)
    cm.start(now=0.0)

    profile = None
    for i in range(10):
        done, p, _msg = cm.add_sample(_sample(i * 0.5, -69 if i % 2 == 0 else -70))
        if done:
            profile = p
            break

    assert profile is not None
    assert profile.stability_label == "STABLE"
    assert -70.0 <= profile.mean_rssi_dbm <= -69.0
    assert "Does not prove the room is empty" in profile.notes
    assert bl_path.exists()

    # Reload
    cm2 = CalibrationManager(cfg, storage_path=bl_path)
    assert cm2.current_baseline is not None
    assert cm2.current_baseline.mean_rssi_dbm == profile.mean_rssi_dbm

    # Reset
    cm2.reset_baseline()
    assert cm2.current_baseline is None
    assert not bl_path.exists()


def test_calibration_fails_with_missing_rssi(tmp_path: Path):
    bl_path = tmp_path / "baseline.json"
    cfg = CalibrationConfig(duration_seconds=3, min_valid_samples=4)
    cm = CalibrationManager(cfg, storage_path=bl_path)
    cm.start(now=0.0)

    done = False
    profile = None
    msg = None
    for i in range(8):
        done, profile, msg = cm.add_sample(_sample(i * 0.5, None))
        if done:
            break

    assert done is True
    assert profile is None
    assert msg is not None and "failed" in msg.lower()
