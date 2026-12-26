"""Tests for core.movement_detector."""

from core.models import DetectionState, SignalMetrics
from core.movement_detector import MovementDetector


def _metrics(
    ts: float,
    *,
    rssi: float | None = -69.0,
    baseline: float | None = -69.0,
    deviation: float = 0.0,
    z: float = 0.0,
    var_ratio: float = 1.0,
    quality: float = 1.0,
    confidence: float = 0.05,
    traffic_burst: bool = False,
    bssid_changed: bool = False,
) -> SignalMetrics:
    return SignalMetrics(
        timestamp=ts,
        raw_rssi_dbm=rssi,
        filtered_rssi_dbm=rssi,
        ema_fast_dbm=rssi,
        ema_slow_dbm=rssi,
        moving_avg_dbm=rssi,
        rolling_std_dbm=0.8,
        mad_noise_dbm=0.8,
        baseline_mean_dbm=baseline,
        deviation_dbm=deviation,
        z_score=z,
        variability_ratio=var_ratio,
        traffic_total_kbps=5000.0 if traffic_burst else 10.0,
        traffic_burst=traffic_burst,
        bssid_changed=bssid_changed,
        quality_score=quality,
        confidence_score=confidence,
        anomaly_flag=confidence >= 0.42,
        reason="test",
    )


def test_idle_and_calibrating_states():
    det = MovementDetector()
    r = det.evaluate(_metrics(1.0))
    assert r.state == DetectionState.IDLE
    assert r.new_event is False

    det.set_calibrating(True)
    r = det.evaluate(_metrics(2.0))
    assert r.state == DetectionState.CALIBRATING


def test_sensor_unavailable_never_triggers_movement():
    det = MovementDetector()
    det.set_monitoring(True)
    det.set_baseline_ready(True)
    r = det.evaluate(_metrics(1.0, rssi=None, quality=0.0, confidence=0.0))
    assert r.state == DetectionState.SENSOR_UNAVAILABLE
    assert r.event_severity != "confirmed"
    assert r.event_severity != "possible"


def test_confirmed_detection_requires_persistence_and_latches():
    det = MovementDetector()
    det.set_monitoring(True)
    det.set_baseline_ready(True)

    # Single spike should NOT confirm
    r1 = det.evaluate(_metrics(10.0, deviation=5.5, z=4.0, confidence=0.85))
    assert r1.state != DetectionState.DETECTION_CONFIRMED

    # Sustained spikes confirm ONCE
    new_confirmed_events = 0
    for i in range(1, 8):
        ri = det.evaluate(_metrics(10.0 + i * 0.5, deviation=5.5, z=4.0, confidence=0.85))
        if ri.new_event and ri.event_severity == "confirmed":
            new_confirmed_events += 1
    assert det.state == DetectionState.DETECTION_CONFIRMED
    assert new_confirmed_events == 1

    # Return to calm releases latch
    for i in range(10):
        ri = det.evaluate(_metrics(20.0 + i * 0.5, deviation=0.2, z=0.2, confidence=0.05))
    assert ri.state == DetectionState.MONITORING


def test_traffic_burst_cannot_confirm_movement():
    det = MovementDetector()
    det.set_monitoring(True)
    det.set_baseline_ready(True)
    for i in range(8):
        r = det.evaluate(
            _metrics(
                10.0 + i * 0.5,
                deviation=6.0,
                z=4.2,
                confidence=0.80,
                traffic_burst=True,
            )
        )
        assert r.state != DetectionState.DETECTION_CONFIRMED


def test_no_baseline_prevents_confirmation():
    det = MovementDetector()
    det.set_monitoring(True)
    det.set_baseline_ready(False)
    for i in range(6):
        r = det.evaluate(
            _metrics(i * 0.5, baseline=None, deviation=7.0, z=5.0, confidence=0.9)
        )
        assert r.state == DetectionState.MONITORING
        assert r.new_event is False
