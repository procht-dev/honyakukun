"""
honyaku_core.audio.vad
Silero VAD v5 ONNX Voice Activity Detector with Dual-Threshold Hysteresis.
Operates on 32ms frames (512 samples @ 16kHz float32) with pure NumPy inference.
"""

from __future__ import annotations
import os
import logging
from pathlib import Path
from typing import Tuple, Optional
import numpy as np
import onnxruntime as ort

logger = logging.getLogger(__name__)

DEFAULT_MODEL_PATH = Path.home() / ".cache" / "torch" / "hub" / "snakers4_silero-vad_master" / "src" / "silero_vad" / "data" / "silero_vad.onnx"


class SileroVAD:
    """Low-level stateful ONNX session wrapper for Silero VAD v5."""

    def __init__(self, model_path: Optional[str | Path] = None, force_cpu: bool = True):
        self.model_path = self._resolve_model_path(model_path)
        self.sample_rate = 16000
        self.context_size = 64  # 64 samples context required by Silero v5 at 16kHz
        self.sr_array = np.array(self.sample_rate, dtype=np.int64)

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        providers = ['CPUExecutionProvider'] if force_cpu else ['CPUExecutionProvider']
        logger.info(f"Loading Silero VAD ONNX model from: {self.model_path}")
        self.session = ort.InferenceSession(str(self.model_path), sess_options=opts, providers=providers)

        self._state: np.ndarray = np.zeros((2, 1, 128), dtype=np.float32)
        self._context: np.ndarray = np.zeros((1, self.context_size), dtype=np.float32)
        self.reset_states()

    def _resolve_model_path(self, path: Optional[str | Path]) -> Path:
        if path and Path(path).is_file():
            return Path(path)
        env_path = os.environ.get("HONYAKU_SILERO_VAD_PATH")
        if env_path and Path(env_path).is_file():
            return Path(env_path)
        if DEFAULT_MODEL_PATH.is_file():
            return DEFAULT_MODEL_PATH
        # Check relative project models directory
        proj_model = Path(__file__).resolve().parents[2] / "models" / "silero_vad.onnx"
        if proj_model.is_file():
            return proj_model
        raise FileNotFoundError(
            f"Silero VAD v5 ONNX model not found. Checked: {path}, {env_path}, {DEFAULT_MODEL_PATH}, {proj_model}"
        )

    def reset_states(self, batch_size: int = 1) -> None:
        """Reset RNN hidden state and preceding context buffer."""
        self._state = np.zeros((2, batch_size, 128), dtype=np.float32)
        self._context = np.zeros((batch_size, self.context_size), dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        """
        Run inference on a single 32ms audio frame (512 samples @ 16kHz float32).
        Returns probability of speech [0.0, 1.0].
        """
        if frame.ndim == 1:
            frame_2d = frame[np.newaxis, :]
        elif frame.ndim == 2:
            frame_2d = frame
        else:
            raise ValueError(f"Invalid frame shape: {frame.shape}, expected (512,) or (1, 512)")

        if frame_2d.shape[1] != 512:
            raise ValueError(f"Expected 512 samples (32ms @ 16kHz), received {frame_2d.shape[1]}")

        # Prepend 64-sample context -> 576 samples input
        inp = np.concatenate([self._context, frame_2d], axis=1).astype(np.float32)

        ort_inputs = {
            'input': inp,
            'state': self._state,
            'sr': self.sr_array
        }

        out, new_state = self.session.run(None, ort_inputs)
        self._state = new_state
        self._context = frame_2d[:, -self.context_size:]
        return float(out[0, 0])


class VoiceActivityDetector:
    """
    High-level Voice Activity Detector with Dual-Threshold Hysteresis.
    - Onset threshold: 0.42 (must exceed for 3 consecutive frames).
    - Offset threshold: 0.30 (must remain below for 350ms / 11 frames).
    - Auto-reset state: triggered after > 2.0s continuous silence.
    """

    def __init__(
        self,
        model_path: Optional[str | Path] = None,
        onset_threshold: float = 0.42,
        offset_threshold: float = 0.30,
        onset_frames: int = 3,
        offset_silence_ms: float = 350.0,
        silence_reset_gap_s: float = 2.0,
        mock: bool = False
    ):
        self.onset_threshold = onset_threshold
        self.offset_threshold = offset_threshold
        self.onset_frames = onset_frames
        self.offset_frames = int(round(offset_silence_ms / 32.0))  # 350ms / 32ms = 11 frames
        self.reset_silence_frames = int(round((silence_reset_gap_s * 1000.0) / 32.0))  # 63 frames

        self.mock = mock
        self.vad = None if mock else SileroVAD(model_path=model_path)

        # State tracking
        self.is_speech: bool = False
        self.consecutive_onset_count: int = 0
        self.consecutive_offset_count: int = 0
        self.consecutive_silence_count: int = 0

    def set_thresholds(self, onset: Optional[float] = None, offset: Optional[float] = None) -> None:
        """Update hysteresis thresholds dynamically (e.g. via Named Pipe RPC)."""
        if onset is not None:
            if not 0.0 <= onset <= 1.0:
                raise ValueError(f"Onset threshold must be in [0, 1], got {onset}")
            self.onset_threshold = onset
        if offset is not None:
            if not 0.0 <= offset <= 1.0:
                raise ValueError(f"Offset threshold must be in [0, 1], got {offset}")
            self.offset_threshold = offset
        if self.offset_threshold > self.onset_threshold:
            raise ValueError(f"Offset threshold ({self.offset_threshold}) cannot exceed onset threshold ({self.onset_threshold})")
        logger.info(f"Updated VAD thresholds: onset={self.onset_threshold:.2f}, offset={self.offset_threshold:.2f}")

    def reset(self) -> None:
        """Explicitly reset state tracker and model RNN hidden state."""
        self.is_speech = False
        self.consecutive_onset_count = 0
        self.consecutive_offset_count = 0
        self.consecutive_silence_count = 0
        if self.vad is not None:
            self.vad.reset_states()

    def process_frame(self, frame: np.ndarray) -> Tuple[float, bool]:
        """
        Process a 32ms clean audio frame (512 samples @ 16kHz float32).
        Returns:
            probability: float in [0.0, 1.0]
            is_speech: bool (current hysteresis state)
        """
        if self.mock:
            # Synthetic energy gate mock for tests
            rms = float(np.sqrt(np.mean(frame ** 2)))
            prob = min(1.0, rms * 10.0)
        else:
            assert self.vad is not None
            prob = self.vad(frame)

        if not self.is_speech:
            if prob >= self.onset_threshold:
                self.consecutive_onset_count += 1
                if self.consecutive_onset_count >= self.onset_frames:
                    self.is_speech = True
                    self.consecutive_offset_count = 0
                    self.consecutive_silence_count = 0
            else:
                self.consecutive_onset_count = 0
                self.consecutive_silence_count += 1
                if self.consecutive_silence_count >= self.reset_silence_frames:
                    if self.vad is not None:
                        self.vad.reset_states()
                    self.consecutive_silence_count = 0
        else:
            self.consecutive_silence_count = 0
            if prob < self.offset_threshold:
                self.consecutive_offset_count += 1
                if self.consecutive_offset_count >= self.offset_frames:
                    self.is_speech = False
                    self.consecutive_onset_count = 0
                    self.consecutive_offset_count = 0
            else:
                self.consecutive_offset_count = 0

        return prob, self.is_speech
