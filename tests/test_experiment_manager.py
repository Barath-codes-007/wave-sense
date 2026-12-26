"""Tests for core.experiment_manager."""

from pathlib import Path

from core.experiment_manager import ExperimentManager
from core.models import (
    ConnectionState,
    DetectionResult,
    DetectionState,
    SignalMetrics,
    WifiSample,
)
from services.export_service import export_experiment_bundle


def _pack(ts: float, rssi: int, state: DetectionState):
    s = WifiSample(
        timestamp=ts,
        iso_time="2026-12-26T22:00:00.000+05:30",
        interface_name="Wi-Fi",
        adapter_description="MT7902",
        connection_state=ConnectionState.CONNECTED,
        ssid="TestAP",
        bssid="02:00:00:00:00:01",
        rssi_dbm=rssi,
        signal_percent=66,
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
    m = SignalMetrics(
        timestamp=ts, raw_rssi_dbm=float(rssi), filtered_rssi_dbm=float(rssi),
        ema_fast_dbm=float(rssi), ema_slow_dbm=float(rssi), moving_avg_dbm=float(rssi),
        rolling_std_dbm=0.5, mad_noise_dbm=0.5, baseline_mean_dbm=-69.0,
        deviation_dbm=abs(rssi + 69.0), z_score=abs(rssi + 69.0),
        variability_ratio=1.0, traffic_total_kbps=7.0, traffic_burst=False,
        bssid_changed=False, quality_score=1.0,
        confidence_score=0.8 if state == DetectionState.DETECTION_CONFIRMED else 0.1,
        anomaly_flag=state == DetectionState.DETECTION_CONFIRMED,
        reason="test",
    )
    r = DetectionResult(
        timestamp=ts, iso_time=s.iso_time, state=state,
        previous_state=DetectionState.MONITORING, confidence=m.confidence_score,
        quality=1.0, label="test", detail="test", new_event=False,
        event_severity=None, traffic_suppressed=False, bssid_roamed=False,
    )
    return s, m, r


def test_experiment_metrics_and_bundle_export(tmp_path: Path):
    mgr = ExperimentManager()
    mgr.start("walk-test", "stable_environment")

    # 3 TN, 1 FP
    for i in range(3):
        mgr.record(*_pack(i * 0.5, -69, DetectionState.MONITORING))
    mgr.record(*_pack(1.5, -63, DetectionState.DETECTION_CONFIRMED))

    # 2 TP, 1 FN
    mgr.set_ground_truth("controlled_movement", "walking 2m away")
    mgr.record(*_pack(2.0, -61, DetectionState.DETECTION_CONFIRMED))
    mgr.record(*_pack(2.5, -60, DetectionState.DETECTION_CONFIRMED))
    mgr.record(*_pack(3.0, -69, DetectionState.MONITORING))

    entries = list(mgr.entries)
    summary = mgr.stop_and_summarize()
    assert summary.true_negatives == 3
    assert summary.false_positives == 1
    assert summary.true_positives == 2
    assert summary.false_negatives == 1
    assert abs((summary.precision or 0.0) - (2 / 3)) < 1e-3
    assert abs((summary.recall or 0.0) - (2 / 3)) < 1e-3

    paths = export_experiment_bundle(mgr, summary, entries, tmp_path)
    assert paths["csv"].exists()
    assert paths["json"].exists()
    assert paths["report"].exists()
    assert "Precision" in paths["report"].read_text(encoding="utf-8")
