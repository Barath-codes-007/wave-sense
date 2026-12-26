"""Windows Wi-Fi telemetry collector using documented Native Wifi API (wlanapi.dll).

Uses direct ctypes calls to wlanapi.dll for low-CPU, non-disruptive polling
(no forced WlanScan, no driver changes) with a safe netsh fallback.
Never fabricates RSSI or CSI values.
"""

from __future__ import annotations

import ctypes
import re
import subprocess
import time
from ctypes import wintypes
from datetime import datetime, timezone
from typing import Any

from core.models import ConnectionState, WifiSample

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

# Documented Windows Native Wifi API constants (wlanapi.h)
WLAN_INTF_OPCODE_CURRENT_CONNECTION = 7
WLAN_INTF_OPCODE_CHANNEL_NUMBER = 8
WLAN_INTF_OPCODE_STATISTICS = 0x10000101
WLAN_INTF_OPCODE_RSSI = 0x10000102
DOT11_BSS_TYPE_ANY = 3

INTERFACE_STATE_MAP = {
    0: ConnectionState.UNAVAILABLE,  # wlan_interface_state_not_ready
    1: ConnectionState.CONNECTED,    # wlan_interface_state_connected
    2: ConnectionState.CONNECTED,    # wlan_interface_state_ad_hoc_network_formed
    3: ConnectionState.CONNECTING,   # wlan_interface_state_disconnecting
    4: ConnectionState.DISCONNECTED, # wlan_interface_state_disconnected
    5: ConnectionState.CONNECTING,   # wlan_interface_state_associating
    6: ConnectionState.CONNECTING,   # wlan_interface_state_discovering
    7: ConnectionState.CONNECTING,   # wlan_interface_state_authenticating
}

PHY_TYPE_MAP = {
    1: "802.11fhss",
    2: "802.11dsss",
    3: "IR",
    4: "802.11a",
    5: "802.11b",
    6: "802.11g",
    7: "802.11n",
    8: "802.11ac",
    9: "802.11ad",
    10: "802.11ax",
    11: "802.11be",
}


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", _GUID),
        ("strInterfaceDescription", wintypes.WCHAR * 256),
        ("isState", ctypes.c_int),
    ]


class _WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", wintypes.DWORD),
        ("dwIndex", wintypes.DWORD),
        ("InterfaceInfo", _WLAN_INTERFACE_INFO * 1),
    ]


class _DOT11_SSID(ctypes.Structure):
    _fields_ = [
        ("uSSIDLength", ctypes.c_ulong),
        ("ucSSID", ctypes.c_char * 32),
    ]


class _WLAN_ASSOCIATION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", _DOT11_SSID),
        ("dot11BssType", ctypes.c_int),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11PhyType", ctypes.c_int),
        ("uDot11PhyIndex", ctypes.c_ulong),
        ("wlanSignalQuality", ctypes.c_ulong),
        ("ulRxRate", ctypes.c_ulong),
        ("ulTxRate", ctypes.c_ulong),
    ]


class _WLAN_SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("bSecurityEnabled", wintypes.BOOL),
        ("bOneXEnabled", wintypes.BOOL),
        ("dot11AuthAlgorithm", ctypes.c_int),
        ("dot11CipherAlgorithm", ctypes.c_int),
    ]


class _WLAN_CONNECTION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("isState", ctypes.c_int),
        ("wlanConnectionMode", ctypes.c_int),
        ("strProfileName", wintypes.WCHAR * 256),
        ("wlanAssociationAttributes", _WLAN_ASSOCIATION_ATTRIBUTES),
        ("wlanSecurityAttributes", _WLAN_SECURITY_ATTRIBUTES),
    ]


class _WLAN_RATE_SET(ctypes.Structure):
    _fields_ = [
        ("uRateSetLength", ctypes.c_ulong),
        ("usRateSet", ctypes.c_ushort * 126),
    ]


class _WLAN_BSS_ENTRY(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", _DOT11_SSID),
        ("uPhyId", ctypes.c_ulong),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11BssType", ctypes.c_int),
        ("dot11BssPhyType", ctypes.c_int),
        ("lRssi", ctypes.c_long),
        ("uLinkQuality", ctypes.c_ulong),
        ("bInRegDomain", wintypes.BOOL),
        ("usBeaconPeriod", ctypes.c_ushort),
        ("ullTimestamp", ctypes.c_ulonglong),
        ("ullHostTimestamp", ctypes.c_ulonglong),
        ("usCapabilityInformation", ctypes.c_ushort),
        ("ulChCenterFrequency", ctypes.c_ulong),
        ("wlanRateSet", _WLAN_RATE_SET),
        ("ulIeOffset", ctypes.c_ulong),
        ("ulIeSize", ctypes.c_ulong),
    ]


class _WLAN_BSS_LIST(ctypes.Structure):
    _fields_ = [
        ("dwTotalSize", ctypes.c_ulong),
        ("dwNumberOfItems", ctypes.c_ulong),
        ("wlanBssEntries", _WLAN_BSS_ENTRY * 1),
    ]


def channel_to_band(channel: int | None, freq_khz: int | None = None) -> str | None:
    if freq_khz is not None and freq_khz > 0:
        mhz = freq_khz / 1000.0
        if 2400 <= mhz <= 2500:
            return "2.4 GHz"
        if 5000 <= mhz <= 5925:
            return "5 GHz"
        if 5925 < mhz <= 7125:
            return "6 GHz"
    if channel is None:
        return None
    if 1 <= channel <= 14:
        return "2.4 GHz"
    if 32 <= channel <= 177:
        return "5 GHz"
    return "6 GHz"


def parse_netsh_interfaces(output: str, timestamp: float | None = None) -> WifiSample:
    """Parse `netsh wlan show interfaces` output into a WifiSample."""
    ts = time.time() if timestamp is None else timestamp
    iso_time = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().isoformat(
        timespec="milliseconds"
    )

    def _get(key: str) -> str | None:
        m = re.search(rf"^\s*{re.escape(key)}\s*:\s*(.+?)\s*$", output, re.M | re.I)
        return m.group(1).strip() if m else None

    state_str = (_get("State") or "").lower()
    if "connected" in state_str and "dis" not in state_str:
        conn_state = ConnectionState.CONNECTED
    elif "disconnect" in state_str:
        conn_state = ConnectionState.DISCONNECTED
    elif "associat" in state_str or "authenticat" in state_str:
        conn_state = ConnectionState.CONNECTING
    else:
        conn_state = ConnectionState.UNAVAILABLE

    rssi_raw = _get("Rssi")
    rssi_val: int | None = None
    if rssi_raw is not None:
        m = re.search(r"-?\d+", rssi_raw)
        if m:
            rssi_val = int(m.group(0))

    sig_raw = _get("Signal")
    sig_val: int | None = None
    if sig_raw is not None:
        m = re.search(r"\d+", sig_raw)
        if m:
            sig_val = int(m.group(0))

    ch_raw = _get("Channel")
    ch_val = int(m.group(0)) if ch_raw and (m := re.search(r"\d+", ch_raw)) else None

    def _float(key: str) -> float | None:
        raw = _get(key)
        if raw and (m := re.search(r"\d+(?:\.\d+)?", raw)):
            return float(m.group(0))
        return None

    return WifiSample(
        timestamp=ts,
        iso_time=iso_time,
        interface_name=_get("Name") or "Wi-Fi",
        adapter_description=_get("Description") or "Unknown Wi-Fi Adapter",
        connection_state=conn_state,
        ssid=_get("SSID"),
        bssid=_get("AP BSSID") or _get("BSSID"),
        rssi_dbm=rssi_val,
        signal_percent=sig_val,
        band=_get("Band") or channel_to_band(ch_val),
        channel=ch_val,
        radio_type=_get("Radio type"),
        rx_rate_mbps=_float("Receive rate (Mbps)"),
        tx_rate_mbps=_float("Transmit rate (Mbps)"),
        traffic_rx_kbps=0.0,
        traffic_tx_kbps=0.0,
        neighbor_count=None,
        source="netsh",
        csi_available=False,
        error=None if conn_state == ConnectionState.CONNECTED else "Wi-Fi not connected",
    )


def _extract_bss_load_util_pct(ie_bytes: bytes) -> float | None:
    """Parse 802.11 Information Element 11 (BSS Load) if present."""
    pos = 0
    total = len(ie_bytes)
    while pos + 2 <= total:
        eid = ie_bytes[pos]
        elen = ie_bytes[pos + 1]
        if pos + 2 + elen > total:
            break
        if eid == 11 and elen == 5:
            util_raw = ie_bytes[pos + 4]
            return round((util_raw * 100.0) / 255.0, 1)
        pos += 2 + elen
    return None


class WifiCollector:
    """Collects genuine Windows Wi-Fi measurements without disrupting connectivity."""

    def __init__(
        self,
        preferred_interface: str = "Wi-Fi",
        bss_refresh_every_n: int = 4,
        use_netsh_fallback: bool = True,
    ) -> None:
        self.preferred_interface = preferred_interface
        self.bss_refresh_every_n = max(1, bss_refresh_every_n)
        self.use_netsh_fallback = use_netsh_fallback

        self._wlanapi: ctypes.WinDLL | None = None
        self._handle = wintypes.HANDLE()
        self._handle_open = False
        self._poll_count = 0

        self._last_neighbor_count: int | None = None
        self._last_bss_load_pct: float | None = None
        self._last_freq_khz: int | None = None

        self._prev_net_time: float | None = None
        self._prev_bytes_recv: int | None = None
        self._prev_bytes_sent: int | None = None

        self._open_handle()

    def _open_handle(self) -> bool:
        if self._handle_open:
            return True
        try:
            self._wlanapi = ctypes.WinDLL("wlanapi.dll")
            neg = wintypes.DWORD(0)
            handle = wintypes.HANDLE()
            rc = self._wlanapi.WlanOpenHandle(
                wintypes.DWORD(2), None, ctypes.byref(neg), ctypes.byref(handle)
            )
            if rc == 0 and handle:
                self._handle = handle
                self._handle_open = True
                return True
        except (OSError, AttributeError):
            self._wlanapi = None
        self._handle_open = False
        return False

    def close(self) -> None:
        if self._handle_open and self._wlanapi is not None:
            try:
                self._wlanapi.WlanCloseHandle(self._handle, None)
            except Exception:
                pass
        self._handle_open = False

    def _read_traffic_kbps(self, now: float) -> tuple[float, float]:
        if psutil is None:
            return 0.0, 0.0
        try:
            counters = psutil.net_io_counters(pernic=True)
            nic = counters.get(self.preferred_interface)
            if nic is None:
                for name, stats in counters.items():
                    if "wi-fi" in name.lower() or "wlan" in name.lower():
                        nic = stats
                        break
            if nic is None:
                return 0.0, 0.0
            rx_kbps = 0.0
            tx_kbps = 0.0
            if (
                self._prev_net_time is not None
                and self._prev_bytes_recv is not None
                and self._prev_bytes_sent is not None
            ):
                dt = max(now - self._prev_net_time, 1e-3)
                d_rx = max(0, nic.bytes_recv - self._prev_bytes_recv)
                d_tx = max(0, nic.bytes_sent - self._prev_bytes_sent)
                rx_kbps = round((d_rx * 8.0) / 1000.0 / dt, 1)
                tx_kbps = round((d_tx * 8.0) / 1000.0 / dt, 1)
            self._prev_net_time = now
            self._prev_bytes_recv = nic.bytes_recv
            self._prev_bytes_sent = nic.bytes_sent
            return rx_kbps, tx_kbps
        except Exception:
            return 0.0, 0.0

    def _query_raw(self, guid: _GUID, opcode: int) -> tuple[int, ctypes.c_void_p, int]:
        assert self._wlanapi is not None
        size = wintypes.DWORD(0)
        pdata = ctypes.c_void_p()
        vtype = ctypes.c_int(0)
        rc = self._wlanapi.WlanQueryInterface(
            self._handle,
            ctypes.byref(guid),
            wintypes.DWORD(opcode),
            None,
            ctypes.byref(size),
            ctypes.byref(pdata),
            ctypes.byref(vtype),
        )
        return rc, pdata, int(size.value)

    def _refresh_bss_cache(self, guid: _GUID, target_bssid: str | None) -> None:
        """Read cached BSS list (does NOT trigger active scan)."""
        assert self._wlanapi is not None
        pbss = ctypes.POINTER(_WLAN_BSS_LIST)()
        rc = self._wlanapi.WlanGetNetworkBssList(
            self._handle,
            ctypes.byref(guid),
            None,
            DOT11_BSS_TYPE_ANY,
            False,
            None,
            ctypes.byref(pbss),
        )
        if rc != 0 or not pbss:
            return
        try:
            count = int(pbss.contents.dwNumberOfItems)
            self._last_neighbor_count = count
            if count > 0:
                entries = (_WLAN_BSS_ENTRY * count).from_address(
                    ctypes.addressof(pbss.contents.wlanBssEntries)
                )
                bss_load: float | None = None
                freq_khz: int | None = None
                for idx in range(count):
                    e = entries[idx]
                    bssid = ":".join(f"{b:02x}" for b in e.dot11Bssid)
                    if target_bssid and bssid.lower() == target_bssid.lower():
                        freq_khz = int(e.ulChCenterFrequency)
                        if e.ulIeSize > 0 and e.ulIeOffset > 0:
                            ie_bytes = ctypes.string_at(
                                ctypes.addressof(e) + e.ulIeOffset, e.ulIeSize
                            )
                            bss_load = _extract_bss_load_util_pct(ie_bytes)
                        break
                self._last_bss_load_pct = bss_load
                if freq_khz is not None:
                    self._last_freq_khz = freq_khz
        finally:
            self._wlanapi.WlanFreeMemory(pbss)

    def probe_api_capabilities(self) -> dict[str, bool]:
        caps = {
            "wlanapi_available": False,
            "rssi_supported": False,
            "signal_percent_supported": False,
            "bss_list_supported": False,
            "statistics_supported": False,
        }
        if not self._open_handle() or self._wlanapi is None:
            return caps
        caps["wlanapi_available"] = True

        plist = ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST)()
        rc = self._wlanapi.WlanEnumInterfaces(self._handle, None, ctypes.byref(plist))
        if rc != 0 or not plist or plist.contents.dwNumberOfItems == 0:
            if plist:
                self._wlanapi.WlanFreeMemory(plist)
            return caps

        try:
            guid = plist.contents.InterfaceInfo[0].InterfaceGuid
            rc_r, pd_r, sz_r = self._query_raw(guid, WLAN_INTF_OPCODE_RSSI)
            if pd_r:
                caps["rssi_supported"] = rc_r == 0 and sz_r >= 4
                self._wlanapi.WlanFreeMemory(pd_r)

            rc_c, pd_c, sz_c = self._query_raw(
                guid, WLAN_INTF_OPCODE_CURRENT_CONNECTION
            )
            if pd_c:
                caps["signal_percent_supported"] = rc_c == 0 and sz_c >= ctypes.sizeof(
                    _WLAN_CONNECTION_ATTRIBUTES
                )
                self._wlanapi.WlanFreeMemory(pd_c)

            rc_s, pd_s, sz_s = self._query_raw(guid, WLAN_INTF_OPCODE_STATISTICS)
            if pd_s:
                caps["statistics_supported"] = rc_s == 0 and sz_s > 0
                self._wlanapi.WlanFreeMemory(pd_s)

            pbss = ctypes.POINTER(_WLAN_BSS_LIST)()
            rc_b = self._wlanapi.WlanGetNetworkBssList(
                self._handle,
                ctypes.byref(guid),
                None,
                DOT11_BSS_TYPE_ANY,
                False,
                None,
                ctypes.byref(pbss),
            )
            if pbss:
                caps["bss_list_supported"] = rc_b == 0
                self._wlanapi.WlanFreeMemory(pbss)
        finally:
            self._wlanapi.WlanFreeMemory(plist)
        return caps

    def _unavailable_sample(self, ts: float, err: str) -> WifiSample:
        iso_time = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().isoformat(
            timespec="milliseconds"
        )
        return WifiSample(
            timestamp=ts,
            iso_time=iso_time,
            interface_name=self.preferred_interface,
            adapter_description="Unavailable",
            connection_state=ConnectionState.UNAVAILABLE,
            ssid=None,
            bssid=None,
            rssi_dbm=None,
            signal_percent=None,
            band=None,
            channel=None,
            radio_type=None,
            rx_rate_mbps=None,
            tx_rate_mbps=None,
            traffic_rx_kbps=0.0,
            traffic_tx_kbps=0.0,
            neighbor_count=None,
            source="unavailable",
            csi_available=False,
            error=err,
        )

    def _collect_wlanapi(self, ts: float) -> WifiSample | None:
        if not self._open_handle() or self._wlanapi is None:
            return None

        plist = ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST)()
        rc = self._wlanapi.WlanEnumInterfaces(self._handle, None, ctypes.byref(plist))
        if rc != 0 or not plist:
            self.close()  # Reopen cleanly on next poll
            return None

        try:
            count = int(plist.contents.dwNumberOfItems)
            if count == 0:
                return self._unavailable_sample(ts, "No Wi-Fi interfaces found.")

            ifaces = (_WLAN_INTERFACE_INFO * count).from_address(
                ctypes.addressof(plist.contents.InterfaceInfo)
            )
            iface = ifaces[0]
            guid = iface.InterfaceGuid
            adapter_desc = str(iface.strInterfaceDescription).strip()
            conn_state = INTERFACE_STATE_MAP.get(
                int(iface.isState), ConnectionState.UNAVAILABLE
            )

            rx_kbps, tx_kbps = self._read_traffic_kbps(ts)
            iso_time = datetime.fromtimestamp(
                ts, tz=timezone.utc
            ).astimezone().isoformat(timespec="milliseconds")

            if conn_state != ConnectionState.CONNECTED:
                return WifiSample(
                    timestamp=ts,
                    iso_time=iso_time,
                    interface_name=self.preferred_interface,
                    adapter_description=adapter_desc,
                    connection_state=conn_state,
                    ssid=None,
                    bssid=None,
                    rssi_dbm=None,
                    signal_percent=None,
                    band=None,
                    channel=None,
                    radio_type=None,
                    rx_rate_mbps=None,
                    tx_rate_mbps=None,
                    traffic_rx_kbps=rx_kbps,
                    traffic_tx_kbps=tx_kbps,
                    neighbor_count=self._last_neighbor_count,
                    source="wlanapi",
                    csi_available=False,
                    error=f"Interface state: {conn_state.value}",
                )

            # Query current connection attributes
            ssid: str | None = None
            bssid: str | None = None
            signal_pct: int | None = None
            radio_type: str | None = None
            rx_mbps: float | None = None
            tx_mbps: float | None = None
            err: str | None = None

            rc_c, pd_c, sz_c = self._query_raw(
                guid, WLAN_INTF_OPCODE_CURRENT_CONNECTION
            )
            if rc_c == 0 and pd_c and sz_c >= ctypes.sizeof(_WLAN_CONNECTION_ATTRIBUTES):
                ca = ctypes.cast(
                    pd_c, ctypes.POINTER(_WLAN_CONNECTION_ATTRIBUTES)
                ).contents
                aa = ca.wlanAssociationAttributes
                ssid_len = min(int(aa.dot11Ssid.uSSIDLength), 32)
                ssid = (
                    aa.dot11Ssid.ucSSID[:ssid_len].decode("utf-8", errors="ignore")
                    or None
                )
                bssid = ":".join(f"{b:02x}" for b in aa.dot11Bssid)
                signal_pct = int(aa.wlanSignalQuality)
                radio_type = PHY_TYPE_MAP.get(int(aa.dot11PhyType), f"phy-{aa.dot11PhyType}")
                rx_mbps = round(float(aa.ulRxRate) / 1000.0, 1)
                tx_mbps = round(float(aa.ulTxRate) / 1000.0, 1)
            if pd_c:
                self._wlanapi.WlanFreeMemory(pd_c)

            # Query RSSI directly (integer dBm)
            rssi_dbm: int | None = None
            rc_r, pd_r, sz_r = self._query_raw(guid, WLAN_INTF_OPCODE_RSSI)
            if rc_r == 0 and pd_r and sz_r >= 4:
                raw_val = int(ctypes.cast(pd_r, ctypes.POINTER(ctypes.c_long)).contents.value)
                if -110 <= raw_val <= -10:
                    rssi_dbm = raw_val
                else:
                    err = f"Out-of-range RSSI reported: {raw_val}"
            else:
                err = f"RSSI query returned rc={rc_r}"
            if pd_r:
                self._wlanapi.WlanFreeMemory(pd_r)

            # Query active channel
            channel: int | None = None
            rc_ch, pd_ch, sz_ch = self._query_raw(guid, WLAN_INTF_OPCODE_CHANNEL_NUMBER)
            if rc_ch == 0 and pd_ch and sz_ch >= 4:
                ch_val = int(ctypes.cast(pd_ch, ctypes.POINTER(ctypes.c_ulong)).contents.value)
                if ch_val > 0:
                    channel = ch_val
            if pd_ch:
                self._wlanapi.WlanFreeMemory(pd_ch)

            # Periodically read cached BSS list (zero disruption)
            if self._poll_count % self.bss_refresh_every_n == 0:
                self._refresh_bss_cache(guid, bssid)
            self._poll_count += 1

            return WifiSample(
                timestamp=ts,
                iso_time=iso_time,
                interface_name=self.preferred_interface,
                adapter_description=adapter_desc,
                connection_state=conn_state,
                ssid=ssid,
                bssid=bssid,
                rssi_dbm=rssi_dbm,
                signal_percent=signal_pct,
                band=channel_to_band(channel, self._last_freq_khz),
                channel=channel,
                radio_type=radio_type,
                rx_rate_mbps=rx_mbps,
                tx_rate_mbps=tx_mbps,
                traffic_rx_kbps=rx_kbps,
                traffic_tx_kbps=tx_kbps,
                neighbor_count=self._last_neighbor_count,
                source="wlanapi",
                csi_available=False,
                bss_load_util_pct=self._last_bss_load_pct,
                error=err,
            )
        finally:
            self._wlanapi.WlanFreeMemory(plist)

    def _collect_netsh(self, ts: float) -> WifiSample:
        try:
            proc = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                timeout=3.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            sample = parse_netsh_interfaces(proc.stdout or "", timestamp=ts)
            rx_kbps, tx_kbps = self._read_traffic_kbps(ts)
            return WifiSample(
                **{
                    **sample.to_dict(),
                    "connection_state": sample.connection_state,
                    "traffic_rx_kbps": rx_kbps,
                    "traffic_tx_kbps": tx_kbps,
                }
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return self._unavailable_sample(ts, f"netsh fallback failed: {exc}")

    def collect(self, now: float | None = None) -> WifiSample:
        """Collect one real Wi-Fi sample without ever inventing measurements."""
        ts = time.time() if now is None else now
        sample = self._collect_wlanapi(ts)
        if sample is not None:
            return sample
        if self.use_netsh_fallback:
            return self._collect_netsh(ts)
        return self._unavailable_sample(ts, "wlanapi.dll unavailable and fallback disabled.")

    def __enter__(self) -> "WifiCollector":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
