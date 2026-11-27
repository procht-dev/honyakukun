r"""
honyaku_core.ipc.events_publisher
Simplex NDJSON Event Broadcaster over \\.\pipe\honyakukun_events.
"""

import json
import queue
import threading
import time
import logging
from typing import Dict, Any, Optional, Set, List
import ctypes
from ctypes import wintypes

from honyaku_core.ipc.pipes import (
    DEFAULT_EVENTS_PIPE, PIPE_ACCESS_OUTBOUND, PIPE_TYPE_BYTE, PIPE_WAIT,
    PIPE_UNLIMITED_INSTANCES, ERROR_PIPE_CONNECTED, ERROR_BROKEN_PIPE,
    ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED, SafePipeHandle, kernel32
)

logger = logging.getLogger(__name__)


class EventsPublisher:
    """
    Simplex NDJSON Event Broadcaster over Windows Named Pipe.
    Emits transcription_interim, transcription_final, vad_state, and system_status.
    """
    def __init__(self, pipe_name: str = DEFAULT_EVENTS_PIPE, max_queue_size: int = 256, buffer_size: int = 65536):
        self.pipe_name = pipe_name
        self.max_queue_size = max_queue_size
        self.buffer_size = buffer_size
        self._event_queue: queue.Queue = queue.Queue(maxsize=max_queue_size)
        self._connected_clients: Set[SafePipeHandle] = set()
        self._clients_lock = threading.Lock()
        self._running = False
        self._accept_thread: Optional[threading.Thread] = None
        self._broadcast_thread: Optional[threading.Thread] = None
        self._listening_handle: Optional[SafePipeHandle] = None
        self._dropped_events_count = 0

    @property
    def active_client_count(self) -> int:
        with self._clients_lock:
            return len(self._connected_clients)

    @property
    def dropped_events_count(self) -> int:
        return self._dropped_events_count

    def start(self):
        """Starts accept listener and broadcast worker threads."""
        if self._running:
            return
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, name="EventsPublisher-Accept", daemon=True)
        self._broadcast_thread = threading.Thread(target=self._broadcast_loop, name="EventsPublisher-Broadcast", daemon=True)
        self._accept_thread.start()
        self._broadcast_thread.start()
        logger.info(f"EventsPublisher started on {self.pipe_name}")

    def stop(self):
        """Stops server, disconnects all clients, cancels pending I/O, and closes handles."""
        if not self._running:
            return
        self._running = False
        
        # Wake up broadcast loop
        try:
            self._event_queue.put_nowait(None)
        except queue.Full:
            pass

        # Cancel pending accept
        if self._listening_handle:
            self._listening_handle.close()
            self._listening_handle = None

        # Disconnect and close all connected client pipes
        with self._clients_lock:
            for safe_handle in list(self._connected_clients):
                safe_handle.disconnect_and_close()
            self._connected_clients.clear()

        if self._accept_thread and self._accept_thread.is_alive():
            self._accept_thread.join(timeout=1.0)
        if self._broadcast_thread and self._broadcast_thread.is_alive():
            self._broadcast_thread.join(timeout=1.0)
        logger.info("EventsPublisher stopped")

    def publish(self, event_data: Dict[str, Any]) -> bool:
        """
        Thread-safe non-blocking event dispatch.
        Serializes dict to NDJSON line. Drops packet gracefully if queue is full.
        """
        if not self._running:
            return False
        
        try:
            payload = (json.dumps(event_data, ensure_ascii=False) + "\n").encode("utf-8")
            self._event_queue.put_nowait(payload)
            return True
        except queue.Full:
            self._dropped_events_count += 1
            # Evict oldest item to maintain real-time subtitle freshness
            try:
                self._event_queue.get_nowait()
                self._event_queue.put_nowait(payload)
                return True
            except (queue.Empty, queue.Full):
                return False

    def _create_pipe_instance(self) -> SafePipeHandle:
        raw = kernel32.CreateNamedPipeW(
            self.pipe_name,
            PIPE_ACCESS_OUTBOUND,
            PIPE_TYPE_BYTE | PIPE_WAIT,
            PIPE_UNLIMITED_INSTANCES,
            self.buffer_size,
            self.buffer_size,
            1000,
            None
        )
        return SafePipeHandle(raw)

    def _accept_loop(self):
        """Accept loop creating new pipe instances to await incoming client connections."""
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
                with self._clients_lock:
                    self._connected_clients.add(safe_pipe)
                logger.debug(f"New client connected to {self.pipe_name} (Total: {len(self._connected_clients)})")
            else:
                safe_pipe.close()

    def _broadcast_loop(self):
        """Worker loop reading serialized events and fanning out to all active clients."""
        while self._running:
            try:
                payload = self._event_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            if payload is None or not self._running:
                break

            with self._clients_lock:
                dead_handles: List[SafePipeHandle] = []
                for safe_handle in list(self._connected_clients):
                    if not safe_handle.is_valid:
                        dead_handles.append(safe_handle)
                        continue

                    bytes_written = wintypes.DWORD(0)
                    success = kernel32.WriteFile(
                        safe_handle.raw_handle,
                        payload,
                        len(payload),
                        ctypes.byref(bytes_written),
                        None
                    )
                    if not success:
                        err = kernel32.GetLastError()
                        if err in (ERROR_BROKEN_PIPE, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED):
                            dead_handles.append(safe_handle)

                # Prune disconnected clients
                for safe_handle in dead_handles:
                    self._connected_clients.discard(safe_handle)
                    safe_handle.disconnect_and_close()
