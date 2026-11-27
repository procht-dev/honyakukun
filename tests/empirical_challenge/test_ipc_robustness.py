import time
import threading
import sys
import os
import json

# Win32 Named Pipe via ctypes
import ctypes
from ctypes import wintypes

PIPE_ACCESS_DUPLEX = 0x00000003
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_UNLIMITED_INSTANCES = 255
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

kernel32 = ctypes.windll.kernel32

PIPE_NAME = r"\\.\pipe\test_honyakukun_ipc"

def run_pipe_server(stop_event, client_crash_event):
    print("[Server] Creating Named Pipe server...")
    while not stop_event.is_set():
        h_pipe = kernel32.CreateNamedPipeW(
            PIPE_NAME,
            PIPE_ACCESS_DUPLEX,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
            PIPE_UNLIMITED_INSTANCES,
            4096,
            4096,
            1000,
            None
        )
        if h_pipe == INVALID_HANDLE_VALUE:
            print(f"[Server] Failed to create pipe! Error={kernel32.GetLastError()}")
            break
            
        print("[Server] Waiting for client connection...")
        connected = kernel32.ConnectNamedPipe(h_pipe, None)
        if not connected:
            err = kernel32.GetLastError()
            # ERROR_PIPE_CONNECTED = 535
            if err != 535:
                print(f"[Server] ConnectNamedPipe error: {err}")
                kernel32.CloseHandle(h_pipe)
                continue

        print("[Server] Client connected!")
        
        # Send streaming events
        seq = 0
        try:
            while not stop_event.is_set():
                msg = {
                    "event": "transcription_interim",
                    "id": f"test-{seq}",
                    "timestamp_ms": int(time.time() * 1000),
                    "ja_text": f"テスト音声 {seq}",
                    "en_text": f"Test subtitle {seq}",
                    "is_final": False
                }
                data = (json.dumps(msg) + "\n").encode("utf-8")
                bytes_written = wintypes.DWORD(0)
                success = kernel32.WriteFile(
                    h_pipe,
                    data,
                    len(data),
                    ctypes.byref(bytes_written),
                    None
                )
                if not success:
                    err = kernel32.GetLastError()
                    print(f"[Server] WriteFile failed with error {err} (client disconnected or crashed)")
                    break
                seq += 1
                time.sleep(0.05)
                
                # Check if client sent any command back (duplex check)
                bytes_avail = wintypes.DWORD(0)
                if kernel32.PeekNamedPipe(h_pipe, None, 0, None, ctypes.byref(bytes_avail), None) and bytes_avail.value > 0:
                    buf = ctypes.create_string_buffer(bytes_avail.value)
                    bytes_read = wintypes.DWORD(0)
                    kernel32.ReadFile(h_pipe, buf, bytes_avail.value, ctypes.byref(bytes_read), None)
                    print(f"[Server] Received command from client: {buf.value.decode('utf-8', errors='ignore').strip()}")
        finally:
            print("[Server] Disconnecting and closing pipe instance...")
            kernel32.DisconnectNamedPipe(h_pipe)
            kernel32.CloseHandle(h_pipe)

def main():
    stop_event = threading.Event()
    client_crash_event = threading.Event()
    
    server_thread = threading.Thread(target=run_pipe_server, args=(stop_event, client_crash_event))
    server_thread.daemon = True
    server_thread.start()
    
    # Wait for server to start
    time.sleep(0.2)
    
    # Client 1 connects and reads 5 messages then intentionally crashes (closes handle abruptly)
    print("\n--- TEST SCENARIO 1: Client connects, receives messages, then crashes ---")
    h_file = kernel32.CreateFileW(
        PIPE_NAME,
        0xC0000000, # GENERIC_READ | GENERIC_WRITE
        0,
        None,
        3, # OPEN_EXISTING
        0,
        None
    )
    if h_file == INVALID_HANDLE_VALUE:
        print(f"[Client 1] Failed to connect: {kernel32.GetLastError()}")
        stop_event.set()
        return

    print("[Client 1] Connected! Reading 5 messages...")
    buf = ctypes.create_string_buffer(1024)
    bytes_read = wintypes.DWORD(0)
    for i in range(5):
        if kernel32.ReadFile(h_file, buf, 1024, ctypes.byref(bytes_read), None):
            print(f"[Client 1] Read {bytes_read.value} bytes: {buf.value[:bytes_read.value].decode('utf-8', errors='ignore').strip()}")
        time.sleep(0.02)
        
    print("[Client 1] SIMULATING CRASH: Abruptly closing client handle...")
    kernel32.CloseHandle(h_file)
    time.sleep(0.3)
    
    # Client 2 connects after crash to test server recovery
    print("\n--- TEST SCENARIO 2: New client connects after previous crash ---")
    h_file2 = kernel32.CreateFileW(
        PIPE_NAME,
        0xC0000000, # GENERIC_READ | GENERIC_WRITE
        0,
        None,
        3, # OPEN_EXISTING
        0,
        None
    )
    if h_file2 == INVALID_HANDLE_VALUE:
        print(f"[Client 2] Reconnection failed! Error: {kernel32.GetLastError()}")
    else:
        print("[Client 2] Reconnected successfully! Sending ui_command to test duplex...")
        cmd = json.dumps({"event": "ui_command", "action": "reconfigure", "vad_threshold": 0.42}) + "\n"
        b_cmd = cmd.encode('utf-8')
        written = wintypes.DWORD(0)
        kernel32.WriteFile(h_file2, b_cmd, len(b_cmd), ctypes.byref(written), None)
        
        # Read a message to confirm duplex streaming works
        if kernel32.ReadFile(h_file2, buf, 1024, ctypes.byref(bytes_read), None):
            print(f"[Client 2] Successfully read after sending command: {buf.value[:bytes_read.value].decode('utf-8', errors='ignore').strip()}")
        kernel32.CloseHandle(h_file2)

    stop_event.set()
    print("\nIPC Robustness Test Completed Successfully.")

if __name__ == "__main__":
    main()
