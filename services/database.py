"""Thread-safe SQLite storage service for WAVE SENSE."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from config import DB_PATH
from core.experiment_manager import ExperimentEntry, ExperimentSummary
from core.models import BaselineProfile, DetectionResult, SignalMetrics, WifiSample
from services.alarm import AlarmEvent


class DatabaseService:
    """Persists telemetry, events, calibrations, alarms, and experiments in SQLite."""

    def __init__(
        self,
        db_path: Path = DB_PATH,
        retention_days: int = 30,
        max_telemetry_rows: int = 250_000,
    ) -> None:
        self.db_path = db_path
        self.retention_days = retention_days
        self.max_telemetry_rows = max_telemetry_rows
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self.last_error: str | None = None
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            try:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                self._conn = sqlite3.connect(
                    str(self.db_path), check_same_thread=False, timeout=10.0
                )
                self._conn.row_factory = sqlite3.Row
                self._conn.execute("PRAGMA journal_mode=WAL;")
                self._conn.execute("PRAGMA synchronous=NORMAL;")
                self._conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS telemetry (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp REAL NOT NULL,
                        iso_time TEXT NOT NULL,
                        connection_state TEXT NOT NULL,
                        rssi_dbm INTEGER,
                        signal_percent INTEGER,
                        rx_kbps REAL,
                        tx_kbps REAL,
                        quality REAL,
                        deviation_dbm REAL,
                        z_score REAL,
                        confidence REAL,
                        activity_state TEXT NOT NULL,
                        source TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry(timestamp);

                    CREATE TABLE IF NOT EXISTS detection_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp REAL NOT NULL,
                        iso_time TEXT NOT NULL,
                        state TEXT NOT NULL,
                        severity TEXT,
                        confidence REAL,
                        quality REAL,
                        label TEXT NOT NULL,
                        detail TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_events_ts ON detection_events(timestamp);

                    CREATE TABLE IF NOT EXISTS calibrations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        duration_seconds REAL,
                        sample_count INTEGER,
                        valid_count INTEGER,
                        mean_rssi_dbm REAL,
                        std_rssi_dbm REAL,
                        mad_sigma_dbm REAL,
                        stability_label TEXT,
                        ssid TEXT,
                        channel INTEGER,
                        notes TEXT
                    );

                    CREATE TABLE IF NOT EXISTS alarm_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp REAL NOT NULL,
                        iso_time TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        played INTEGER NOT NULL,
                        message TEXT
                    );

                    CREATE TABLE IF NOT EXISTS experiments (
                        experiment_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        started_at TEXT NOT NULL,
                        ended_at TEXT NOT NULL,
                        summary_json TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS experiment_entries (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        experiment_id TEXT NOT NULL,
                        timestamp REAL NOT NULL,
                        iso_time TEXT NOT NULL,
                        ground_truth TEXT NOT NULL,
                        rssi_dbm INTEGER,
                        signal_percent INTEGER,
                        detector_state TEXT NOT NULL,
                        confidence REAL,
                        traffic_kbps REAL,
                        note TEXT
                    );
                    """
                )
                self._conn.commit()
                self.prune_old_records()
            except sqlite3.Error as exc:
                self.last_error = str(exc)
                self._conn = None

    def record_telemetry(
        self, sample: WifiSample, metrics: SignalMetrics, result: DetectionResult
    ) -> bool:
        if self._conn is None:
            return False
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO telemetry (
                        timestamp, iso_time, connection_state, rssi_dbm, signal_percent,
                        rx_kbps, tx_kbps, quality, deviation_dbm, z_score,
                        confidence, activity_state, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sample.timestamp,
                        sample.iso_time,
                        sample.connection_state.value,
                        sample.rssi_dbm,
                        sample.signal_percent,
                        sample.traffic_rx_kbps,
                        sample.traffic_tx_kbps,
                        metrics.quality_score,
                        metrics.deviation_dbm,
                        metrics.z_score,
                        metrics.confidence_score,
                        result.state.value,
                        sample.source,
                    ),
                )
                self._conn.commit()
                return True
            except sqlite3.Error as exc:
                self.last_error = str(exc)
                return False

    def record_event(self, result: DetectionResult) -> bool:
        if self._conn is None:
            return False
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO detection_events (
                        timestamp, iso_time, state, severity, confidence, quality, label, detail
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.timestamp,
                        result.iso_time,
                        result.state.value,
                        result.event_severity,
                        result.confidence,
                        result.quality,
                        result.label,
                        result.detail,
                    ),
                )
                self._conn.commit()
                return True
            except sqlite3.Error as exc:
                self.last_error = str(exc)
                return False

    def record_calibration(self, profile: BaselineProfile) -> bool:
        if self._conn is None:
            return False
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO calibrations (
                        created_at, duration_seconds, sample_count, valid_count,
                        mean_rssi_dbm, std_rssi_dbm, mad_sigma_dbm,
                        stability_label, ssid, channel, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile.created_at,
                        profile.duration_seconds,
                        profile.sample_count,
                        profile.valid_count,
                        profile.mean_rssi_dbm,
                        profile.std_rssi_dbm,
                        profile.mad_sigma_dbm,
                        profile.stability_label,
                        profile.ssid,
                        profile.channel,
                        profile.notes,
                    ),
                )
                self._conn.commit()
                return True
            except sqlite3.Error as exc:
                self.last_error = str(exc)
                return False

    def record_alarm(self, event: AlarmEvent) -> bool:
        if self._conn is None:
            return False
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO alarm_events (timestamp, iso_time, kind, played, message)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        event.timestamp,
                        event.iso_time,
                        event.kind,
                        1 if event.played else 0,
                        event.message,
                    ),
                )
                self._conn.commit()
                return True
            except sqlite3.Error as exc:
                self.last_error = str(exc)
                return False

    def save_experiment(
        self, summary: ExperimentSummary, entries: list[ExperimentEntry]
    ) -> bool:
        if self._conn is None:
            return False
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO experiments (
                        experiment_id, name, started_at, ended_at, summary_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        summary.experiment_id,
                        summary.name,
                        summary.started_at,
                        summary.ended_at,
                        json.dumps(summary.to_dict()),
                    ),
                )
                self._conn.executemany(
                    """
                    INSERT INTO experiment_entries (
                        experiment_id, timestamp, iso_time, ground_truth, rssi_dbm,
                        signal_percent, detector_state, confidence, traffic_kbps, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            summary.experiment_id,
                            e.timestamp,
                            e.iso_time,
                            e.ground_truth,
                            e.rssi_dbm,
                            e.signal_percent,
                            e.detector_state,
                            e.confidence,
                            e.traffic_kbps,
                            e.note,
                        )
                        for e in entries
                    ],
                )
                self._conn.commit()
                return True
            except sqlite3.Error as exc:
                self.last_error = str(exc)
                return False

    def fetch_rows(self, table: str, limit: int = 500) -> list[dict[str, Any]]:
        allowed = {
            "telemetry",
            "detection_events",
            "calibrations",
            "alarm_events",
            "experiments",
            "experiment_entries",
        }
        if self._conn is None or table not in allowed:
            return []
        with self._lock:
            try:
                order_col = "id" if table != "experiments" else "ended_at"
                cur = self._conn.execute(
                    f"SELECT * FROM {table} ORDER BY {order_col} DESC LIMIT ?",
                    (int(limit),),
                )
                return [dict(r) for r in cur.fetchall()]
            except sqlite3.Error as exc:
                self.last_error = str(exc)
                return []

    def fetch_recent_events(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.fetch_rows("detection_events", limit=limit)

    def fetch_table_all(self, table: str) -> list[dict[str, Any]]:
        allowed = {
            "telemetry",
            "detection_events",
            "calibrations",
            "alarm_events",
            "experiments",
            "experiment_entries",
        }
        if self._conn is None or table not in allowed:
            return []
        with self._lock:
            try:
                cur = self._conn.execute(f"SELECT * FROM {table}")
                return [dict(r) for r in cur.fetchall()]
            except sqlite3.Error as exc:
                self.last_error = str(exc)
                return []

    def prune_old_records(self) -> None:
        if self._conn is None:
            return
        cutoff = time.time() - max(1, self.retention_days) * 86400.0
        with self._lock:
            try:
                self._conn.execute("DELETE FROM telemetry WHERE timestamp < ?", (cutoff,))
                self._conn.execute(
                    "DELETE FROM detection_events WHERE timestamp < ?", (cutoff,)
                )
                self._conn.execute(
                    "DELETE FROM alarm_events WHERE timestamp < ?", (cutoff,)
                )
                # Cap total telemetry rows
                cur = self._conn.execute("SELECT COUNT(*) FROM telemetry")
                count = int(cur.fetchone()[0])
                if count > self.max_telemetry_rows:
                    excess = count - self.max_telemetry_rows
                    self._conn.execute(
                        "DELETE FROM telemetry WHERE id IN (SELECT id FROM telemetry ORDER BY id ASC LIMIT ?)",
                        (excess,),
                    )
                self._conn.commit()
            except sqlite3.Error as exc:
                self.last_error = str(exc)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
