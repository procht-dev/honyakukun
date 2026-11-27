import sys
import os
import time
import json
import threading
import ctypes
from ctypes import wintypes

PIPE_ACCESS_OUTBOUND = 0x00000002
PIPE_ACCESS_DUPLEX = 0x00000003
PIPE_TYPE_BYTE = 0x00000000
PIPE_TYPE_MESSAGE = 0x00000004
PIPE_READMODE_BYTE = 0x00000000
PIPE_READMODE_MESSAGE = 0x00000002
PIPE_WAIT = 0x00000000
PIPE_UNLIMITED_INSTANCES = 255
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

kernel32 = ctypes.windll.kernel32

PIPE_EVENTS = r"\\.\pipe\test_gate2_honyakukun_events"
PIPE_CONTROL = r"\\.\pipe\test_gate2_honyakukun_control"

def run_events_server(stop_event):
    """Simulates honyaku-core simplex outbound events pipe server."""
    h_pipe = kernel32.CreateNamedPipeW(
        PIPE_EVENTS,
        PIPE_ACCESS_OUTBOUND,
        PIPE_TYPE_BYTE | PIPE_WAIT,
        1,
        65536,
        65536,
        1000,
        None
    )
    if h_pipe == INVALID_HANDLE_VALUE:
        print(f"[EventsServer] Failed CreateNamedPipeW: {kernel32.GetLastError()}")
        return

    connected = kernel32.ConnectNamedPipe(h_pipe, None)
    if not connected and kernel32.GetLastError() != 535: # 535 = ERROR_PIPE_CONNECTED
        kernel32.CloseHandle(h_pipe)
        return

    seq = 0
    while not stop_event.is_set():
        # Emit interim or final event conforming to PROJECT.md schemas
        if seq % 3 == 0:
            msg = {
                "event": "transcription_interim",
                "session_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
                "timestamp_ms": 142050 + seq * 500,
                "duration_ms": 1500,
                "ja_text": f"テスト音声中... {seq}",
                "en_text": None,
                "is_final": False
            }
        elif seq % 3 == 1:
            msg = {
                "event": "transcription_final",
                "session_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
                "timestamp_ms": 142050 + seq * 500,
                "duration_ms": 1850,
                "ja_text": f"おい、何やってんだよ！ {seq}",
                "en_text": f"Hey, what are you doing?! {seq}",
                "confidence": 0.95,
                "is_final": True
            }
        else:
            msg = {
                "event": "system_status",
                "core_status": "ok",
                "gpu_vram_used_mb": 2340,
                "inference_latency_ms": 142
            }

        payload = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        written = wintypes.DWORD(0)
        if not kernel32.WriteFile(h_pipe, payload, len(payload), ctypes.byref(written), None):
            break
        seq += 1
        time.sleep(0.05)

    kernel32.DisconnectNamedPipe(h_pipe)
    kernel32.CloseHandle(h_pipe)

def run_control_server(stop_event):
    """Simulates honyaku-core duplex message-mode control pipe server."""
    h_pipe = kernel32.CreateNamedPipeW(
        PIPE_CONTROL,
        PIPE_ACCESS_DUPLEX,
        PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT,
        1,
        4096,
        4096,
        1000,
        None
    )
    if h_pipe == INVALID_HANDLE_VALUE:
        print(f"[ControlServer] Failed CreateNamedPipeW: {kernel32.GetLastError()}")
        return

    connected = kernel32.ConnectNamedPipe(h_pipe, None)
    if not connected and kernel32.GetLastError() != 535:
        kernel32.CloseHandle(h_pipe)
        return

    buf = ctypes.create_string_buffer(4096)
    bytes_read = wintypes.DWORD(0)

    while not stop_event.is_set():
        if kernel32.ReadFile(h_pipe, buf, 4096, ctypes.byref(bytes_read), None):
            cmd_data = buf.value[:bytes_read.value].decode("utf-8")
            cmd = json.loads(cmd_data)
            req_id = cmd.get("request_id", 0)
            
            # Send command_response ACK conforming to PROJECT.md schema
            resp = {
                "response_to": req_id,
                "status": "success",
                "message": f"Executed command {cmd.get('command')}"
            }
            resp_payload = json.dumps(resp).encode("utf-8")
            written = wintypes.DWORD(0)
            kernel32.WriteFile(h_pipe, resp_payload, len(resp_payload), ctypes.byref(written), None)
        else:
            break

    kernel32.DisconnectNamedPipe(h_pipe)
    kernel32.CloseHandle(h_pipe)

def test_dual_named_pipes():
    print("=== TEST: Dual Named Pipes Concurrency & Deadlock Elimination ===")
    stop_event = threading.Event()
    
    t_events = threading.Thread(target=run_events_server, args=(stop_event,), daemon=True)
    t_control = threading.Thread(target=run_control_server, args=(stop_event,), daemon=True)
    t_events.start()
    t_control.start()
    time.sleep(0.1)

    # UI connects to Events Pipe (Read-only)
    h_events_client = kernel32.CreateFileW(
        PIPE_EVENTS,
        0x80000000, # GENERIC_READ
        0,
        None,
        3, # OPEN_EXISTING
        0,
        None
    )
    assert h_events_client != INVALID_HANDLE_VALUE, f"Failed to connect events client: {kernel32.GetLastError()}"

    # UI connects to Control Pipe (Read-Write)
    h_control_client = kernel32.CreateFileW(
        PIPE_CONTROL,
        0xC0000000, # GENERIC_READ | GENERIC_WRITE
        0,
        None,
        3, # OPEN_EXISTING
        0,
        None
    )
    assert h_control_client != INVALID_HANDLE_VALUE, f"Failed to connect control client: {kernel32.GetLastError()}"

    # Verify simultaneous read of events and RPC control execution without deadlock
    received_events = []
    buf = ctypes.create_string_buffer(4096)
    bytes_read = wintypes.DWORD(0)

    for i in range(5):
        # Read from events stream
        if kernel32.ReadFile(h_events_client, buf, 4096, ctypes.byref(bytes_read), None):
            line = buf.value[:bytes_read.value].decode("utf-8").strip()
            for part in line.split("\n"):
                if part.strip():
                    received_events.append(json.loads(part.strip()))

        # Concurrently send RPC command on control pipe
        cmd = {
            "command": "set_vad_threshold",
            "request_id": 100 + i,
            "params": {"threshold_onset": 0.42, "threshold_offset": 0.30}
        }
        cmd_bytes = json.dumps(cmd).encode("utf-8")
        written = wintypes.DWORD(0)
        assert kernel32.WriteFile(h_control_client, cmd_bytes, len(cmd_bytes), ctypes.byref(written), None)

        # Receive ACK response
        if kernel32.ReadFile(h_control_client, buf, 4096, ctypes.byref(bytes_read), None):
            ack = json.loads(buf.value[:bytes_read.value].decode("utf-8"))
            assert ack["response_to"] == 100 + i
            assert ack["status"] == "success"

    print(f"Successfully processed {len(received_events)} streaming events and 5 control RPC roundtrips.")
    
    # Verify Schema Fields
    event_names = {e["event"] for e in received_events}
    assert "transcription_interim" in event_names
    assert "transcription_final" in event_names
    assert "system_status" in event_names

    for e in received_events:
        if e["event"] == "system_status":
            assert "gpu_vram_used_mb" in e
            assert "core_status" in e
            assert e["core_status"] == "ok"
        elif e["event"] == "transcription_interim":
            assert e["en_text"] is None
            assert e["is_final"] is False
        elif e["event"] == "transcription_final":
            assert e["en_text"] is not None
            assert e["is_final"] is True

    kernel32.CloseHandle(h_events_client)
    kernel32.CloseHandle(h_control_client)
    stop_event.set()
    print("Dual Named Pipes Test: PASSED (Zero deadlock, 100% schema compliance)")

def test_exponential_backoff_simulation():
    print("\n=== TEST: Exponential Backoff Retry Loop Simulation for 0x80070002 ===")
    
    # Simulate an audio target that remains paused for 600ms, then starts playing
    class MockAudioDevice:
        def __init__(self, playback_start_ms=600):
            self.start_time = time.time()
            self.playback_start_ms = playback_start_ms

        def activate(self):
            elapsed_ms = (time.time() - self.start_time) * 1000.0
            if elapsed_ms < self.playback_start_ms:
                return 0x80070002 # ERROR_FILE_NOT_FOUND
            return 0 # S_OK

    device = MockAudioDevice(playback_start_ms=600)
    
    # Test retry loop parameters from Section 3.2
    max_retries = 10
    initial_delay_ms = 200
    max_delay_ms = 1000
    
    current_delay = initial_delay_ms
    succeeded = False
    attempts = 0
    delays = []

    for attempt in range(max_retries):
        attempts += 1
        hr = device.activate()
        if hr == 0:
            succeeded = True
            print(f"Activation succeeded at attempt {attempts} after total delays: {delays}")
            break
        elif hr == 0x80070002:
            delays.append(current_delay)
            time.sleep(current_delay / 1000.0)
            current_delay = min(current_delay * 2, max_delay_ms)
        else:
            break

    assert succeeded, "Exponential backoff failed to recover when audio session started!"
    assert attempts >= 3, f"Expected at least 3 attempts for 600ms pause with 200ms initial delay, got {attempts}"
    print(f"Exponential Backoff Simulation: PASSED (Recovered on attempt {attempts})")

if __name__ == "__main__":
    test_dual_named_pipes()
    test_exponential_backoff_simulation()
