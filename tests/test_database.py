"""Tests for services.database and services.export_service."""

from pathlib import Path

from core.models import (
    BaselineProfile,
    ConnectionState,
    DetectionResult,
    DetectionState,
    SignalMetrics,
    WifiSample,
)
from services.alarm import AlarmEvent
from services.database import DatabaseService
from services.export_service import export_all_to_csv


def test_database_roundtrip_and_csv_export(tmp_path: Path):
    db_path = tmp_path / "test.db"
    db = DatabaseService(db_path=db_path)
    try:
        sample = WifiSample(
            timestamp=100.0,
            iso_time="2026-12-26T22:00:00.000+05:30",
            interface_name="Wi-Fi",
            adapter_description="MT7902",
            connection_state=ConnectionState.CONNECTED,
            ssid="TestAP",
            bssid="02:00:00:00:00:01",
            rssi_dbm=-69,
            signal_percent=66,
            band="2.4 GHz",
            channel=1,
            radio_type="802.11n",
            rx_rate_mbps=52.0,
            tx_rate_mbps=65.0,
            traffic_rx_kbps=10.0,
            traffic_tx_kbps=5.0,
            neighbor_count=2,
            source="wlanapi",
        )
        metrics = SignalMetrics(
            timestamp=100.0,
            raw_rssi_dbm=-69.0,
            filtered_rssi_dbm=-69.0,
            ema_fast_dbm=-69.0,
            ema_slow_dbm=-69.0,
            moving_avg_dbm=-69.0,
            rolling_std_dbm=0.5,
            mad_noise_dbm=0.4,
            baseline_mean_dbm=-69.0,
            deviation_dbm=0.0,
            z_score=0.0,
            variability_ratio=1.0,
            traffic_total_kbps=15.0,
            traffic_burst=False,
            bssid_changed=False,
            quality_score=1.0,
            confidence_score=0.05,
            anomaly_flag=False,
            reason="ok",
        )
        result = DetectionResult(
            timestamp=100.0,
            iso_time="2026-12-26T22:00:00.000+05:30",
            state=DetectionState.DETECTION_CONFIRMED,
            previous_state=DetectionState.POSSIBLE_ACTIVITY,
            confidence=0.8,
            quality=1.0,
            label="Experimental signal change confirmed",
            detail="test detail",
            new_event=True,
            event_severity="confirmed",
            traffic_suppressed=False,
            bssid_roamed=False,
        )
        cal = BaselineProfile(
            created_at="2026-12-26T22:00:00+05:30",
            duration_seconds=20.0,
            sample_count=40,
            valid_count=40,
            mean_rssi_dbm=-69.0,
            median_rssi_dbm=-69.0,
            std_rssi_dbm=0.5,
            mad_sigma_dbm=0.4,
            min_rssi_dbm=-70.0,
            max_rssi_dbm=-68.0,
            mean_signal_pct=66.0,
            mean_traffic_kbps=12.0,
            ssid="TestAP",
            bssid="02:00:00:00:00:01",
            channel=1,
            band="2.4 GHz",
            stability_label="STABLE",
        )
        alarm = AlarmEvent(100.0, "2026-12-26T22:00:00.000+05:30", "confirmed", True, "beep")

        assert db.record_telemetry(sample, metrics, result) is True
        assert db.record_event(result) is True
        assert db.record_calibration(cal) is True
        assert db.record_alarm(alarm) is True

        assert len(db.fetch_rows("telemetry")) == 1
        assert len(db.fetch_recent_events()) == 1
        assert len(db.fetch_rows("calibrations")) == 1
        assert len(db.fetch_rows("alarm_events")) == 1

        exported = export_all_to_csv(db, tmp_path / "exports")
        assert set(exported.keys()) == {"telemetry", "detection_events", "calibrations", "alarm_events"}
        for p in exported.values():
            assert p.exists()
            assert p.stat().st_size > 20
    finally:
        db.close()
