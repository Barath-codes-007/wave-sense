"""Tests for services.alarm."""

import io
import wave

from config import AlarmConfig
from services.alarm import AlarmService, synthesize_tone_sequence


def test_synthesize_tone_sequence_valid_wav():
    wav_bytes = synthesize_tone_sequence([(880, 100), (1175, 100)], volume=0.7)
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getnframes() > 0


def test_alarm_enable_disable_and_cooldown():
    cfg = AlarmConfig(enabled=True, cooldown_seconds=5.0, disconnect_notice_enabled=False)
    svc = AlarmService(cfg, enable_audio_output=False)
    try:
        e1 = svc.trigger_confirmed("first", now=10.0)
        assert e1.played is True

        e2 = svc.trigger_confirmed("too soon", now=12.0)
        assert e2.played is False
        assert "cooldown" in e2.message.lower()

        e3 = svc.trigger_confirmed("after cooldown", now=16.0)
        assert e3.played is True

        # Missing sensor data NEVER alarms by default
        e4 = svc.trigger_sensor_unavailable("no rssi", now=20.0)
        assert e4.played is False

        # Disable alarm
        cfg.enabled = False
        e5 = svc.trigger_confirmed("disabled", now=30.0)
        assert e5.played is False

        # Test beep bypasses cooldown
        e6 = svc.test_beep(now=30.5)
        assert e6.played is True
    finally:
        svc.shutdown()
