"""Tests for core.wifi_collector."""

from core.models import ConnectionState
from core.wifi_collector import (
    _extract_bss_load_util_pct,
    channel_to_band,
    parse_netsh_interfaces,
)

SAMPLE_CONNECTED = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : MediaTek Wi-Fi 6E MT7902 Wireless LAN Card
    State                  : connected
    SSID                   : TestAP
    AP BSSID               : 02:00:00:00:00:01
    Band                   : 2.4 GHz
    Channel                : 1
    Radio type             : 802.11n
    Receive rate (Mbps)    : 52
    Transmit rate (Mbps)   : 65
    Signal                 : 66%
    Rssi                   : -69
"""

SAMPLE_DISCONNECTED = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : MediaTek Wi-Fi 6E MT7902 Wireless LAN Card
    State                  : disconnected
"""


def test_parse_connected_netsh():
    s = parse_netsh_interfaces(SAMPLE_CONNECTED, timestamp=1000.0)
    assert s.connection_state == ConnectionState.CONNECTED
    assert s.rssi_dbm == -69
    assert s.signal_percent == 66
    assert s.ssid == "TestAP"
    assert s.bssid == "02:00:00:00:00:01"
    assert s.channel == 1
    assert s.band == "2.4 GHz"
    assert s.rx_rate_mbps == 52.0
    assert s.tx_rate_mbps == 65.0
    assert s.csi_available is False
    assert s.is_valid_rssi is True


def test_parse_disconnected_netsh():
    s = parse_netsh_interfaces(SAMPLE_DISCONNECTED, timestamp=1001.0)
    assert s.connection_state == ConnectionState.DISCONNECTED
    assert s.rssi_dbm is None
    assert s.signal_percent is None
    assert s.is_valid_rssi is False
    assert s.error is not None


def test_parse_missing_rssi_field():
    txt = """
    Name                   : Wi-Fi
    Description            : Test Adapter
    State                  : connected
    SSID                   : HomeNet
    Signal                 : 80%
    """
    s = parse_netsh_interfaces(txt, timestamp=1002.0)
    assert s.connection_state == ConnectionState.CONNECTED
    assert s.rssi_dbm is None
    assert s.is_valid_rssi is False


def test_channel_to_band():
    assert channel_to_band(1) == "2.4 GHz"
    assert channel_to_band(36) == "5 GHz"
    assert channel_to_band(None, 2412000) == "2.4 GHz"
    assert channel_to_band(None, 5180000) == "5 GHz"
    assert channel_to_band(None, 5955000) == "6 GHz"
    assert channel_to_band(None, None) is None


def test_extract_bss_load_ie():
    # Element 0 (SSID, len 4) + Element 11 (BSS Load, len 5, sta=3, util=51 (~20%), cap=0)
    ie = bytes([0, 4, 84, 69, 83, 84, 11, 5, 3, 0, 51, 0, 0])
    assert _extract_bss_load_util_pct(ie) == 20.0
    assert _extract_bss_load_util_pct(bytes([0, 2, 65, 66])) is None
