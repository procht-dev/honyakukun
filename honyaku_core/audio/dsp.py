"""
honyaku_core.audio.dsp
High-performance DSP conditioning and stream normalization for Project Honyakukun.
- Dialogue-boosted 5.1 multichannel downmixing (Center +3dB, LFE 0.0)
- Stereo downmixing ((L + R) / 2.0)
- 80Hz 4th-order Butterworth High-Pass Filter with persistent SOS state
- SIMD polyphase sinc resampling (48kHz/44.1kHz -> 16kHz mono float32)
- Clean frame generation (16kHz mono float32, 512 samples per frame, [-1.0, 1.0])
"""

from __future__ import annotations
import math
import logging
from typing import List, Optional, Tuple, Union
import numpy as np
import scipy.signal as sps

try:
    import soxr
    _HAS_SOXR = True
except ImportError:
    _HAS_SOXR = False

logger = logging.getLogger(__name__)


class DSPPreprocessor:
    """
    Real-time audio preprocessor conditioning captured hardware audio for Silero VAD and Whisper.
    """

    # 5.1 Surround channel ordering: Left, Right, Center, LFE, Surround Left, Surround Right
    # Formula: M[n] = (0.707*L + 0.707*R + 1.414*C + 0.0*LFE + 0.5*Ls + 0.5*Rs) / 3.828
    SURROUND_51_WEIGHTS = np.array([0.707, 0.707, 1.414, 0.0, 0.5, 0.5], dtype=np.float32) / 3.828

    def __init__(
        self,
        in_rate: int = 48000,
        num_channels: int = 2,
        target_rate: int = 16000,
        frame_size: int = 512,
        resampler_quality: str = 'HQ'
    ):
        self.in_rate = in_rate
        self.num_channels = num_channels
        self.target_rate = target_rate
        self.frame_size = frame_size
        self.resampler_quality = resampler_quality

        # 1. 80Hz 4th-order Butterworth High-Pass Filter in SOS (Second-Order Sections) format
        # Designed at in_rate to eliminate sub-bass rumbles before decimation
        self.sos = sps.butter(4, 80.0, btype='highpass', fs=in_rate, output='sos').astype(np.float32)
        # Persistent state for Direct Form II Transposed biquad sections (shape: (n_sections, 2))
        self._filter_state = sps.sosfilt_zi(self.sos).astype(np.float32) * 0.0

        # 2. Resampler Initialization
        self._soxr_stream = None
        if self.in_rate != self.target_rate:
            if _HAS_SOXR:
                self._soxr_stream = soxr.ResampleStream(
                    self.in_rate, self.target_rate, 1, dtype='float32', quality=resampler_quality
                )
            else:
                logger.warning("soxr not installed; falling back to scipy.signal.resample_poly")

        # 3. FIFO sample accumulator for clean 16kHz frames
        self._pcm_buffer = np.zeros(0, dtype=np.float32)

    def downmix(self, audio: np.ndarray) -> np.ndarray:
        """
        Downmixes multi-channel audio to mono float32.
        Accepts 2D array of shape (frames, channels) or 1D flat interleaved array.
        """
        if audio.size > 0 and not np.all(np.isfinite(audio)):
            audio = np.nan_to_num(audio, copy=False, nan=0.0, posinf=1.0, neginf=-1.0)

        if audio.ndim == 1:
            if self.num_channels > 1:
                audio = audio.reshape(-1, self.num_channels)
            else:
                return audio.astype(np.float32, copy=False)

        num_ch = audio.shape[1]
        if num_ch == 6:
            # 5.1 surround: Center +3dB, zero LFE, attenuated surrounds
            return np.dot(audio, self.SURROUND_51_WEIGHTS).astype(np.float32)
        elif num_ch == 2:
            # Stereo downmix: (L + R) / 2
            return ((audio[:, 0] + audio[:, 1]) * 0.5).astype(np.float32)
        elif num_ch == 1:
            return audio[:, 0].astype(np.float32)
        else:
            return np.mean(audio, axis=1).astype(np.float32)

    def filter_hpf(self, mono_audio: np.ndarray) -> np.ndarray:
        """
        Applies 80Hz 4th-order Butterworth filter preserving state across consecutive blocks.
        """
        if mono_audio.size == 0:
            return np.zeros(0, dtype=np.float32)
        if not np.all(np.isfinite(self._filter_state)):
            self._filter_state.fill(0.0)
        if not np.all(np.isfinite(mono_audio)):
            mono_audio = np.nan_to_num(mono_audio, copy=False, nan=0.0, posinf=1.0, neginf=-1.0)
        filtered, self._filter_state = sps.sosfilt(self.sos, mono_audio, zi=self._filter_state)
        if not np.all(np.isfinite(self._filter_state)):
            self._filter_state.fill(0.0)
        return filtered.astype(np.float32, copy=False)

    def resample(self, audio: np.ndarray, last: bool = False) -> np.ndarray:
        """
        Resamples mono audio to target_rate (16kHz).
        Maintains filter delay-line state across calls.
        """
        if self.in_rate == self.target_rate:
            return audio.astype(np.float32, copy=False)

        if self._soxr_stream is not None:
            # libsoxr SIMD polyphase sinc resampler
            audio_f32 = np.ascontiguousarray(audio, dtype=np.float32)
            return self._soxr_stream.resample_chunk(audio_f32, last=last)
        else:
            # Fallback polyphase resampling via scipy.signal
            if audio.size == 0:
                return np.zeros(0, dtype=np.float32)
            gcd = math.gcd(self.target_rate, self.in_rate)
            up = self.target_rate // gcd
            down = self.in_rate // gcd
            resampled = sps.resample_poly(audio, up, down).astype(np.float32)
            return resampled

    def process(self, raw_audio: np.ndarray, last: bool = False) -> List[np.ndarray]:
        """
        Executes complete DSP chain on incoming audio packet:
        Downmix -> 80Hz HPF -> Resample -> Peak Clip [-1.0, 1.0] -> Frame Accumulation.
        Returns list of 512-sample clean float32 frames.
        """
        if raw_audio.size == 0 and not last:
            return []

        # Sanitize non-finite values (NaN, Inf) before processing
        if raw_audio.size > 0 and not np.all(np.isfinite(raw_audio)):
            raw_audio = np.nan_to_num(raw_audio, copy=False, nan=0.0, posinf=1.0, neginf=-1.0)

        # 1. Downmix
        mono = self.downmix(raw_audio)

        # 2. 80Hz HPF with persistent filter state
        filtered = self.filter_hpf(mono)

        # 3. Resample to 16kHz
        resampled = self.resample(filtered, last=last)

        # 4. Clip bounds to [-1.0, 1.0]
        if resampled.size > 0:
            np.clip(resampled, -1.0, 1.0, out=resampled)
            self._pcm_buffer = np.concatenate([self._pcm_buffer, resampled])

        # 5. Extract 512-sample (32ms) clean frames
        frames: List[np.ndarray] = []
        while len(self._pcm_buffer) >= self.frame_size:
            frames.append(self._pcm_buffer[:self.frame_size].copy())
            self._pcm_buffer = self._pcm_buffer[self.frame_size:]

        return frames

    def reset_state(self) -> None:
        """Resets all filter states, delay lines, and FIFO buffers."""
        self._filter_state = sps.sosfilt_zi(self.sos).astype(np.float32) * 0.0
        if self._soxr_stream is not None:
            self._soxr_stream = soxr.ResampleStream(
                self.in_rate, self.target_rate, 1, dtype='float32', quality=self.resampler_quality
            )
        self._pcm_buffer = np.zeros(0, dtype=np.float32)
