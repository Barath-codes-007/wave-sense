# WAVE SENSE

**Laptop-Based Wi-Fi Movement Sensing & Audio Alert System (Experimental RSSI-Only Mode)**

WAVE SENSE is a lightweight, offline-capable Windows desktop application that collects genuine Wi-Fi telemetry from the built-in wireless adapter using the documented Windows Native Wifi API (`wlanapi.dll`), establishes a statistical reference baseline, filters network traffic bursts and access-point roaming, tracks sustained signal anomalies through a conservative six-state detector, logs telemetry and ground-truth experiments to SQLite/CSV, and triggers configurable audible alerts via Python's built-in `winsound` engine.

> **Scientific Honesty & Scope Disclaimer:** On stock Windows 11 consumer Wi-Fi drivers (such as the verified **MediaTek Wi-Fi 6E MT7902** driver `3.6.2.1434`), **Channel State Information (CSI) is NOT available**. WAVE SENSE therefore operates exclusively in **Experimental RSSI-Only Mode**. It is a statistical signal-change detector — **not** a proven human-presence, people-counting, or through-wall detector — and it never fabricates CSI or synthetic sensor readings.

---

## Table of Contents

- [Project Objectives](#project-objectives)
- [Key Features](#key-features)
- [Technical Architecture](#technical-architecture)
- [Technologies Used](#technologies-used)
- [Hardware Requirements](#hardware-requirements)
- [Installation Instructions](#installation-instructions)
- [Execution Instructions](#execution-instructions)
- [Wi-Fi Sensing Methodology](#wi-fi-sensing-methodology)
- [Hardware Compatibility](#hardware-compatibility)
- [Known Limitations](#known-limitations)
- [Project Folder Structure](#project-folder-structure)
- [Testing](#testing)
- [Screenshots](#screenshots)
- [Author](#author)

---

## Project Objectives

1. **Measure genuine Wi-Fi telemetry** on standard Windows laptops without modifying, replacing, or downgrading working Wi-Fi drivers.
2. **Communicate hardware limits honestly** by verifying adapter and driver capabilities locally and explicitly surfacing when CSI is unavailable.
3. **Reduce false positives** in integer-dBm RSSI streams using median despiking, EMA smoothing, MAD-based noise estimation, traffic-burst dampening, BSSID-roaming suppression, and temporal hysteresis.
4. **Support rigorous validation** through manual ground-truth experiment recording with TP/FP/FN/Precision/Recall/F1 metrics and exportable CSV/JSON/Markdown bundles.
5. **Provide accessible, low-overhead alerts** with customizable audio patterns, cooldown gating, volume control, and a strict rule never to raise a movement alarm on missing or disconnected data.

---

## Key Features

- **Direct Native Wifi Telemetry (`wlanapi.dll`):** Polls RSSI (integer dBm), signal quality %, active channel, band, PHY type, Rx/Tx link rates, and cached neighbor BSS lists via `ctypes`, with automatic fallback to `netsh wlan show interfaces` and zero active `WlanScan` disruption.
- **Conservative Signal Processing Pipeline:** Median despiking, fast/slow exponential moving averages (EMA), rolling standard deviation, Median Absolute Deviation (MAD) noise floor, baseline deviation, robust z-score, variability ratio, and quality scoring.
- **Noise & False-Alarm Suppression:** Dampens heavy Wi-Fi download/upload bursts using per-NIC `psutil` throughput counters and suppresses scoring across AP BSSID roaming events.
- **Six-State Movement Detection Engine:** Tracks `IDLE`, `CALIBRATING`, `MONITORING`, `POSSIBLE_ACTIVITY`, `DETECTION_CONFIRMED`, and `SENSOR_UNAVAILABLE` with persistence thresholds, latching, release hysteresis, and event cooldowns.
- **Baseline Calibration Manager:** Collects a timed reference profile (default 20 s, minimum 16 valid samples), computes mean/median/std dev/MAD/stability rating (`STABLE`, `MODERATE_VARIABILITY`, or `HIGH_VARIABILITY`), and persists it locally.
- **Ground-Truth Experiment Mode:** Records labelled phases (`stable_environment`, `controlled_movement`, `wireless_env_change`, `position_change`) alongside live detector output, calculates TP/FP/FN/TN/Precision/Recall/F1, and exports `samples.csv`, `summary.json`, and `report.md`.
- **Configurable Audio Alert Engine:** Synthesizes click-free in-memory 16-bit mono PCM WAV tones with raised-cosine envelopes via `winsound` (dual-tone confirmed alert, soft possible-activity ping, optional disconnect notice disabled by default, volume/duration/cooldown sliders, and Test Beep button).
- **Real-Time Desktop Console:** Obsidian-navy Tkinter dashboard with KPI cards, live Canvas RSSI oscilloscope (raw dBm dots, fast EMA trace, baseline ±1σ band, threshold rails, event markers), confidence gauge, adapter info card, persistent detection log, hardware report tab, and live threshold/polling controls.
- **Thread-Safe Local Storage & Export:** SQLite WAL database (`telemetry`, `detection_events`, `calibrations`, `alarm_events`, `experiments`, `experiment_entries`) with configurable retention/row caps and one-click CSV export.

---

## Technical Architecture

```text
+------------------------------------------------------------------------+
|                        Windows Wi-Fi Subsystem                         |
|  wlanapi.dll (RSSI, Connection Attrs, Channel, Cached BSS)             |
|  netsh wlan show interfaces (Fallback)   |   psutil (RX/TX kbps)       |
+------------------------------------+-----------------------------------+
                                     |
                                     v
+------------------------------------------------------------------------+
|                   Worker Thread (WaveSenseCollector)                   |
|  1. WifiCollector.collect()              -> WifiSample (immutable)     |
|  2. CalibrationManager.add_sample()      -> BaselineProfile (optional) |
|  3. SignalProcessor.process()            -> SignalMetrics              |
|     (Median, EMA fast/slow, MAD, z-score, traffic & roam guards)       |
|  4. MovementDetector.evaluate()          -> DetectionResult (6 states) |
|  5. ExperimentManager.record()           -> Ground-truth entries       |
+-----------+------------------------------------+-----------------------+
            |                                    |
            v                                    v
+---------------------------+        +-----------------------------------+
|     Services Layer        |        |         UI Thread (Tkinter)       |
| - DatabaseService (WAL)   |        | - EngineSnapshot Queue (non-block)|
| - AlarmService (winsound) |        | - LiveRssiGraph & MetricCards     |
| - ExportService (CSV/MD)  |        | - History, Experiments, Settings  |
+---------------------------+        +-----------------------------------+
```

### Module Responsibilities

| Layer | Module | Responsibility |
| :--- | :--- | :--- |
| Entry & Config | `main.py`, `config.py` | DPI-aware Tkinter launch, typed dataclass configuration, JSON settings persistence |
| Core Models | `core/models.py` | Immutable `WifiSample`, `BaselineProfile`, `SignalMetrics`, `DetectionResult`, `HardwareReport`, and state enums |
| Telemetry | `core/wifi_collector.py`, `core/hardware_probe.py` | Native `wlanapi.dll` `ctypes` client, `netsh` fallback, IE 11 BSS Load parser, adapter capability probe |
| Signal & Detection | `core/signal_processor.py`, `core/movement_detector.py` | Despiking, EMA, MAD noise, z-score, traffic/roam guards, and 6-state hysteresis detector |
| Calibration & QA | `core/calibration.py`, `core/experiment_manager.py` | Reference baseline capture/validation and ground-truth experiment metrics |
| Services | `services/alarm.py`, `services/database.py`, `services/export_service.py` | Async PCM WAV audio alerts, thread-safe SQLite WAL storage with pruning, CSV/JSON/Markdown exports |
| Desktop UI | `ui/styles.py`, `ui/components.py`, `ui/dashboard.py` | Design tokens, custom Canvas widgets, and multi-tab monitoring dashboard |

---

## Technologies Used

- **Language:** Python 3.10+ (tested on Python 3.12.10)
- **Runtime Dependency:** [`psutil`](https://pypi.org/project/psutil/) `>=5.9.0` (per-NIC network throughput counters)
- **Test Framework:** [`pytest`](https://pypi.org/project/pytest/) `>=8.0.0`
- **Python Standard Library:**
  - `tkinter` / `ttk` — desktop dashboard & Canvas oscilloscope
  - `ctypes` — direct Windows Native Wifi API (`wlanapi.dll`) calls
  - `winsound`, `wave`, `struct`, `math`, `io` — click-free in-memory PCM WAV synthesis & playback
  - `sqlite3` — local WAL-mode persistence
  - `threading`, `queue` — non-blocking background collection and audio playback
  - `subprocess`, `re`, `json`, `csv`, `statistics`, `dataclasses`, `pathlib`

No heavy ML frameworks, GPU drivers, packet-capture drivers, or external cloud services are required.

---

## Hardware Requirements

| Requirement | Specification |
| :--- | :--- |
| **Operating System** | Windows 10 or Windows 11 (uses `wlanapi.dll` and `winsound`) |
| **Wi-Fi Adapter** | Built-in or USB Wi-Fi adapter supported by the Windows Native Wifi API |
| **Python** | 3.10 or newer (64-bit recommended) |
| **Memory** | Minimal footprint (well under typical laptop RAM; no GPU required) |
| **Audio Output** | Speakers or headphones (optional, for audible alert playback) |
| **Network Setup** | Active connection to a stationary Wi-Fi access point/router recommended |

---

## Installation Instructions

1. **Clone the repository:**
   ```powershell
   git clone https://github.com/Barath-codes-007/wave-sense.git
   cd wave-sense
   ```

2. **(Optional) Create and activate a virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. **Install dependencies:**
   ```powershell
   python -m pip install -r requirements.txt
   ```

`requirements.txt` installs only `psutil` and `pytest`. All UI, audio, SQLite, and Native Wifi API calls use Python's standard library.

---

## Execution Instructions

### Option A — Windows One-Click Launcher (Recommended)

Double-click **`run.bat`** in the project folder. It automatically:
1. Activates `.venv` or `venv` if present.
2. Verifies Python is available in `PATH`.
3. Checks runtime modules (`psutil`, `tkinter`, `winsound`, `sqlite3`) and installs `requirements.txt` if needed.
4. Launches `main.py` and displays any non-zero exit code.

### Option B — Command Line

```powershell
python main.py
```

### Quick Usage Workflow

1. Connect your laptop to a steady Wi-Fi access point and keep it stationary.
2. Click **Calibrate Baseline** (default: 20 s, minimum 16 valid samples) to establish the statistical reference profile.
3. Observe live integer-dBm RSSI, fast EMA trace, deviation/z-score, and the six-state indicator pill.
4. Configure audio alerts (volume, duration, cooldown, and **Test Beep**) in the **Audio Alert System** panel.
5. Open **Experiments (Ground Truth)** to run controlled trials and generate `samples.csv`, `summary.json`, and `report.md` under `experiments/`.
6. Click **Export CSV** to export SQLite telemetry, events, calibrations, and alarm history.

> **Privacy Note:** Local runtime files (`data/settings.json`, `data/baseline.json`, `data/hardware_report.json`, `data/wave_sense.db`) and exported bundles inside `experiments/` are excluded by `.gitignore` so your SSID, BSSID, and experimental logs stay strictly on your machine.

---

## Wi-Fi Sensing Methodology

1. **Non-Disruptive Polling (500 ms / 2 Hz default):** Queries cached driver RSSI via `WlanQueryInterface(WLAN_INTF_OPCODE_RSSI)` without issuing active scans. Testing showed sub-250 ms polling frequently returns identical cached integer-dBm values.
2. **Pre-Filtering & Noise Estimation:**
   - Rejects disconnected or out-of-range RSSI samples (`< -110 dBm` or `> -10 dBm`) and marks them `SENSOR_UNAVAILABLE`.
   - Applies a sliding median filter (default window `3`) to suppress single-tick spikes.
   - Computes fast EMA (`α = 0.35`), slow EMA (`α = 0.08`), rolling average, rolling population standard deviation, and robust noise via `MAD σ = 1.4826 × median(|xᵢ − median(x)|)`.
3. **Baseline Comparison:** Compares `EMA_fast` against the saved reference baseline using a minimum floor `σ_eff = max(std, mad_sigma, 1.0 dB)` to avoid division-by-zero on flat integer-dBm series:
   - `deviation = |EMA_fast − baseline_mean|`
   - `z_score = deviation / σ_eff`
   - `variability_ratio = max(rolling_std, mad_noise) / σ_eff`
4. **Confound Suppression:**
   - **Traffic Burst Guard:** When `RX + TX ≥ traffic_burst_kbps` (default `2500 kbps`), the experimental confidence score is multiplied by `0.45` and confirmation is blocked.
   - **AP Roaming Guard:** If the active BSSID changes, filters reset and scoring is suppressed for `roam_suppress_samples` (default `4`).
5. **Experimental Signal Score:** Weighted composite (`0.42 × z_norm + 0.36 × dev_norm + 0.22 × var_norm`) scaled by measurement quality. This is **not** a calibrated probability of human presence.
6. **Temporal Consistency State Machine:**
   - `POSSIBLE_ACTIVITY` requires sustained evidence across `possible_confirm_samples` (default `2`).
   - `DETECTION_CONFIRMED` requires non-traffic-burst evidence across `confirm_samples` (default `4`) exceeding deviation, z-score, and score gates.
   - Latches once per event, respects cooldown, and returns to `MONITORING` only after `release_samples` (default `4`) calm readings.
   - Missing or invalid sensor data routes to `SENSOR_UNAVAILABLE` and never triggers a movement alert.

---

## Hardware Compatibility

### Verified Reference Platform

| Component / Capability | Observed Result |
| :--- | :--- |
| **Adapter** | `MediaTek Wi-Fi 6E MT7902 Wireless LAN Card` (`PCI\VEN_14C3&DEV_7902`) |
| **Driver** | `mtkwl6ex.sys` v`3.6.2.1434`, NDIS `6.70`, `mtkihvx.dll` (3 standard exports only) |
| **`wlanapi.dll` RSSI (`0x10000102`)** | Supported (<1 ms latency, integer dBm) |
| **`wlanapi.dll` Connection Attrs (`7`) & Channel (`8`)** | Supported (SSID, BSSID, PHY, Signal %, Rx/Tx Mbps, channel) |
| **`wlanapi.dll` Statistics (`0x10000101`)** | Supported |
| **`WlanGetNetworkBssList` (cached)** | Supported (neighbor APs & Element 11 BSS Load when advertised) |
| **Per-NIC Traffic Counters (`psutil`)** | Supported |
| **Npcap / Monitor Mode / Hosted Network** | Not installed / unsupported on stock driver |
| **CSI (Subcarrier Amplitude/Phase / CIR)** | **Not available** on stock Windows driver |

### General Compatibility

- **Other Windows 10/11 Wi-Fi adapters:** Should run wherever the Windows Native Wifi API (`wlanapi.dll`) exposes RSSI and connection attributes (with `netsh` fallback if `wlanapi.dll` fails). Behavior and RSSI granularity vary by chipset and driver.
- **Linux / macOS:** Not currently supported due to direct Windows `wlanapi.dll` and `winsound` dependencies.
- **True CSI sensing hardware:** Requires dedicated CSI-capable hardware/firmware (for example, ESP32-S3 CSI boards or Intel AX210/5300 under Linux research drivers), which are outside the scope of this stock-laptop RSSI implementation.

---

## Known Limitations

- **No CSI on stock Windows drivers:** Per-subcarrier amplitude/phase and Channel Impulse Response are unavailable; sensing relies solely on single-link integer-dBm RSSI.
- **Coarse granularity & driver caching:** RSSI updates in 1 dBm steps and is averaged/cached between beacon frames.
- **Ambiguous environmental causes:** Aggregate RSSI shifts cannot reliably distinguish human motion from AP transmit-power changes, phone/hotspot power management, laptop lid angle changes, doors, pets, or multipath interference.
- **No through-wall or spatial guarantee:** Single-link RSSI does not guarantee through-wall detection, localization, or person identification.
- **Reference baseline disclaimer:** An "empty-room" calibration establishes only a statistical reference; it does not prove the environment is unoccupied.
- **Windows-only:** Depends on `wlanapi.dll`, `netsh`, and `winsound`.
- **Minor implementation notes:**
  - `LiveRssiGraph` initializes with a fixed `max_points=180` window instead of reading `signal.history_size` (`240`) from `config.py`.
  - `core/hardware_probe.py` reports pre-documented static inspection export names when an `MT7902` adapter and `mtkihvx.dll` are detected rather than parsing PE export tables dynamically at runtime.
  - `WLAN_INTF_OPCODE_STATISTICS` is probed for capability reporting but not decoded into live UI metrics.

---

## Project Folder Structure

```text
wave-sense/
├── main.py                      # DPI-aware desktop entry point
├── config.py                    # Typed settings dataclasses & JSON persistence
├── requirements.txt             # Lightweight dependencies (psutil, pytest)
├── run.bat                      # One-click Windows launcher
├── .gitignore                   # Python, Windows, secrets & local data exclusions
├── README.md                    # Project documentation
├── core/
│   ├── __init__.py
│   ├── models.py                # Shared immutable dataclasses & state enums
│   ├── hardware_probe.py        # Honest Windows/driver capability probe
│   ├── wifi_collector.py        # wlanapi.dll ctypes collector + netsh fallback
│   ├── signal_processor.py      # Median, EMA, MAD noise, z-score & guards
│   ├── movement_detector.py     # 6-state hysteresis & persistence engine
│   ├── calibration.py           # Baseline capture, persistence & stability rating
│   └── experiment_manager.py    # Controlled experiments & TP/FP/FN reports
├── services/
│   ├── __init__.py
│   ├── alarm.py                 # Async winsound WAV synthesizer & cooldown engine
│   ├── database.py              # Thread-safe SQLite WAL storage & pruning
│   └── export_service.py        # CSV, JSON, and Markdown exporters
├── ui/
│   ├── __init__.py
│   ├── styles.py                # Design tokens & ttk styling
│   ├── components.py            # LiveRssiGraph, ConfidenceGauge, MetricCard, StatePill
│   └── dashboard.py             # Multi-tab Tkinter monitoring dashboard
├── tests/
│   ├── __init__.py
│   ├── test_alarm.py
│   ├── test_calibration.py
│   ├── test_database.py
│   ├── test_experiment_manager.py
│   ├── test_movement_detector.py
│   ├── test_signal_processor.py
│   └── test_wifi_collector.py
├── assets/
│   └── .gitkeep
├── data/                        # Runtime settings, baseline & SQLite DB (gitignored)
│   └── .gitkeep
└── experiments/                 # Exported CSV/JSON/MD reports (gitignored)
    └── .gitkeep
```

---

## Testing

Run the automated test suite with:

```powershell
python -m pytest -v
```

The test suite covers WAV synthesis and alarm cooldowns, baseline calibration save/load/reset and failure handling, SQLite round-trip and CSV export, experiment metrics and bundle export, six-state detector hysteresis and suppression rules, signal processing filters (MAD, traffic burst dampening, BSSID roam suppression), and `netsh`/BSS IE parsing (22 unit tests).

---

## Screenshots

No screenshots are currently included in `assets/`. Once captured from a live desktop session, place image files under `assets/` and embed them here.

---

## Author

**Barath Raj** — GitHub: [@Barath-codes-007](https://github.com/Barath-codes-007)
