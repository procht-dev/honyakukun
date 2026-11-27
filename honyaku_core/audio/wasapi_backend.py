"""
honyaku_core.audio.wasapi_backend
ctypes bridge to native/wasapi_capture.dll with 0x80070002 backoff handling
and graceful mock/fallback mode for tests and non-Windows environments.
"""

from __future__ import annotations
import os
import sys
import time
import ctypes
import logging
from pathlib import Path
from typing import Optional, Tuple
import numpy as np

logger = logging.getLogger(__name__)

# Constants
CAPTURE_MODE_SHARED = 0
CAPTURE_MODE_PROCESS = 1
ERROR_FILE_NOT_FOUND_HRESULT = 0x80070002  # HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND)
STATUS_SUCCESS = 0

DEFAULT_SAMPLE_RATE = 48000
DEFAULT_CHANNELS = 2  # stereo


class WasapiCaptureError(Exception):
    """Base exception for WASAPI capture engine failures."""
    pass


class WasapiSessionNotFoundError(WasapiCaptureError):
    """Raised when target process audio session is inactive (0x80070002)."""
    pass


class WasapiInitializationError(WasapiCaptureError):
    """Raised when capture engine fails to initialize."""
    pass


def is_session_not_found(error_code: int) -> bool:
    """Check if HRESULT corresponds to 0x80070002 (signed or unsigned)."""
    return (error_code & 0xFFFFFFFF) == ERROR_FILE_NOT_FOUND_HRESULT


class WasapiCapture:
    """
    Production ctypes wrapper for native/wasapi_capture.dll.
    Automatically switches to mock mode if DLL is unavailable or mock=True.
    """

    def __init__(self, dll_path: Optional[str | Path] = None, mock: bool = False):
        self.sample_rate = DEFAULT_SAMPLE_RATE
        self.channels = DEFAULT_CHANNELS
        self.bits_per_sample = 32
        self.capture_mode = CAPTURE_MODE_SHARED
        self.active_mode = CAPTURE_MODE_SHARED
        self.target_pid = 0
        self.is_active = False
        self.is_mock = mock
        self._dll: Optional[ctypes.CDLL] = None

        if not self.is_mock:
            resolved_dll = self._find_dll(dll_path)
            if resolved_dll is not None and sys.platform == "win32":
                try:
                    self._dll = ctypes.cdll.LoadLibrary(str(resolved_dll))
                    self._bind_functions()
                    logger.info(f"Loaded WASAPI capture DLL from: {resolved_dll}")
                except Exception as e:
                    logger.warning(f"Failed to load WASAPI DLL ({e}). Falling back to mock capture engine.")
                    self.is_mock = True
            else:
                logger.info("WASAPI capture DLL not found or platform is non-Windows. Using mock capture engine.")
                self.is_mock = True

    @property
    def is_capturing(self) -> bool:
        return self.is_active

    def _find_dll(self, explicit_path: Optional[str | Path]) -> Optional[Path]:
        if explicit_path and Path(explicit_path).is_file():
            return Path(explicit_path)

        env_path = os.environ.get("HONYAKU_WASAPI_DLL_PATH")
        if env_path and Path(env_path).is_file():
            return Path(env_path)

        candidates = [
            Path("native/wasapi_capture.dll"),
            Path("native/build/Release/wasapi_capture.dll"),
            Path("native/build/wasapi_capture.dll"),
            Path(__file__).resolve().parents[2] / "native" / "wasapi_capture.dll",
            Path(__file__).resolve().parents[2] / "native" / "build" / "Release" / "wasapi_capture.dll",
        ]
        for c in candidates:
            if c.is_file():
                return c.resolve()
        return None

    def _bind_functions(self) -> None:
        assert self._dll is not None
        # int InitCaptureEngine(int captureMode, unsigned long targetPid)
        self._dll.InitCaptureEngine.argtypes = [ctypes.c_int, ctypes.c_ulong]
        self._dll.InitCaptureEngine.restype = ctypes.c_int

        # int ReadRingBuffer(float* destBuffer, int maxFrames, int* framesRead)
        self._dll.ReadRingBuffer.argtypes = [
            ctypes.POINTER(ctypes.c_float),
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int)
        ]
        self._dll.ReadRingBuffer.restype = ctypes.c_int

        # void TerminateCaptureEngine()
        self._dll.TerminateCaptureEngine.argtypes = []
        self._dll.TerminateCaptureEngine.restype = None

        # int GetCaptureAudioFormat(int* sampleRate, int* channels, int* bitsPerSample)
        self._dll.GetCaptureAudioFormat.argtypes = [
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int)
        ]
        self._dll.GetCaptureAudioFormat.restype = ctypes.c_int

        # int GetActiveCaptureMode()
        self._dll.GetActiveCaptureMode.argtypes = []
        self._dll.GetActiveCaptureMode.restype = ctypes.c_int

        # unsigned long GetDroppedFramesCount()
        self._dll.GetDroppedFramesCount.argtypes = []
        self._dll.GetDroppedFramesCount.restype = ctypes.c_ulong

    def init_capture(
        self,
        capture_mode: int = CAPTURE_MODE_SHARED,
        target_pid: int = 0,
        max_retries: int = 10,
        initial_delay_s: float = 0.2,
        max_delay_s: float = 1.0,
        fallback_to_shared: bool = True
    ) -> bool:
        """
        Initialize WASAPI capture with exponential backoff on 0x80070002.
        Falls back to Shared Loopback if process capture retries are exhausted.
        """
        self.capture_mode = capture_mode
        self.target_pid = target_pid

        if self.is_mock:
            logger.info(f"[MOCK] Initialized capture engine (mode={capture_mode}, pid={target_pid})")
            self.is_active = True
            self.active_mode = capture_mode
            return True

        assert self._dll is not None

        if capture_mode == CAPTURE_MODE_PROCESS:
            current_delay = initial_delay_s
            last_hr = 0
            for attempt in range(max_retries):
                res = self._dll.InitCaptureEngine(ctypes.c_int(capture_mode), ctypes.c_ulong(target_pid))
                if res == STATUS_SUCCESS:
                    self.is_active = True
                    self._query_audio_format()
                    if capture_mode == CAPTURE_MODE_PROCESS and self.active_mode == CAPTURE_MODE_SHARED:
                        logger.warning(
                            f"Process loopback for PID {target_pid} unavailable or fell back; "
                            f"active capture mode is Shared Device Loopback."
                        )
                    else:
                        logger.info(f"Process loopback capture initialized for PID {target_pid} on attempt {attempt + 1}")
                    return True
                last_hr = res
                if is_session_not_found(res):
                    logger.warning(
                        f"Target PID {target_pid} has no active audio session (0x80070002). "
                        f"Retrying in {current_delay:.2f}s (attempt {attempt + 1}/{max_retries})..."
                    )
                    time.sleep(current_delay)
                    current_delay = min(current_delay * 2.0, max_delay_s)
                else:
                    raise WasapiInitializationError(f"InitCaptureEngine failed with HRESULT: {hex(res & 0xFFFFFFFF)}")

            if fallback_to_shared:
                logger.warning("Process loopback retries exhausted. Falling back to Shared Device Loopback...")
                res_shared = self._dll.InitCaptureEngine(ctypes.c_int(CAPTURE_MODE_SHARED), ctypes.c_ulong(0))
                if res_shared == STATUS_SUCCESS:
                    self.capture_mode = CAPTURE_MODE_SHARED
                    self.is_active = True
                    self._query_audio_format()
                    logger.info("Fell back to Shared Device Loopback successfully.")
                    return True
                raise WasapiInitializationError(f"Fallback to shared loopback failed: {hex(res_shared & 0xFFFFFFFF)}")
            else:
                raise WasapiSessionNotFoundError(f"PID {target_pid} audio session not found (0x80070002)")
        else:
            res = self._dll.InitCaptureEngine(ctypes.c_int(CAPTURE_MODE_SHARED), ctypes.c_ulong(0))
            if res != STATUS_SUCCESS:
                raise WasapiInitializationError(f"Shared capture initialization failed: {hex(res & 0xFFFFFFFF)}")
            self.is_active = True
            self._query_audio_format()
            logger.info(f"Shared loopback capture initialized successfully (mode={self.active_mode}).")
            return True

    def start(self, capture_mode: int = CAPTURE_MODE_SHARED, target_pid: int = 0) -> Tuple[int, int, int]:
        """
        Starts capture engine.
        Returns: (sample_rate, channels, active_mode)
        """
        self.init_capture(capture_mode=capture_mode, target_pid=target_pid)
        return (self.sample_rate, self.channels, self.active_mode)

    def _query_audio_format(self) -> None:
        if self._dll is not None and self.is_active and not self.is_mock:
            sr = ctypes.c_int()
            ch = ctypes.c_int()
            bps = ctypes.c_int()
            self._dll.GetCaptureAudioFormat(ctypes.byref(sr), ctypes.byref(ch), ctypes.byref(bps))
            self.sample_rate = sr.value if sr.value > 0 else DEFAULT_SAMPLE_RATE
            self.channels = ch.value if ch.value > 0 else DEFAULT_CHANNELS
            self.bits_per_sample = bps.value if bps.value > 0 else 32
            self.active_mode = self._dll.GetActiveCaptureMode()

    def read_frames(self, max_frames: int = 480, reshape_2d: bool = True) -> np.ndarray:
        """
        Read up to max_frames from the lock-free SPSC ring buffer.
        Returns:
            np.ndarray: float32 array. Shape is (frames_read, channels) if reshape_2d=True,
                        or flat 1D array of length frames_read * channels if reshape_2d=False.
        """
        if not self.is_active:
            return np.zeros((0, self.channels) if reshape_2d else 0, dtype=np.float32)

        if self.is_mock:
            # Return silence
            silence = np.zeros((max_frames, self.channels) if reshape_2d else max_frames * self.channels, dtype=np.float32)
            return silence

        assert self._dll is not None
        dest_buffer = np.zeros(max_frames * self.channels, dtype=np.float32)
        dest_ptr = dest_buffer.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        frames_read = ctypes.c_int(0)

        res = self._dll.ReadRingBuffer(dest_ptr, ctypes.c_int(max_frames), ctypes.byref(frames_read))
        if res != STATUS_SUCCESS or frames_read.value == 0:
            return np.zeros((0, self.channels) if reshape_2d else 0, dtype=np.float32)

        actual_floats = frames_read.value * self.channels
        data = dest_buffer[:actual_floats]
        if reshape_2d:
            return data.reshape(frames_read.value, self.channels)
        return data

    def get_dropped_frames(self) -> int:
        """Query total number of audio frames dropped due to buffer overrun."""
        if not self.is_mock and self._dll is not None:
            return int(self._dll.GetDroppedFramesCount())
        return 0

    def terminate(self) -> None:
        """Safely terminate capture engine and release COM/MMCSS resources."""
        if self.is_active:
            if not self.is_mock and self._dll is not None:
                self._dll.TerminateCaptureEngine()
            self.is_active = False
            logger.info("Capture engine terminated.")

    def stop(self) -> None:
        """Alias for terminate()."""
        self.terminate()

    def __enter__(self) -> WasapiCapture:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.terminate()

    def __del__(self) -> None:
        self.terminate()


# Alias for compatibility with Explorer 1 interface
WasapiBackend = WasapiCapture
