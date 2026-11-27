r"""
honyaku_core.ipc
Dual Windows Named Pipe IPC Subsystem for Honyakukun.
Exports:
- EventsPublisher: Simplex NDJSON broadcaster on \\.\pipe\honyakukun_events
- ControlServer: Duplex message-mode RPC server on \\.\pipe\honyakukun_control
- SafePipeHandle, constants, and error codes from pipes module
"""

from honyaku_core.ipc.pipes import (
    DEFAULT_EVENTS_PIPE,
    DEFAULT_CONTROL_PIPE,
    SafePipeHandle,
    ERR_BAD_SYNTAX,
    ERR_NO_AUDIO_SESSION,
    ERR_UNSUPPORTED_OS,
    ERR_INFERENCE_FAILED,
    ERR_GPU_OOM,
)
from honyaku_core.ipc.events_publisher import EventsPublisher
from honyaku_core.ipc.control_server import ControlServer

__all__ = [
    "DEFAULT_EVENTS_PIPE",
    "DEFAULT_CONTROL_PIPE",
    "SafePipeHandle",
    "EventsPublisher",
    "ControlServer",
    "ERR_BAD_SYNTAX",
    "ERR_NO_AUDIO_SESSION",
    "ERR_UNSUPPORTED_OS",
    "ERR_INFERENCE_FAILED",
    "ERR_GPU_OOM",
]
