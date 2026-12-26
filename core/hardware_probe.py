"""Honest hardware & Windows Wi-Fi capability probe for WAVE SENSE."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from config import HARDWARE_REPORT_PATH
from core.models import HardwareReport


def _run_text(cmd: list[str], timeout: float = 6.0) -> str:
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return (completed.stdout or "") + "\n" + (completed.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


def _parse_field(text: str, label: str) -> str:
    pattern = rf"^\s*{re.escape(label)}\s*:\s*(.+?)\s*$"
    m = re.search(pattern, text, re.MULTILINE | re.IGNORECASE)
    return m.group(1).strip() if m else "Unknown"


def probe_hardware(save_path: Path | None = HARDWARE_REPORT_PATH) -> HardwareReport:
    """Inspect real local Wi-Fi driver capabilities without modifying drivers."""
    drivers_out = _run_text(["netsh", "wlan", "show", "drivers"])
    iface_out = _run_text(["netsh", "wlan", "show", "interfaces"])

    interface_name = _parse_field(drivers_out, "Interface name")
    if interface_name == "Unknown":
        interface_name = _parse_field(iface_out, "Name")
    adapter_name = _parse_field(drivers_out, "Driver")
    if adapter_name == "Unknown":
        adapter_name = _parse_field(iface_out, "Description")
    driver_provider = _parse_field(drivers_out, "Provider")
    driver_version = _parse_field(drivers_out, "Version")
    driver_date = _parse_field(drivers_out, "Date")
    inf_name = _parse_field(drivers_out, "INF file")
    ihv_dll_path = _parse_field(drivers_out, "IHV extensibility DLL path")
    hosted_net = _parse_field(drivers_out, "Hosted network supported").lower() == "yes"

    # Check wlanapi.dll capabilities without importing heavy libs
    wlanapi_available = False
    rssi_supported = False
    signal_pct_supported = False
    bss_list_supported = False
    statistics_supported = False
    try:
        from core.wifi_collector import WifiCollector

        probe = WifiCollector()
        caps = probe.probe_api_capabilities()
        probe.close()
        wlanapi_available = caps["wlanapi_available"]
        rssi_supported = caps["rssi_supported"]
        signal_pct_supported = caps["signal_percent_supported"]
        bss_list_supported = caps["bss_list_supported"]
        statistics_supported = caps["statistics_supported"]
    except Exception:
        pass

    npcap_installed = os.path.exists(r"C:\Windows\System32\Npcap\wpcap.dll")

    # Documented REA static inspection results for MT7902 3.6.2.1434 when present
    is_mt7902 = "MT7902" in adapter_name.upper()
    ihv_exports = []
    driver_file = "mtkwl6ex.sys" if is_mt7902 else "Unknown"
    if is_mt7902 and os.path.exists(r"C:\Windows\system32\mtkihvx.dll"):
        ihv_exports = [
            "Dot11ExtIhvGetVersionInfo",
            "Dot11ExtIhvInitService",
            "DllMain",
        ]

    csi_available = False
    csi_reason = (
        "No documented user-mode CSI (Channel State Information), CIR, "
        "per-subcarrier amplitude/phase, or raw radiotap frame interface is "
        "exposed by the Windows 11 Native Wi-Fi driver stack."
    )
    if is_mt7902:
        csi_reason += (
            " Static inspection of mtkihvx.dll (IhvSample.dll template, 3 exports) "
            "and mtkwl6ex.sys (0 exports) confirmed no CSI/sensing exports; "
            "mtkwl6ex.inf contains no CSI/sensing/radiotap/monitor keywords."
        )

    sensing_mode = (
        "RSSI-ONLY EXPERIMENTAL MODE"
        if rssi_supported
        else "SIGNAL-QUALITY FALLBACK (NO RSSI)"
    )

    limitations = [
        "CSI (subcarrier amplitude & phase) is NOT exposed by the stock Windows MT7902 driver.",
        "RSSI is reported as integer dBm (1 dBm granularity) and is driver-averaged/cached between beacon updates.",
        "Rapid polling (<250 ms) produces repeated cached values; 500 ms (2 Hz) polling is recommended.",
        "An RSSI-only detector measures aggregate signal-level changes and CANNOT reliably distinguish human movement from AP power changes, device orientation, multipath interference, or nearby wireless traffic.",
        "Through-wall human movement detection is NOT guaranteed or proven with single-link integer RSSI.",
        "Hosted network / raw monitor mode / Npcap packet capture are unavailable without changing drivers or installing third-party drivers (not performed).",
        "No person identification, spatial tracking, or covert sensing is supported or implemented.",
    ]

    report = HardwareReport(
        checked_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        adapter_name=adapter_name,
        interface_name=interface_name,
        driver_provider=driver_provider,
        driver_version=driver_version,
        driver_date=driver_date,
        driver_file=driver_file,
        inf_name=inf_name,
        ihv_dll_path=ihv_dll_path,
        ihv_exports=ihv_exports,
        wlanapi_available=wlanapi_available,
        rssi_supported=rssi_supported,
        signal_percent_supported=signal_pct_supported,
        bss_list_supported=bss_list_supported,
        statistics_supported=statistics_supported,
        npcap_installed=npcap_installed,
        hosted_network_supported=hosted_net,
        csi_available=csi_available,
        csi_reason=csi_reason,
        sensing_mode=sensing_mode,
        recommended_poll_ms=500,
        limitations=limitations,
    )

    if save_path is not None:
        try:
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_path.write_text(
                json.dumps(report.to_dict(), indent=2), encoding="utf-8"
            )
        except OSError:
            pass
    return report
