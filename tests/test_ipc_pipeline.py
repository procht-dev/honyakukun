"""
tests/test_ipc_pipeline.py
Automated Integration Test Suite for Honyakukun IPC Subsystem (Milestone 3).
Validates:
- Win32 pipe creation & configuration
- EventsPublisher NDJSON streaming & schema compliance (all 4 event types)
- Non-blocking broadcast & dropped event handling when queue fills
- Client abrupt disconnect & reconnection resilience
- Multi-client concurrent fan-out broadcast
- ControlServer duplex message RPC request/response pairing
- Malformed JSON & unknown command error handling (error codes 4000, 4001)
- Dual pipe concurrent streaming & RPC load without deadlocks
"""

import time
import json
import pytest
import threading
import ctypes
from ctypes import wintypes

from honyaku_core.ipc.pipes import (
    GENERIC_READ, GENERIC_WRITE, OPEN_EXISTING, INVALID_HANDLE_VALUE,
    PIPE_READMODE_MESSAGE, ERR_BAD_SYNTAX, ERR_NO_AUDIO_SESSION, kernel32
)
from honyaku_core.ipc.events_publisher import EventsPublisher
from honyaku_core.ipc.control_server import ControlServer

TEST_PIPE_EVENTS = r"\\.\pipe\test_honyaku_events_pipe"
TEST_PIPE_CONTROL = r"\\.\pipe\test_honyaku_control_pipe"


def open_events_client(pipe_name=TEST_PIPE_EVENTS, timeout_ms=2000):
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
            return h
        time.sleep(0.02)
    raise TimeoutError(f"Failed to connect events client to {pipe_name}")


def open_control_client(pipe_name=TEST_PIPE_CONTROL, timeout_ms=2000):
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


def read_pipe_line(h_client, timeout_s=1.0):
    start = time.time()
    while time.time() - start < timeout_s:
        bytes_avail = wintypes.DWORD(0)
        success = kernel32.PeekNamedPipe(h_client, None, 0, None, ctypes.byref(bytes_avail), None)
        if not success:
            return None
        if bytes_avail.value > 0:
            buf = ctypes.create_string_buffer(bytes_avail.value + 1)
            bytes_read = wintypes.DWORD(0)
            if kernel32.ReadFile(h_client, buf, bytes_avail.value, ctypes.byref(bytes_read), None):
                return buf.value[:bytes_read.value].decode("utf-8")
        time.sleep(0.005)
    return None


def rpc_call(h_client, command_dict, buffer_size=4096):
    payload = json.dumps(command_dict).encode("utf-8")
    written = wintypes.DWORD(0)
    success = kernel32.WriteFile(h_client, payload, len(payload), ctypes.byref(written), None)
    assert success, f"WriteFile failed with error {kernel32.GetLastError()}"

    buf = ctypes.create_string_buffer(buffer_size)
    bytes_read = wintypes.DWORD(0)
    read_success = kernel32.ReadFile(h_client, buf, buffer_size, ctypes.byref(bytes_read), None)
    assert read_success, f"ReadFile failed with error {kernel32.GetLastError()}"
    return json.loads(buf.value[:bytes_read.value].decode("utf-8"))


# --- Test Cases ---

def test_events_publisher_schema_compliance():
    publisher = EventsPublisher(pipe_name=TEST_PIPE_EVENTS)
    publisher.start()
    try:
        h_client = open_events_client()
        time.sleep(0.05)

        # 1. transcription_interim (en_text must be null, is_final false)
        interim = {
            "event": "transcription_interim",
            "session_id": "sess-test-101",
            "timestamp_ms": 142050,
            "duration_ms": 2100,
            "ja_text": "おい、何やってんだよ...",
            "en_text": None,
            "is_final": False
        }
        publisher.publish(interim)
        raw = read_pipe_line(h_client)
        assert raw is not None and raw.endswith("\n")
        data = json.loads(raw.strip())
        assert data["event"] == "transcription_interim"
        assert data["session_id"] == "sess-test-101"
        assert data["en_text"] is None
        assert data["is_final"] is False
        assert data["ja_text"] == "おい、何やってんだよ..."

        # 2. transcription_final (display_duration_ms, confidence, meta)
        final = {
            "event": "transcription_final",
            "session_id": "sess-test-101",
            "timestamp_ms": 142050,
            "duration_ms": 1850,
            "display_duration_ms": 2800,
            "ja_text": "おい、何やってんだよ、お前！",
            "en_text": "Hey, what the hell are you doing?!",
            "confidence": 0.942,
            "is_final": True,
            "meta": {
                "asr_model": "kotoba-whisper-v2.0-int8",
                "translation_model": "qwen2.5-1.5b-q4km",
                "asr_latency_ms": 42.4,
                "translation_latency_ms": 91.8
            }
        }
        publisher.publish(final)
        raw2 = read_pipe_line(h_client)
        data2 = json.loads(raw2.strip())
        assert data2["event"] == "transcription_final"
        assert data2["is_final"] is True
        assert data2["confidence"] == 0.942
        assert data2["en_text"] == "Hey, what the hell are you doing?!"
        assert data2["meta"]["asr_latency_ms"] == 42.4
        assert data2["meta"]["translation_latency_ms"] == 91.8

        # 3. vad_state
        vad = {
            "event": "vad_state",
            "is_speech": True,
            "probability": 0.884,
            "audio_rms_db": -22.4
        }
        publisher.publish(vad)
        raw3 = read_pipe_line(h_client)
        data3 = json.loads(raw3.strip())
        assert data3["event"] == "vad_state"
        assert data3["is_speech"] is True
        assert data3["probability"] == 0.884
        assert data3["audio_rms_db"] == -22.4

        # 4. system_status
        status = {
            "event": "system_status",
            "core_status": "ok",
            "gpu_vram_used_mb": 2340,
            "inference_latency_ms": 142,
            "gpu_utilization_pct": 28,
            "audio_dropped_frames": 0,
            "current_chunk_buffer_ms": 320
        }
        publisher.publish(status)
        raw4 = read_pipe_line(h_client)
        data4 = json.loads(raw4.strip())
        assert data4["event"] == "system_status"
        assert data4["core_status"] == "ok"
        assert data4["gpu_vram_used_mb"] == 2340
        assert data4["audio_dropped_frames"] == 0

        kernel32.CloseHandle(h_client)
    finally:
        publisher.stop()


def test_events_publisher_nonblocking_without_client():
    publisher = EventsPublisher(pipe_name=TEST_PIPE_EVENTS, max_queue_size=10)
    publisher.start()
    try:
        # Publish more than queue maxsize without any client attached
        for i in range(25):
            ok = publisher.publish({"event": "vad_state", "index": i})
            assert ok is True
        assert publisher.dropped_events_count > 0
    finally:
        publisher.stop()


def test_events_publisher_disconnect_and_reconnect():
    publisher = EventsPublisher(pipe_name=TEST_PIPE_EVENTS)
    publisher.start()
    try:
        h1 = open_events_client()
        time.sleep(0.05)
        publisher.publish({"event": "test", "num": 1})
        raw = read_pipe_line(h1)
        assert raw is not None
        assert json.loads(raw)["num"] == 1

        # Simulate client crash / disconnect
        kernel32.CloseHandle(h1)
        time.sleep(0.1)

        # Publisher remains healthy and responsive
        publisher.publish({"event": "test", "num": 2})
        t_wait = time.time()
        while not publisher._event_queue.empty() and time.time() - t_wait < 1.0:
            time.sleep(0.01)
        time.sleep(0.1)

        # New client reconnects
        h2 = open_events_client()
        time.sleep(0.05)
        publisher.publish({"event": "test", "num": 3})

        raw2 = read_pipe_line(h2)
        assert raw2 is not None
        assert json.loads(raw2)["num"] == 3

        kernel32.CloseHandle(h2)
    finally:
        publisher.stop()


def test_events_publisher_concurrent_multiclient():
    publisher = EventsPublisher(pipe_name=TEST_PIPE_EVENTS)
    publisher.start()
    try:
        h1 = open_events_client()
        h2 = open_events_client()
        time.sleep(0.05)

        publisher.publish({"event": "broadcast_test", "content": "hello all"})

        msg1 = json.loads(read_pipe_line(h1).strip())
        msg2 = json.loads(read_pipe_line(h2).strip())

        assert msg1["content"] == "hello all"
        assert msg2["content"] == "hello all"

        kernel32.CloseHandle(h1)
        kernel32.CloseHandle(h2)
    finally:
        publisher.stop()


def test_control_server_standard_commands():
    server = ControlServer(pipe_name=TEST_PIPE_CONTROL)
    server.start()

    try:
        h_client = open_control_client()

        # 1. set_vad_threshold
        resp1 = rpc_call(h_client, {
            "command": "set_vad_threshold",
            "request_id": 101,
            "params": {"threshold_onset": 0.42, "threshold_offset": 0.30}
        })
        assert resp1["response_to"] == 101
        assert resp1["status"] == "success"
        assert resp1["error_code"] is None
        assert "0.42" in resp1["message"]

        # 2. set_capture_mode (successful shared loopback)
        resp2 = rpc_call(h_client, {
            "command": "set_capture_mode",
            "request_id": 102,
            "params": {"mode": "system_loopback", "target_pid": 0}
        })
        assert resp2["response_to"] == 102
        assert resp2["status"] == "success"
        assert resp2["error_code"] is None

        # 3. set_capture_mode (error 4001 on inactive audio process)
        resp3 = rpc_call(h_client, {
            "command": "set_capture_mode",
            "request_id": 103,
            "params": {"mode": "process_specific", "target_pid": 9999}
        })
        assert resp3["response_to"] == 103
        assert resp3["status"] == "error"
        assert resp3["error_code"] == ERR_NO_AUDIO_SESSION

        # 4. set_translation_tier
        resp4 = rpc_call(h_client, {
            "command": "set_translation_tier",
            "request_id": 104,
            "params": {"tier": 2}
        })
        assert resp4["response_to"] == 104
        assert resp4["status"] == "success"

        # 5. clear_subtitles
        resp5 = rpc_call(h_client, {
            "command": "clear_subtitles",
            "request_id": 105,
            "params": {}
        })
        assert resp5["response_to"] == 105
        assert resp5["status"] == "success"

        # 6. reset_context_history
        resp6 = rpc_call(h_client, {
            "command": "reset_context_history",
            "request_id": 106,
            "params": {}
        })
        assert resp6["response_to"] == 106
        assert resp6["status"] == "success"

        kernel32.CloseHandle(h_client)
    finally:
        server.stop()


def test_control_server_error_cases():
    server = ControlServer(pipe_name=TEST_PIPE_CONTROL)
    server.start()

    try:
        h_client = open_control_client()

        # 1. Invalid JSON syntax
        malformed = b"This is invalid JSON {{{"
        written = wintypes.DWORD(0)
        kernel32.WriteFile(h_client, malformed, len(malformed), ctypes.byref(written), None)
        buf = ctypes.create_string_buffer(4096)
        read = wintypes.DWORD(0)
        kernel32.ReadFile(h_client, buf, 4096, ctypes.byref(read), None)
        resp = json.loads(buf.value[:read.value].decode("utf-8"))
        assert resp["status"] == "error"
        assert resp["error_code"] == ERR_BAD_SYNTAX

        # 2. Unrecognized command
        resp2 = rpc_call(h_client, {
            "command": "nonexistent_action",
            "request_id": 999,
            "params": {}
        })
        assert resp2["response_to"] == 999
        assert resp2["status"] == "error"
        assert resp2["error_code"] == ERR_BAD_SYNTAX

        kernel32.CloseHandle(h_client)
    finally:
        server.stop()


def test_dual_pipes_concurrent_streaming_and_rpc():
    events_pub = EventsPublisher(pipe_name=TEST_PIPE_EVENTS)
    ctrl_server = ControlServer(pipe_name=TEST_PIPE_CONTROL)

    events_pub.start()
    ctrl_server.start()

    try:
        h_events = open_events_client()
        h_ctrl = open_control_client()

        received_events = []
        stop_stream = threading.Event()

        def reader_thread():
            while not stop_stream.is_set():
                raw = read_pipe_line(h_events, timeout_s=0.05)
                if raw:
                    for line in raw.strip().split("\n"):
                        if line:
                            try:
                                received_events.append(json.loads(line))
                            except Exception:
                                pass

        t_reader = threading.Thread(target=reader_thread, daemon=True)
        t_reader.start()

        for i in range(25):
            events_pub.publish({
                "event": "vad_state",
                "is_speech": i % 2 == 0,
                "probability": 0.5 + (i * 0.01),
                "audio_rms_db": -25.0 + i
            })
            resp = rpc_call(h_ctrl, {
                "command": "clear_subtitles",
                "request_id": 6000 + i,
                "params": {}
            })
            assert resp["response_to"] == 6000 + i
            assert resp["status"] == "success"
            time.sleep(0.01)

        time.sleep(0.1)
        stop_stream.set()
        kernel32.CloseHandle(h_events)
        kernel32.CloseHandle(h_ctrl)
        t_reader.join(timeout=1.0)

        assert len(received_events) >= 15
        assert all(e["event"] == "vad_state" for e in received_events)
    finally:
        events_pub.stop()
        ctrl_server.stop()
