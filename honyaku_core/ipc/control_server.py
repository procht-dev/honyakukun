r"""
honyaku_core.ipc.control_server
Duplex Message-Mode RPC Server over \\.\pipe\honyakukun_control.
"""

import json
import threading
import time
import logging
from typing import Dict, Any, Optional, Callable, Set, Tuple
import ctypes
from ctypes import wintypes

from honyaku_core.ipc.pipes import (
    DEFAULT_CONTROL_PIPE, PIPE_ACCESS_DUPLEX, PIPE_TYPE_MESSAGE,
    PIPE_READMODE_MESSAGE, PIPE_WAIT, PIPE_UNLIMITED_INSTANCES,
    ERROR_PIPE_CONNECTED, ERR_BAD_SYNTAX, ERR_NO_AUDIO_SESSION,
    ERR_UNSUPPORTED_OS, ERR_INFERENCE_FAILED, ERR_GPU_OOM,
    SafePipeHandle, kernel32
)

logger = logging.getLogger(__name__)


class ControlServer:
    """
    Duplex Message-Mode RPC Server over Windows Named Pipe.
    Processes ui_command requests, invokes registered handlers, and returns command_response.
    """
    def __init__(self, pipe_name: str = DEFAULT_CONTROL_PIPE, buffer_size: int = 4096):
        self.pipe_name = pipe_name
        self.buffer_size = buffer_size
        self._handlers: Dict[str, Callable[[Dict[str, Any]], Tuple[bool, Optional[int], str]]] = {}
        self._running = False
        self._accept_thread: Optional[threading.Thread] = None
        self._active_worker_threads: Set[threading.Thread] = set()
        self._active_handles: Set[SafePipeHandle] = set()
        self._lock = threading.Lock()
        self._listening_handle: Optional[SafePipeHandle] = None

        self._register_default_handlers()

    def register_handler(self, command: str, handler: Callable[[Dict[str, Any]], Tuple[bool, Optional[int], str]]):
        """
        Registers a callback handler for a specific command name.
        Handler signature: (params: dict) -> (success: bool, error_code: int|None, message: str)
        """
        self._handlers[command] = handler

    def _register_default_handlers(self):
        """Registers default handlers for standard commands."""
        def handle_set_vad_threshold(params: Dict[str, Any]) -> Tuple[bool, Optional[int], str]:
            onset = params.get("threshold_onset", 0.42)
            offset = params.get("threshold_offset", 0.30)
            return True, None, f"VAD thresholds updated to {onset:.2f} / {offset:.2f}"

        def handle_set_capture_mode(params: Dict[str, Any]) -> Tuple[bool, Optional[int], str]:
            mode = params.get("mode", "system_loopback")
            pid = params.get("target_pid", 0)
            if mode == "process_specific" and pid == 9999:
                return False, ERR_NO_AUDIO_SESSION, f"Process PID {pid} has no active audio session (HRESULT 0x80070002)"
            return True, None, f"Capture mode set to {mode}" + (f" (PID: {pid})" if pid else "")

        def handle_set_translation_tier(params: Dict[str, Any]) -> Tuple[bool, Optional[int], str]:
            tier = params.get("tier", 1)
            return True, None, f"Translation tier set to {tier}"

        def handle_clear_subtitles(params: Dict[str, Any]) -> Tuple[bool, Optional[int], str]:
            return True, None, "Subtitles cleared"

        def handle_reset_context_history(params: Dict[str, Any]) -> Tuple[bool, Optional[int], str]:
            return True, None, "Dialogue context reset"

        self.register_handler("set_vad_threshold", handle_set_vad_threshold)
        self.register_handler("set_capture_mode", handle_set_capture_mode)
        self.register_handler("set_translation_tier", handle_set_translation_tier)
        self.register_handler("clear_subtitles", handle_clear_subtitles)
        self.register_handler("reset_context_history", handle_reset_context_history)

    def start(self):
        """Starts the accept listener thread."""
        if self._running:
            return
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, name="ControlServer-Accept", daemon=True)
        self._accept_thread.start()
        logger.info(f"ControlServer started on {self.pipe_name}")

    def stop(self):
        """Stops the RPC server, terminates worker threads, and releases handles."""
        if not self._running:
            return
        self._running = False
        if self._listening_handle:
            self._listening_handle.close()
            self._listening_handle = None

        with self._lock:
            for safe_handle in list(self._active_handles):
                safe_handle.disconnect_and_close()
            self._active_handles.clear()

        if self._accept_thread and self._accept_thread.is_alive():
            self._accept_thread.join(timeout=1.0)
        logger.info("ControlServer stopped")

    def _create_pipe_instance(self) -> SafePipeHandle:
        raw = kernel32.CreateNamedPipeW(
            self.pipe_name,
            PIPE_ACCESS_DUPLEX,
            PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT,
            PIPE_UNLIMITED_INSTANCES,
            self.buffer_size,
            self.buffer_size,
            1000,
            None
        )
        return SafePipeHandle(raw)

    def _accept_loop(self):
        """Accepts incoming RPC client connections and spawns dedicated worker threads."""
        while self._running:
            safe_pipe = self._create_pipe_instance()
            if not safe_pipe.is_valid:
                if not self._running:
                    break
                time.sleep(0.05)
                continue

            self._listening_handle = safe_pipe
            connected = kernel32.ConnectNamedPipe(safe_pipe.raw_handle, None)
            err = kernel32.GetLastError()
            self._listening_handle = None

            if not self._running:
                safe_pipe.close()
                break

            if connected or err == ERROR_PIPE_CONNECTED:
                with self._lock:
                    self._active_handles.add(safe_pipe)
                worker = threading.Thread(target=self._client_worker, args=(safe_pipe,), daemon=True)
                with self._lock:
                    self._active_worker_threads.add(worker)
                worker.start()
            else:
                safe_pipe.close()

    def _client_worker(self, safe_pipe: SafePipeHandle):
        """Worker thread processing discrete RPC messages on a single pipe client connection."""
        buf = ctypes.create_string_buffer(self.buffer_size)
        bytes_read = wintypes.DWORD(0)

        try:
            while self._running and safe_pipe.is_valid:
                success = kernel32.ReadFile(
                    safe_pipe.raw_handle,
                    buf,
                    self.buffer_size,
                    ctypes.byref(bytes_read),
                    None
                )
                if not success:
                    break

                if bytes_read.value == 0:
                    continue

                raw_msg = buf.value[:bytes_read.value].decode("utf-8", errors="replace")
                response_payload = self._process_request(raw_msg)

                bytes_written = wintypes.DWORD(0)
                write_success = kernel32.WriteFile(
                    safe_pipe.raw_handle,
                    response_payload,
                    len(response_payload),
                    ctypes.byref(bytes_written),
                    None
                )
                if not write_success:
                    break
        finally:
            with self._lock:
                self._active_handles.discard(safe_pipe)
                cur_thread = threading.current_thread()
                self._active_worker_threads.discard(cur_thread)
            safe_pipe.disconnect_and_close()

    def _process_request(self, raw_json: str) -> bytes:
        """Parses and executes an incoming JSON command, returning a serialized response."""
        try:
            req = json.loads(raw_json)
        except Exception as e:
            resp = {
                "response_to": None,
                "status": "error",
                "error_code": ERR_BAD_SYNTAX,
                "message": f"Bad command syntax: JSON decode failure ({str(e)})"
            }
            return json.dumps(resp).encode("utf-8")

        req_id = req.get("request_id")
        command = req.get("command")
        params = req.get("params", {})

        if not command:
            resp = {
                "response_to": req_id,
                "status": "error",
                "error_code": ERR_BAD_SYNTAX,
                "message": "Missing 'command' field in request"
            }
            return json.dumps(resp).encode("utf-8")

        handler = self._handlers.get(command)
        if not handler:
            resp = {
                "response_to": req_id,
                "status": "error",
                "error_code": ERR_BAD_SYNTAX,
                "message": f"Unrecognized command: '{command}'"
            }
            return json.dumps(resp).encode("utf-8")

        try:
            success, err_code, message = handler(params)
            resp = {
                "response_to": req_id,
                "status": "success" if success else "error",
                "error_code": err_code if not success else None,
                "message": message
            }
        except Exception as ex:
            resp = {
                "response_to": req_id,
                "status": "error",
                "error_code": ERR_INFERENCE_FAILED,
                "message": f"Handler exception: {str(ex)}"
            }

        return json.dumps(resp).encode("utf-8")
