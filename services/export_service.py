"""CSV and report export helpers for WAVE SENSE."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from config import EXPERIMENTS_DIR
from core.experiment_manager import ExperimentEntry, ExperimentManager, ExperimentSummary
from services.database import DatabaseService


def _write_csv(path: Path, rows: list[dict[str, Any]], fallback_headers: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = list(rows[0].keys()) if rows else fallback_headers
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def export_all_to_csv(
    db: DatabaseService, output_dir: Path | None = None
) -> dict[str, Path]:
    """Export all WAVE SENSE SQLite tables to timestamped CSV files."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = (output_dir or EXPERIMENTS_DIR) / f"export_{stamp}"
    dest.mkdir(parents=True, exist_ok=True)

    tables = {
        "telemetry": [
            "id",
            "timestamp",
            "iso_time",
            "connection_state",
            "rssi_dbm",
            "signal_percent",
            "rx_kbps",
            "tx_kbps",
            "quality",
            "deviation_dbm",
            "z_score",
            "confidence",
            "activity_state",
            "source",
        ],
        "detection_events": [
            "id",
            "timestamp",
            "iso_time",
            "state",
            "severity",
            "confidence",
            "quality",
            "label",
            "detail",
        ],
        "calibrations": [
            "id",
            "created_at",
            "duration_seconds",
            "sample_count",
            "valid_count",
            "mean_rssi_dbm",
            "std_rssi_dbm",
            "mad_sigma_dbm",
            "stability_label",
            "ssid",
            "channel",
            "notes",
        ],
        "alarm_events": [
            "id",
            "timestamp",
            "iso_time",
            "kind",
            "played",
            "message",
        ],
    }

    written: dict[str, Path] = {}
    for table, headers in tables.items():
        rows = db.fetch_table_all(table)
        written[table] = _write_csv(dest / f"{table}.csv", rows, headers)
    return written


def export_experiment_bundle(
    manager: ExperimentManager,
    summary: ExperimentSummary,
    entries: list[ExperimentEntry],
    output_dir: Path | None = None,
) -> dict[str, Path]:
    dest = (output_dir or EXPERIMENTS_DIR) / f"exp_{summary.experiment_id}_{summary.name.replace(' ', '_')}"
    dest.mkdir(parents=True, exist_ok=True)

    rows = [
        {
            "timestamp": e.timestamp,
            "iso_time": e.iso_time,
            "ground_truth": e.ground_truth,
            "rssi_dbm": e.rssi_dbm,
            "signal_percent": e.signal_percent,
            "detector_state": e.detector_state,
            "confidence": e.confidence,
            "traffic_kbps": e.traffic_kbps,
            "note": e.note,
        }
        for e in entries
    ]
    csv_path = _write_csv(
        dest / "samples.csv",
        rows,
        [
            "timestamp",
            "iso_time",
            "ground_truth",
            "rssi_dbm",
            "signal_percent",
            "detector_state",
            "confidence",
            "traffic_kbps",
            "note",
        ],
    )
    json_path = dest / "summary.json"
    json_path.write_text(json.dumps(summary.to_dict(), indent=2), encoding="utf-8")

    md_path = dest / "report.md"
    md_path.write_text(manager.format_markdown_report(summary), encoding="utf-8")

    return {"csv": csv_path, "json": json_path, "report": md_path}
