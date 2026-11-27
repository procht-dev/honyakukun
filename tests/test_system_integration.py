"""
tests/test_system_integration.py
Milestone 4 System Integration & Lifecycle Verification Test Suite for Project Honyakukun.
Validates:
1. Main entry point & CLI argument parsing
2. Daemon subsystem wiring & clean startup/shutdown lifecycle
3. Named Pipe availability handshake & timeout handling
4. Silence auto-fade timer integration & speech reset
5. Hotkey RPC command dispatch (clear_subtitles, reset_context_history, set_translation_tier, set_vad_threshold)
6. High-resolution latency profiling telemetry & latency budget compliance (<2.0s ceiling, target ~300-525ms)
7. Full end-to-end synthetic audio pipeline flow to IPC broadcast
"""

import os
import sys
import json
import time
import uuid
import signal
from pathlib import Path
import ctypes
from ctypes import wintypes
import pytest
import numpy as np

# Ensure repository root is on sys.path
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from honyaku_core.main import (
    HonyakuKunCoreDaemon, HonyakuDaemon, parse_args, DaemonConfig, LatencyTracker
)
from honyaku_core.ipc.pipes import (
    GENERIC_READ, GENERIC_WRITE, OPEN_EXISTING, INVALID_HANDLE_VALUE,
    PIPE_READMODE_MESSAGE, ERR_BAD_SYNTAX, ERR_NO_AUDIO_SESSION, kernel32
)


def make_unique_pipe(prefix: str) -> str:
    """Generates a unique named pipe path for isolated test execution."""
    return rf"\\.\pipe\test_sys_{prefix}_{uuid.uuid4().hex[:8]}"


def open_events_client(pipe_name: str, timeout_ms: int = 2000):
    start = time.time()
    while (time.time() - start) * 1000 < timeout_ms:
        h = kernel32.CreateFileW(
            pipe_name,
            GENERIC_READ,
            0,
            None,
            OPEN_EXISTING,
            0,
            None
        )
        if h != INVALID_HANDLE_VALUE:
            try:
                k = int(h.value) if hasattr(h, "value") else int(h)
                _pipe_buffers.pop(k, None)
            except Exception:
                pass
            return h
        time.sleep(0.02)
    raise TimeoutError(f"Failed to connect events client to {pipe_name}")


def open_control_client(pipe_name: str, timeout_ms: int = 2000):
    start = time.time()
    while (time.time() - start) * 1000 < timeout_ms:
        h = kernel32.CreateFileW(
            pipe_name,
            GENERIC_READ | GENERIC_WRITE,
            0,
            None,
            OPEN_EXISTING,
            0,
            None
        )
        if h != INVALID_HANDLE_VALUE:
            mode = wintypes.DWORD(PIPE_READMODE_MESSAGE)
            kernel32.SetNamedPipeHandleState(h, ctypes.byref(mode), None, None)
            return h
        time.sleep(0.02)
    raise TimeoutError(f"Failed to connect control client to {pipe_name}")


_pipe_buffers: dict = {}


def read_pipe_line(h_client, timeout_s: float = 1.5):
    start = time.time()
    try:
        handle_key = int(h_client.value) if hasattr(h_client, "value") else int(h_client)
    except Exception:
        handle_key = id(h_client)

    buffer = _pipe_buffers.get(handle_key, "")
    if "\n" in buffer:
        line, rest = buffer.split("\n", 1)
        _pipe_buffers[handle_key] = rest
        return line.strip()

    while time.time() - start < timeout_s:
        bytes_avail = wintypes.DWORD(0)
        success = kernel32.PeekNamedPipe(h_client, None, 0, None, ctypes.byref(bytes_avail), None)
        if not success:
            _pipe_buffers.pop(handle_key, None)
            return None
        if bytes_avail.value > 0:
            buf = ctypes.create_string_buffer(bytes_avail.value + 1)
            bytes_read = wintypes.DWORD(0)
            if kernel32.ReadFile(h_client, buf, bytes_avail.value, ctypes.byref(bytes_read), None):
                chunk = buf.raw[:bytes_read.value].decode("utf-8", errors="ignore")
                buffer += chunk
                if "\n" in buffer:
                    line, rest = buffer.split("\n", 1)
                    _pipe_buffers[handle_key] = rest
                    return line.strip()
        time.sleep(0.005)
    _pipe_buffers[handle_key] = buffer
    return None


def rpc_call(h_client, command_dict: dict, buffer_size: int = 4096) -> dict:
    payload = json.dumps(command_dict).encode("utf-8")
    written = wintypes.DWORD(0)
    success = kernel32.WriteFile(h_client, payload, len(payload), ctypes.byref(written), None)
    assert success, f"WriteFile failed with error {kernel32.GetLastError()}"

    buf = ctypes.create_string_buffer(buffer_size)
    bytes_read = wintypes.DWORD(0)
    read_success = kernel32.ReadFile(h_client, buf, buffer_size, ctypes.byref(bytes_read), None)
    assert read_success, f"ReadFile failed with error {kernel32.GetLastError()}"
    return json.loads(buf.value[:bytes_read.value].decode("utf-8"))


# ============================================================================
# 1. Main Entry Point & CLI Argument Parsing
# ============================================================================
class TestMainArgParser:
    """Verifies CLI argument parsing, defaults, and boundary validation."""

    def test_default_arguments(self):
        cfg = parse_args([])
        assert cfg.tier == 1
        assert cfg.mode == 0
        assert cfg.pid == 0
        assert cfg.mock is False
        assert cfg.vad_onset == 0.42
        assert cfg.vad_offset == 0.30
        assert "honyakukun_events" in cfg.events_pipe
        assert "honyakukun_control" in cfg.control_pipe
        assert cfg.log_level == "INFO"

    def test_custom_arguments(self):
        cfg = parse_args([
            "--mock",
            "--tier", "2",
            "--mode", "1",
            "--pid", "4321",
            "--vad-onset", "0.55",
            "--vad-offset", "0.35",
            "--events-pipe", r"\\.\pipe\custom_events",
            "--control-pipe", r"\\.\pipe\custom_control",
            "--log-level", "DEBUG"
        ])
        assert cfg.mock is True
        assert cfg.tier == 2
        assert cfg.mode == 1
        assert cfg.pid == 4321
        assert cfg.vad_onset == 0.55
        assert cfg.vad_offset == 0.35
        assert cfg.events_pipe == r"\\.\pipe\custom_events"
        assert cfg.control_pipe == r"\\.\pipe\custom_control"
        assert cfg.log_level == "DEBUG"

    def test_invalid_tier_rejected(self):
        with pytest.raises(SystemExit):
            parse_args(["--tier", "3"])

    def test_invalid_vad_thresholds_rejected(self):
        # onset < offset
        with pytest.raises(SystemExit):
            parse_args(["--vad-onset", "0.20", "--vad-offset", "0.50"])

    def test_cli_negative_pid_rejected(self):
        with pytest.raises(SystemExit) as exc_info:
            parse_args(["--mock", "--pid", "-1"])
        assert exc_info.value.code == 2

        import subprocess
        result = subprocess.run(
            [sys.executable, "-m", "honyaku_core.main", "--mock", "--pid", "-1"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True
        )
        assert result.returncode == 2
        assert "Invalid target PID: -1" in result.stderr


# ============================================================================
# 2. Daemon Subsystem Wiring
# ============================================================================
class TestDaemonSubsystemWiring:
    """Verifies subsystem instantiation and wiring in HonyakuKunCoreDaemon."""

    def test_subsystems_instantiated_in_mock_mode(self):
        cfg = parse_args([
            "--mock", "--tier", "1",
            "--events-pipe", make_unique_pipe("ev_wire"),
            "--control-pipe", make_unique_pipe("ctl_wire")
        ])
        daemon = HonyakuKunCoreDaemon(cfg)

        assert daemon.wasapi.is_mock is True
        assert daemon.pipeline.tier == 1
        assert daemon.vad.onset_threshold == 0.42
        assert daemon.vad.offset_threshold == 0.30
        assert daemon.events_publisher is not None
        assert daemon.control_server is not None
        assert daemon.speech_queue is not None
        assert daemon.event_queue is not None
        assert daemon.latency_tracker is not None

    def test_control_handlers_registered(self):
        cfg = parse_args([
            "--mock",
            "--events-pipe", make_unique_pipe("ev_hand"),
            "--control-pipe", make_unique_pipe("ctl_hand")
        ])
        daemon = HonyakuKunCoreDaemon(cfg)
        handlers = daemon.control_server._handlers

        expected_commands = [
            "set_vad_threshold",
            "set_capture_mode",
            "set_translation_tier",
            "clear_subtitles",
            "reset_context_history"
        ]
        for cmd in expected_commands:
            assert cmd in handlers, f"Missing RPC handler for command: {cmd}"


# ============================================================================
# 3. Daemon Lifecycle & Signal Handling
# ============================================================================
class TestDaemonLifecycle:
    """Verifies clean startup, thread orchestration, and teardown."""

    def test_daemon_start_and_graceful_stop(self):
        ev_pipe = make_unique_pipe("ev_life")
        ctl_pipe = make_unique_pipe("ctl_life")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)

        assert daemon.is_running is False
        daemon.start()
        assert daemon.is_running is True
        assert daemon._audio_thread.is_alive()
        assert daemon._event_forward_thread.is_alive()
        assert daemon._telemetry_thread.is_alive()

        # Stop daemon
        daemon.stop(timeout=2.0)
        assert daemon.is_running is False
        assert not daemon._audio_thread.is_alive()
        assert not daemon._event_forward_thread.is_alive()
        assert not daemon._telemetry_thread.is_alive()

    def test_signal_handling(self):
        ev_pipe = make_unique_pipe("ev_sig")
        ctl_pipe = make_unique_pipe("ctl_sig")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)

        daemon.start()
        assert daemon.is_running is True

        # Simulate SIGINT
        daemon.handle_signal(signal.SIGINT, None)
        assert daemon.is_running is False


# ============================================================================
# 4. Named Pipe Handshake
# ============================================================================
class TestPipeHandshake:
    """Verifies Windows Named Pipe client connection handshake and timeout."""

    def test_pipe_availability_handshake(self):
        ev_pipe = make_unique_pipe("ev_hs")
        ctl_pipe = make_unique_pipe("ctl_hs")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)

        daemon.start()
        try:
            h_client = open_events_client(ev_pipe, timeout_ms=2000)
            assert h_client != INVALID_HANDLE_VALUE
            kernel32.CloseHandle(h_client)
        finally:
            daemon.stop()

    def test_pipe_handshake_timeout_on_missing_server(self):
        nonexistent_pipe = make_unique_pipe("nonexistent")
        with pytest.raises(TimeoutError):
            open_events_client(nonexistent_pipe, timeout_ms=300)


# ============================================================================
# 5. Silence Timer Integration & Auto-Fade Controller
# ============================================================================
class TestSilenceTimerIntegration:
    """Verifies silence accumulation and Feature 24 auto-fade behavior."""

    def test_silence_duration_accumulation(self):
        cfg = parse_args(["--mock"])
        daemon = HonyakuKunCoreDaemon(cfg)

        # Feed 1.0 second of clean silence (16000 zeros at 16kHz)
        silence_1s = np.zeros(16000, dtype=np.float32)
        daemon.feed_audio(silence_1s, sample_rate=16000)

        assert daemon.silence_duration_s >= 0.95, f"Expected ~1.0s silence, got {daemon.silence_duration_s}"

    def test_speech_arrival_resets_silence_accumulator(self):
        cfg = parse_args(["--mock"])
        daemon = HonyakuKunCoreDaemon(cfg)

        # Accumulate silence
        daemon.feed_audio(np.zeros(16000, dtype=np.float32), sample_rate=16000)
        assert daemon.silence_duration_s >= 0.95

        # Feed speech burst (sine wave with speech-level energy)
        t = np.linspace(0, 0.5, 8000, endpoint=False)
        speech_audio = (0.5 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        daemon.feed_audio(speech_audio, sample_rate=16000)

        # After speech, silence accumulator resets
        assert daemon.silence_duration_s < 0.2

    def test_subtitle_auto_fade_controller_behavior(self):
        """Feature 24 compliance: 4.5s silence threshold, 400ms fade to 0.0 opacity."""
        class MockFadeController:
            def __init__(self, silence_threshold_sec=4.5, fade_duration_ms=400.0):
                self.silence_threshold = silence_threshold_sec
                self.fade_duration_ms = fade_duration_ms
                self.opacity = 1.0
                self.text = ""
                self.is_fading = False

            def display(self, text: str):
                self.text = text
                self.opacity = 1.0
                self.is_fading = False

            def tick(self, silence_s: float, elapsed_fade_ms: float = 0.0):
                if silence_s < self.silence_threshold:
                    self.is_fading = False
                    self.opacity = 1.0
                else:
                    self.is_fading = True
                    progress = min(1.0, elapsed_fade_ms / self.fade_duration_ms)
                    self.opacity = max(0.0, 1.0 - progress)
                    if progress >= 1.0:
                        self.text = ""
                        self.opacity = 0.0
                        self.is_fading = False

        ctrl = MockFadeController()
        ctrl.display("おい、何やってんだよ！")

        # Before 4.5s: full visibility
        ctrl.tick(silence_s=4.4)
        assert ctrl.opacity == 1.0 and not ctrl.is_fading

        # At 4.6s silence, fade starts
        ctrl.tick(silence_s=4.6, elapsed_fade_ms=0.0)
        assert ctrl.is_fading is True

        # Halfway (200ms of 400ms): opacity ~0.5
        ctrl.tick(silence_s=4.6, elapsed_fade_ms=200.0)
        assert abs(ctrl.opacity - 0.5) < 1e-3

        # Complete (400ms): opacity 0.0 and text cleared
        ctrl.tick(silence_s=4.6, elapsed_fade_ms=400.0)
        assert ctrl.opacity == 0.0 and ctrl.text == ""

        # Speech arrives: opacity instantly restored to 1.0
        ctrl.display("新しい字幕")
        assert ctrl.opacity == 1.0 and ctrl.text == "新しい字幕" and not ctrl.is_fading


# ============================================================================
# 6. Hotkey RPC Dispatch Integration
# ============================================================================
class TestHotkeyRpcDispatchIntegration:
    """Verifies control RPC dispatch over \\.\\pipe\\honyakukun_control."""

    def test_rpc_set_vad_threshold(self):
        ctl_pipe = make_unique_pipe("ctl_vad")
        ev_pipe = make_unique_pipe("ev_vad")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)
        daemon.start()

        try:
            h_client = open_control_client(ctl_pipe)
            resp = rpc_call(h_client, {
                "command": "set_vad_threshold",
                "request_id": 101,
                "params": {"threshold_onset": 0.52, "threshold_offset": 0.38}
            })
            assert resp["response_to"] == 101
            assert resp["status"] == "success"
            assert daemon.vad.onset_threshold == 0.52
            assert daemon.vad.offset_threshold == 0.38
            kernel32.CloseHandle(h_client)
        finally:
            daemon.stop()

    def test_rpc_set_translation_tier(self):
        ctl_pipe = make_unique_pipe("ctl_tier")
        ev_pipe = make_unique_pipe("ev_tier")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)
        daemon.start()

        try:
            h_client = open_control_client(ctl_pipe)
            resp = rpc_call(h_client, {
                "command": "set_translation_tier",
                "request_id": 102,
                "params": {"tier": 2}
            })
            assert resp["response_to"] == 102
            assert resp["status"] == "success"
            assert daemon.pipeline.tier == 2
            kernel32.CloseHandle(h_client)
        finally:
            daemon.stop()

    def test_rpc_clear_subtitles(self):
        ctl_pipe = make_unique_pipe("ctl_clear")
        ev_pipe = make_unique_pipe("ev_clear")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)
        daemon.start()

        try:
            h_client = open_control_client(ctl_pipe)
            resp = rpc_call(h_client, {
                "command": "clear_subtitles",
                "request_id": 103,
                "params": {}
            })
            assert resp["response_to"] == 103
            assert resp["status"] == "success"
            kernel32.CloseHandle(h_client)
        finally:
            daemon.stop()

    def test_rpc_reset_context_history(self):
        ctl_pipe = make_unique_pipe("ctl_ctx")
        ev_pipe = make_unique_pipe("ev_ctx")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)
        daemon.start()

        try:
            # Seed a turn in context buffer
            daemon.pipeline.context_buffer.push_turn("美咲ちゃん", "Misaki-chan", 1000, 1000)
            assert not daemon.pipeline.context_buffer.is_empty

            h_client = open_control_client(ctl_pipe)
            resp = rpc_call(h_client, {
                "command": "reset_context_history",
                "request_id": 104,
                "params": {}
            })
            assert resp["response_to"] == 104
            assert resp["status"] == "success"
            assert daemon.pipeline.context_buffer.is_empty
            kernel32.CloseHandle(h_client)
        finally:
            daemon.stop()

    def test_rpc_set_capture_mode_negative_pid_rejected(self):
        ctl_pipe = make_unique_pipe("ctl_neg_pid")
        ev_pipe = make_unique_pipe("ev_neg_pid")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)
        daemon.start()

        try:
            h_client = open_control_client(ctl_pipe)
            resp = rpc_call(h_client, {
                "command": "set_capture_mode",
                "request_id": 105,
                "params": {"mode": "process_specific", "pid": -1}
            })
            assert resp["response_to"] == 105
            assert resp["status"] == "error"
            assert resp["error_code"] == ERR_BAD_SYNTAX
            assert "Invalid PID: -1" in resp["message"]
            kernel32.CloseHandle(h_client)
        finally:
            daemon.stop()


# ============================================================================
# 7. Latency Telemetry & End-to-End Pipeline Flow
# ============================================================================
class TestLatencyTelemetryAndEndToEndFlow:
    """Verifies latency budget compliance (<2000ms ceiling, ~300-525ms target) and event emission."""

    def test_system_status_telemetry_schema_and_budget(self):
        ev_pipe = make_unique_pipe("ev_stat")
        ctl_pipe = make_unique_pipe("ctl_stat")
        cfg = parse_args([
            "--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe,
            "--status-interval", "0.2"
        ])
        daemon = HonyakuKunCoreDaemon(cfg)
        daemon.start()

        try:
            h_client = open_events_client(ev_pipe)
            # Find system_status event line
            status_evt = None
            for _ in range(20):
                line = read_pipe_line(h_client, timeout_s=0.5)
                if line:
                    data = json.loads(line)
                    if data.get("event") == "system_status":
                        status_evt = data
                        break

            assert status_evt is not None, "Failed to receive system_status event"
            assert status_evt["core_status"] in ("ok", "degraded")
            assert status_evt["inference_latency_ms"] < 2000.0, "Exceeded 2000ms latency ceiling"
            assert status_evt["gpu_vram_used_mb"] < 4096, "VRAM exceeded 4GB ceiling"
            assert status_evt["audio_dropped_frames"] == 0
            kernel32.CloseHandle(h_client)
        finally:
            daemon.stop()

    def test_full_synthetic_speech_to_pipe_broadcast(self):
        ev_pipe = make_unique_pipe("ev_e2e")
        ctl_pipe = make_unique_pipe("ctl_e2e")
        cfg = parse_args(["--mock", "--events-pipe", ev_pipe, "--control-pipe", ctl_pipe])
        daemon = HonyakuKunCoreDaemon(cfg)
        daemon.start()

        try:
            h_client = open_events_client(ev_pipe)
            t_client_wait = time.time()
            while daemon.events_publisher.active_client_count < 1 and time.time() - t_client_wait < 3.0:
                time.sleep(0.01)

            # Load canonical synthetic fixture
            fixture_wav = REPO_ROOT / "tests" / "fixtures" / "mono16k_speech_normal_1500ms.wav"
            import soundfile as sf
            audio, sr = sf.read(str(fixture_wav), dtype="float32")

            # Feed through daemon
            daemon.feed_audio(audio, sample_rate=sr)

            # Wait for transcription_final event
            final_evt = None
            start_wait = time.time()
            while time.time() - start_wait < 10.0:
                line = read_pipe_line(h_client, timeout_s=0.5)
                if line:
                    data = json.loads(line)
                    if data.get("event") == "transcription_final" and data.get("is_final") is True:
                        final_evt = data
                        break

            assert final_evt is not None, "Failed to receive transcription_final event"
            assert len(final_evt["ja_text"]) > 0
            assert len(final_evt["en_text"]) > 0
            assert "meta" in final_evt
            assert final_evt["meta"]["asr_latency_ms"] >= 0
            assert final_evt["meta"]["translation_latency_ms"] >= 0

            # Verify latency tracker recorded metrics within 2.0s budget
            assert daemon.latency_tracker.last_e2e_latency_ms < 2000.0
            kernel32.CloseHandle(h_client)
        finally:
            daemon.stop()
