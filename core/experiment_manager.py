"""Controlled experiment manager for WAVE SENSE.

Records manually labelled ground-truth intervals (stable, movement, wireless
change, position change) alongside real detector outputs and computes honest
TP / FP / FN / precision / recall / signal stability metrics.
"""

from __future__ import annotations

import statistics
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from core.models import DetectionResult, DetectionState, SignalMetrics, WifiSample

GROUND_TRUTH_LABELS = (
    "stable_environment",
    "controlled_movement",
    "wireless_env_change",
    "position_change",
)


@dataclass
class ExperimentEntry:
    timestamp: float
    iso_time: str
    ground_truth: str
    rssi_dbm: int | None
    signal_percent: int | None
    detector_state: str
    confidence: float
    traffic_kbps: float
    note: str = ""


@dataclass
class ExperimentSummary:
    experiment_id: str
    name: str
    started_at: str
    ended_at: str
    total_samples: int
    valid_samples: int
    mean_rssi_dbm: float | None
    std_rssi_dbm: float | None
    min_rssi_dbm: float | None
    max_rssi_dbm: float | None
    true_positives: int
    false_positives: int
    false_negatives: int
    true_negatives: int
    precision: float | None
    recall: float | None
    f1_score: float | None
    label_counts: dict[str, int] = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ExperimentManager:
    """Manages controlled real-world validation experiments."""

    def __init__(self) -> None:
        self.active: bool = False
        self.experiment_id: str | None = None
        self.experiment_name: str = ""
        self.started_at: str = ""
        self.current_label: str = "stable_environment"
        self.current_note: str = ""
        self.entries: list[ExperimentEntry] = []

    def start(self, name: str, initial_label: str = "stable_environment") -> str:
        self.experiment_id = uuid.uuid4().hex[:10]
        self.experiment_name = name.strip() or f"exp-{self.experiment_id}"
        self.started_at = (
            datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        )
        self.current_label = (
            initial_label if initial_label in GROUND_TRUTH_LABELS else "stable_environment"
        )
        self.current_note = ""
        self.entries = []
        self.active = True
        return self.experiment_id

    def set_ground_truth(self, label: str, note: str = "") -> None:
        if label in GROUND_TRUTH_LABELS:
            self.current_label = label
        self.current_note = note.strip()

    def record(
        self,
        sample: WifiSample,
        metrics: SignalMetrics,
        result: DetectionResult,
    ) -> ExperimentEntry | None:
        if not self.active:
            return None
        entry = ExperimentEntry(
            timestamp=sample.timestamp,
            iso_time=sample.iso_time,
            ground_truth=self.current_label,
            rssi_dbm=sample.rssi_dbm,
            signal_percent=sample.signal_percent,
            detector_state=result.state.value,
            confidence=metrics.confidence_score,
            traffic_kbps=metrics.traffic_total_kbps,
            note=self.current_note,
        )
        self.entries.append(entry)
        return entry

    def stop_and_summarize(self) -> ExperimentSummary:
        self.active = False
        ended_at = (
            datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        )
        exp_id = self.experiment_id or uuid.uuid4().hex[:10]
        name = self.experiment_name or f"exp-{exp_id}"

        rssi_vals = [float(e.rssi_dbm) for e in self.entries if e.rssi_dbm is not None]
        tp = fp = fn = tn = 0
        counts: dict[str, int] = {}

        for e in self.entries:
            counts[e.ground_truth] = counts.get(e.ground_truth, 0) + 1
            if e.detector_state in (
                DetectionState.SENSOR_UNAVAILABLE.value,
                DetectionState.CALIBRATING.value,
                DetectionState.IDLE.value,
            ):
                continue

            actual_movement = e.ground_truth == "controlled_movement"
            predicted_movement = e.detector_state == DetectionState.DETECTION_CONFIRMED.value
            if actual_movement and predicted_movement:
                tp += 1
            elif not actual_movement and predicted_movement:
                fp += 1
            elif actual_movement and not predicted_movement:
                fn += 1
            else:
                tn += 1

        precision = (tp / (tp + fp)) if (tp + fp) > 0 else None
        recall = (tp / (tp + fn)) if (tp + fn) > 0 else None
        f1 = (
            (2 * precision * recall / (precision + recall))
            if precision is not None and recall is not None and (precision + recall) > 0
            else None
        )

        limitations = [
            "Metrics reflect integer-dBm single-link RSSI only (CSI unavailable on stock MT7902 driver).",
            "Ground-truth labels are manually entered; transition timing offsets can affect sample-level FP/FN.",
            "Wireless environment changes and AP transmit-power shifts may still resemble RSSI variations.",
        ]
        if counts.get("controlled_movement", 0) == 0:
            limitations.append(
                "No controlled_movement samples were labelled; recall cannot be evaluated."
            )
        if counts.get("stable_environment", 0) == 0:
            limitations.append(
                "No stable_environment samples were labelled; false-positive baseline is incomplete."
            )

        return ExperimentSummary(
            experiment_id=exp_id,
            name=name,
            started_at=self.started_at or ended_at,
            ended_at=ended_at,
            total_samples=len(self.entries),
            valid_samples=len(rssi_vals),
            mean_rssi_dbm=round(sum(rssi_vals) / len(rssi_vals), 3) if rssi_vals else None,
            std_rssi_dbm=round(statistics.pstdev(rssi_vals), 3)
            if len(rssi_vals) >= 2
            else (0.0 if rssi_vals else None),
            min_rssi_dbm=min(rssi_vals) if rssi_vals else None,
            max_rssi_dbm=max(rssi_vals) if rssi_vals else None,
            true_positives=tp,
            false_positives=fp,
            false_negatives=fn,
            true_negatives=tn,
            precision=round(precision, 4) if precision is not None else None,
            recall=round(recall, 4) if recall is not None else None,
            f1_score=round(f1, 4) if f1 is not None else None,
            label_counts=counts,
            limitations=limitations,
        )

    def format_markdown_report(self, summary: ExperimentSummary) -> str:
        def _fmt(v: float | None, pct: bool = False) -> str:
            if v is None:
                return "N/A (insufficient labelled data)"
            return f"{v * 100:.1f}%" if pct else f"{v:.3f}"

        lines = [
            f"# WAVE SENSE Experiment Report — {summary.name}",
            "",
            f"- **Experiment ID**: `{summary.experiment_id}`",
            f"- **Started**: {summary.started_at}",
            f"- **Ended**: {summary.ended_at}",
            f"- **Samples**: {summary.valid_samples} valid / {summary.total_samples} total",
            "",
            "## Signal Stability",
            f"- Mean RSSI: {_fmt(summary.mean_rssi_dbm)} dBm",
            f"- Std Dev RSSI: {_fmt(summary.std_rssi_dbm)} dB",
            f"- Range: {_fmt(summary.min_rssi_dbm)} to {_fmt(summary.max_rssi_dbm)} dBm",
            "",
            "## Detection Metrics (Confirmed State vs Manual Ground Truth)",
            f"- True Positives (TP): {summary.true_positives}",
            f"- False Positives (FP): {summary.false_positives}",
            f"- False Negatives (FN): {summary.false_negatives}",
            f"- True Negatives (TN): {summary.true_negatives}",
            f"- Precision: {_fmt(summary.precision, pct=True)}",
            f"- Recall: {_fmt(summary.recall, pct=True)}",
            f"- F1 Score: {_fmt(summary.f1_score, pct=True)}",
            "",
            "## Label Counts",
        ]
        for k, v in summary.label_counts.items():
            lines.append(f"- `{k}`: {v}")
        lines.extend(["", "## Experiment Limitations"])
        for lim in summary.limitations:
            lines.append(f"- {lim}")
        lines.append("")
        return "\n".join(lines)
