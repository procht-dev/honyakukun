"""
honyaku_core.ipc.pipes
Win32 Named Pipe low-level ctypes bindings, constants, error codes, and safe handle primitives.
"""

import ctypes
from ctypes import wintypes
import threading

# Win32 Pipe Open Modes
PIPE_ACCESS_INBOUND = 0x00000001
PIPE_ACCESS_OUTBOUND = 0x00000002
PIPE_ACCESS_DUPLEX = 0x00000003

# Win32 Pipe Modes
PIPE_TYPE_BYTE = 0x00000000
PIPE_TYPE_MESSAGE = 0x00000004
PIPE_READMODE_BYTE = 0x00000000
PIPE_READMODE_MESSAGE = 0x00000002
PIPE_WAIT = 0x00000000
PIPE_NOWAIT = 0x00000001
PIPE_UNLIMITED_INSTANCES = 255

# Win32 Access & Creation Flags
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# Win32 Error Codes
ERROR_SUCCESS = 0
ERROR_BROKEN_PIPE = 109
ERROR_NO_DATA = 232
ERROR_PIPE_NOT_CONNECTED = 233
ERROR_PIPE_BUSY = 231
ERROR_PIPE_CONNECTED = 535
ERROR_PIPE_LISTENING = 536
ERROR_OPERATION_ABORTED = 995
ERROR_IO_PENDING = 997

# Standard IPC Error Codes for Control Server
ERR_BAD_SYNTAX = 4000
ERR_NO_AUDIO_SESSION = 4001
ERR_UNSUPPORTED_OS = 4002
ERR_INFERENCE_FAILED = 5001
ERR_GPU_OOM = 5002

# Default Pipe Names
DEFAULT_EVENTS_PIPE = r"\\.\pipe\honyakukun_events"
DEFAULT_CONTROL_PIPE = r"\\.\pipe\honyakukun_control"

kernel32 = ctypes.windll.kernel32

# Configure 64-bit argument and return types
kernel32.CreateNamedPipeW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.LPVOID
]
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE

kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
kernel32.ConnectNamedPipe.restype = wintypes.BOOL

kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
kernel32.DisconnectNamedPipe.restype = wintypes.BOOL

kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
    wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
    wintypes.HANDLE
]
kernel32.CreateFileW.restype = wintypes.HANDLE

kernel32.ReadFile.argtypes = [
    wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID
]
kernel32.ReadFile.restype = wintypes.BOOL

kernel32.WriteFile.argtypes = [
    wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID
]
kernel32.WriteFile.restype = wintypes.BOOL

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
kernel32.CancelIoEx.restype = wintypes.BOOL

kernel32.SetNamedPipeHandleState.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)
]
kernel32.SetNamedPipeHandleState.restype = wintypes.BOOL

kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
kernel32.WaitNamedPipeW.restype = wintypes.BOOL

kernel32.PeekNamedPipe.argtypes = [
    wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD)
]
kernel32.PeekNamedPipe.restype = wintypes.BOOL


class SafePipeHandle:
    """
    Thread-safe handle wrapper preventing double-close bugs on Windows / Python 3.13.
    Guarantees CancelIoEx is called before CloseHandle and CloseHandle is executed
    at most once, preventing handle recycling from corrupting internal Python semaphores.
    """
    def __init__(self, handle: int):
        self._handle = handle
        self._lock = threading.Lock()
        self._closed = False

    @property
    def raw_handle(self) -> int:
        return self._handle

    @property
    def is_valid(self) -> bool:
        return not self._closed and self._handle != INVALID_HANDLE_VALUE and self._handle is not None

    def cancel_io(self):
        with self._lock:
            if self.is_valid:
                kernel32.CancelIoEx(self._handle, None)

    def disconnect_and_close(self):
        with self._lock:
            if not self._closed and self._handle != INVALID_HANDLE_VALUE and self._handle is not None:
                self._closed = True
                h = self._handle
                self._handle = INVALID_HANDLE_VALUE
                kernel32.CancelIoEx(h, None)
                kernel32.DisconnectNamedPipe(h)
                kernel32.CloseHandle(h)

    def close(self):
        with self._lock:
            if not self._closed and self._handle != INVALID_HANDLE_VALUE and self._handle is not None:
                self._closed = True
                h = self._handle
                self._handle = INVALID_HANDLE_VALUE
                kernel32.CancelIoEx(h, None)
                kernel32.CloseHandle(h)
