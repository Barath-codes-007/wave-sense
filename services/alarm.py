"""Windows audio alarm engine for WAVE SENSE.

Synthesizes click-free PCM WAV alerts in memory and plays them via Python's
built-in `winsound` module for true volume control, distinct alert patterns,
cooldown protection, and zero external dependencies.

Safety rule: NEVER fires a movement alarm for missing or unavailable data.
"""

from __future__ import annotations

import io
import math
import queue
import struct
import threading
import time
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from config import AlarmConfig

try:
    import winsound
except ImportError:  # pragma: no cover
    winsound = None


def synthesize_tone_sequence(
    segments: list[tuple[int, int]],
    volume: float = 0.75,
    sample_rate: int = 22050,
    gap_ms: int = 55,
) -> bytes:
    """Create in-memory 16-bit mono WAV bytes with raised-cosine fade envelopes.

    `segments` is a list of (frequency_hz, duration_ms) tuples.
    """
    vol = max(0.0, min(1.0, float(volume)))
    amp = int(30000 * vol)
    frames = bytearray()
    gap_samples = int(sample_rate * max(0, gap_ms) / 1000.0)

    for idx, (freq_hz, dur_ms) in enumerate(segments):
        freq = max(100, min(6000, int(freq_hz)))
        n_samples = max(1, int(sample_rate * max(20, int(dur_ms)) / 1000.0))
        fade_len = min(n_samples // 4, int(sample_rate * 0.012))  # 12 ms click-free fade

        for i in range(n_samples):
            env = 1.0
            if fade_len > 0:
                if i < fade_len:
                    env = 0.5 * (1.0 - math.cos(math.pi * i / fade_len))
                elif i >= n_samples - fade_len:
                    tail = n_samples - 1 - i
                    env = 0.5 * (1.0 - math.cos(math.pi * tail / fade_len))
            sample_val = int(amp * env * math.sin(2.0 * math.pi * freq * i / sample_rate))
            frames.extend(struct.pack("<h", max(-32767, min(32767, sample_val))))

        if idx < len(segments) - 1 and gap_samples > 0:
            frames.extend(b"\x00\x00" * gap_samples)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


@dataclass(frozen=True)
class AlarmEvent:
    timestamp: float
    iso_time: str
    kind: str  # "possible" | "confirmed" | "disconnect_notice" | "test"
    played: bool
    message: str


class AlarmService:
    """Thread-safe, cooldown-gated audio alarm controller."""

    def __init__(
        self,
        config: AlarmConfig | None = None,
        on_alarm: Callable[[AlarmEvent], None] | None = None,
        enable_audio_output: bool = True,
    ) -> None:
        self.cfg = config or AlarmConfig()
        self.on_alarm = on_alarm
        self.enable_audio_output = enable_audio_output

        self._last_played: dict[str, float] = {}
        self._queue: queue.Queue[tuple[str, list[tuple[int, int]]]] = queue.Queue(maxsize=16)
        self._stop_event = threading.Event()
        self._worker = threading.Thread(
            target=self._playback_loop, name="WaveSenseAlarm", daemon=True
        )
        self._worker.start()

    def _iso(self, ts: float) -> str:
        return (
            datetime.fromtimestamp(ts, tz=timezone.utc)
            .astimezone()
            .isoformat(timespec="milliseconds")
        )

    def _pattern_for(self, kind: str) -> list[tuple[int, int]]:
        dur = max(60, min(1200, int(self.cfg.duration_ms)))
        if kind == "possible":
            return [(self.cfg.possible_freq_hz, max(80, int(dur * 0.75)))]
        if kind == "confirmed":
            return [
                (self.cfg.confirm_freq_low_hz, dur),
                (self.cfg.confirm_freq_high_hz, dur),
            ]
        if kind == "disconnect_notice":
            return [
                (self.cfg.disconnect_freq_hz + 80, max(80, int(dur * 0.65))),
                (self.cfg.disconnect_freq_hz, max(100, int(dur * 0.85))),
            ]
        # test pattern
        return [
            (880, max(80, int(dur * 0.6))),
            (1175, max(80, int(dur * 0.7))),
        ]

    def _play_segments(self, segments: list[tuple[int, int]]) -> None:
        if not self.enable_audio_output or winsound is None:
            return
        if self.cfg.volume <= 0.01:
            return
        try:
            wav_bytes = synthesize_tone_sequence(segments, volume=self.cfg.volume)
            winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            # Safe fallback to simple Beep
            try:
                for freq, dur in segments:
                    winsound.Beep(max(37, min(32767, freq)), max(50, dur))
            except Exception:
                pass

    def _playback_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                kind, segments = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if kind == "__stop__":
                break
            self._play_segments(segments)

    def _enqueue(self, kind: str, message: str, now: float | None = None, bypass_cooldown: bool = False) -> AlarmEvent:
        ts = time.time() if now is None else now

        # Check enable flags
        if kind == "confirmed" and not self.cfg.enabled:
            evt = AlarmEvent(ts, self._iso(ts), kind, False, f"Suppressed (alarm disabled): {message}")
            if self.on_alarm:
                self.on_alarm(evt)
            return evt
        if kind == "possible" and (not self.cfg.enabled or not self.cfg.possible_sound_enabled):
            evt = AlarmEvent(ts, self._iso(ts), kind, False, f"Suppressed (possible tone disabled): {message}")
            if self.on_alarm:
                self.on_alarm(evt)
            return evt
        if kind == "disconnect_notice" and not self.cfg.disconnect_notice_enabled:
            evt = AlarmEvent(ts, self._iso(ts), kind, False, f"Silent notice (never alarms on missing data): {message}")
            if self.on_alarm:
                self.on_alarm(evt)
            return evt

        # Cooldown gate
        if not bypass_cooldown:
            last = self._last_played.get(kind, 0.0)
            if (ts - last) < self.cfg.cooldown_seconds:
                evt = AlarmEvent(ts, self._iso(ts), kind, False, f"Suppressed (cooldown): {message}")
                if self.on_alarm:
                    self.on_alarm(evt)
                return evt

        self._last_played[kind] = ts
        segments = self._pattern_for(kind)
        try:
            self._queue.put_nowait((kind, segments))
            played = True
        except queue.Full:
            played = False

        evt = AlarmEvent(ts, self._iso(ts), kind, played, message)
        if self.on_alarm:
            self.on_alarm(evt)
        return evt

    def trigger_possible(self, message: str = "Possible signal activity", now: float | None = None) -> AlarmEvent:
        return self._enqueue("possible", message, now=now)

    def trigger_confirmed(self, message: str = "Experimental signal change confirmed", now: float | None = None) -> AlarmEvent:
        return self._enqueue("confirmed", message, now=now)

    def trigger_sensor_unavailable(self, message: str = "Wi-Fi sensor data unavailable", now: float | None = None) -> AlarmEvent:
        # Distinct optional connectivity notice; disabled by default so missing data never alarms
        return self._enqueue("disconnect_notice", message, now=now)

    def test_beep(self, now: float | None = None) -> AlarmEvent:
        return self._enqueue("test", "Audio alert test beep", now=now, bypass_cooldown=True)

    def shutdown(self) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(("__stop__", []))
        except queue.Full:
            pass
        if self._worker.is_alive():
            self._worker.join(timeout=1.5)
