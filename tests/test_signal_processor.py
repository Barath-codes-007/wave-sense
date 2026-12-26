"""Tests for core.signal_processor."""

from core.models import BaselineProfile, ConnectionState, WifiSample
from core.signal_processor import SignalProcessor, compute_mad_sigma


def _make_sample(
    ts: float,
    rssi: int | None,
    *,
    conn: ConnectionState = ConnectionState.CONNECTED,
    bssid: str = "02:00:00:00:00:01",
    rx_kbps: float = 5.0,
    tx_kbps: float = 2.0,
) -> WifiSample:
    return WifiSample(
        timestamp=ts,
        iso_time="2026-12-26T22:00:00.000+05:30",
        interface_name="Wi-Fi",
        adapter_description="MT7902",
        connection_state=conn,
        ssid="TestAP",
        bssid=bssid,
        rssi_dbm=rssi,
        signal_percent=66 if rssi is not None else None,
        band="2.4 GHz",
        channel=1,
        radio_type="802.11n",
        rx_rate_mbps=52.0,
        tx_rate_mbps=65.0,
        traffic_rx_kbps=rx_kbps,
        traffic_tx_kbps=tx_kbps,
        neighbor_count=2,
        source="wlanapi",
        csi_available=False,
    )


def _baseline(mean: float = -69.0, std: float = 0.8) -> BaselineProfile:
    return BaselineProfile(
        created_at="2026-12-26T21:55:00+05:30",
        duration_seconds=20.0,
        sample_count=40,
        valid_count=40,
        mean_rssi_dbm=mean,
        median_rssi_dbm=mean,
        std_rssi_dbm=std,
        mad_sigma_dbm=std,
        min_rssi_dbm=mean - 1.0,
        max_rssi_dbm=mean + 1.0,
        mean_signal_pct=66.0,
        mean_traffic_kbps=10.0,
        ssid="TestAP",
        bssid="02:00:00:00:00:01",
        channel=1,
        band="2.4 GHz",
        stability_label="STABLE",
    )


def test_compute_mad_sigma():
    assert compute_mad_sigma([-69.0]) == 0.0
    assert compute_mad_sigma([-69.0, -69.0, -69.0, -69.0]) == 0.0
    sigma = compute_mad_sigma([-70.0, -69.0, -68.0, -69.0, -70.0])
    assert sigma > 0.0


def test_missing_rssi_produces_zero_quality():
    proc = SignalProcessor()
    proc.set_baseline(_baseline())
    m = proc.process(_make_sample(1.0, None))
    assert m.quality_score == 0.0
    assert m.confidence_score == 0.0
    assert m.filtered_rssi_dbm is None


def test_stationary_signal_stays_low_confidence():
    proc = SignalProcessor()
    proc.set_baseline(_baseline(-69.0, 0.8))
    for i in range(10):
        m = proc.process(_make_sample(i * 0.5, -69))
    assert m.deviation_dbm < 0.5
    assert m.confidence_score < 0.15
    assert m.anomaly_flag is False


def test_sustained_shift_raises_confidence():
    proc = SignalProcessor()
    proc.set_baseline(_baseline(-69.0, 0.8))
    for i in range(5):
        proc.process(_make_sample(i * 0.5, -69))
    for i in range(5, 16):
        m = proc.process(_make_sample(i * 0.5, -62))
    assert m.deviation_dbm > 4.0
    assert m.z_score > 3.2
    assert m.confidence_score > 0.65
    assert m.anomaly_flag is True


def test_traffic_burst_dampens_confidence():
    proc_clean = SignalProcessor()
    proc_burst = SignalProcessor()
    proc_clean.set_baseline(_baseline(-69.0, 0.8))
    proc_burst.set_baseline(_baseline(-69.0, 0.8))

    for i in range(12):
        mc = proc_clean.process(_make_sample(i * 0.5, -62, rx_kbps=20.0))
        mb = proc_burst.process(_make_sample(i * 0.5, -62, rx_kbps=8000.0))

    assert mb.traffic_burst is True
    assert mb.confidence_score < mc.confidence_score


def test_bssid_roam_suppresses_anomaly():
    proc = SignalProcessor()
    proc.set_baseline(_baseline(-69.0, 0.8))
    for i in range(4):
        proc.process(_make_sample(i * 0.5, -69, bssid="02:00:00:00:00:01"))
    m = proc.process(_make_sample(2.0, -55, bssid="aa:bb:cc:dd:ee:ff"))
    assert m.bssid_changed is True
    assert m.confidence_score < 0.2
    assert m.anomaly_flag is False
