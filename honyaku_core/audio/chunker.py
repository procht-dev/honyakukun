"""
honyaku_core.audio.chunker
Bounded-Dynamic Speech Chunking State Machine for Project Honyakukun.
- Pre-pad: 180ms rolling buffer.
- Post-pad: 200ms attached to finalized chunks.
- Speech Onset: P(speech) >= 0.42 for 3 consecutive frames.
- Natural Pause split: P(speech) < 0.30 for >= 350ms (min duration 0.3s).
- Hard ceiling cutoff: Utterance >= 3.5s executes Energy-Valley Split in preceding 1.0s.
- Interim streaming trigger: Utterance > 2.0s emits interim hypotheses at 500ms intervals.
- Anti-hallucination guardrails: Rejection on RMS < -45 dBFS or mean probability < 0.35.
"""

from __future__ import annotations
import math
import logging
from dataclasses import dataclass
from collections import deque
from typing import List, Optional, Tuple
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class SpeechChunk:
    """Represents a bounded audio utterance ready for neural processing."""
    timestamp_ms: float
    duration_ms: float
    audio_data: np.ndarray  # 1D float32 array @ 16kHz [-1.0, 1.0]
    is_final: bool          # True for finalized chunks triggering Stage 1 + Stage 2
    is_interim: bool        # True for partial updates triggering Stage 1 only
    confidence: float = 0.0


def find_energy_valley(
    audio_chunk: np.ndarray,
    sample_rate: int = 16000,
    search_window_s: float = 1.0,
    frame_len_ms: float = 50.0,
    hop_ms: float = 10.0
) -> int:
    """
    Locates the local RMS energy minimum in the final search_window_s of audio_chunk.
    Uses vectorized cumulative squared sums for sub-millisecond execution (< 0.15ms).
    Returns sample index where the split should occur.
    """
    total_samples = len(audio_chunk)
    search_samples = int(search_window_s * sample_rate)
    start_idx = max(0, total_samples - search_samples)
    search_region = audio_chunk[start_idx:]

    frame_len = int(frame_len_ms * sample_rate / 1000.0)
    hop = int(hop_ms * sample_rate / 1000.0)

    if len(search_region) <= frame_len:
        return total_samples // 2

    # Fast cumulative squared sum for sliding window RMS calculation
    sq = (search_region.astype(np.float64)) ** 2
    cumsum = np.pad(np.cumsum(sq), (1, 0))

    starts = np.arange(0, len(search_region) - frame_len + 1, hop)
    ends = starts + frame_len
    window_sums = cumsum[ends] - cumsum[starts]

    min_idx = np.argmin(window_sums)
    return start_idx + int(starts[min_idx]) + (frame_len // 2)


class BoundedDynamicChunker:
    """
    State machine segmenting continuous 16kHz audio frames into bounded speech utterances.
    """

    STATE_LISTENING = 0
    STATE_ACCUMULATING = 1

    def __init__(
        self,
        sample_rate: int = 16000,
        frame_samples: int = 512,
        pre_pad_ms: float = 180.0,
        post_pad_ms: float = 200.0,
        onset_threshold: float = 0.42,
        onset_consecutive_frames: int = 3,
        pause_threshold: float = 0.30,
        pause_duration_ms: float = 350.0,
        min_speech_duration_ms: float = 300.0,
        max_speech_duration_ms: float = 3500.0,
        interim_trigger_ms: float = 2000.0,
        interim_interval_ms: float = 500.0,
        silence_reset_ms: float = 2000.0,
        min_rms_dbfs: float = -45.0,
        min_mean_probability: float = 0.35,
    ):
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        self.frame_duration_ms = (frame_samples / sample_rate) * 1000.0  # 32.0 ms

        # Frame counts for timings
        self.pre_pad_frames = int(math.ceil(pre_pad_ms / self.frame_duration_ms))       # 6 frames = 192ms
        self.post_pad_frames = int(math.ceil(post_pad_ms / self.frame_duration_ms))     # 7 frames = 224ms
        self.pause_frames_required = int(math.ceil(pause_duration_ms / self.frame_duration_ms)) # 11 frames = 352ms
        self.silence_reset_frames = int(math.ceil(silence_reset_ms / self.frame_duration_ms))   # 63 frames = 2016ms

        self.onset_threshold = onset_threshold
        self.onset_consecutive_frames = onset_consecutive_frames
        self.pause_threshold = pause_threshold
        self.min_speech_duration_ms = min_speech_duration_ms
        self.max_speech_duration_ms = max_speech_duration_ms
        self.interim_trigger_ms = interim_trigger_ms
        self.interim_interval_ms = interim_interval_ms
        self.min_rms_dbfs = min_rms_dbfs
        self.min_mean_probability = min_mean_probability

        # Pre-pad circular FIFO
        self._pre_pad_buffer: deque[np.ndarray] = deque(maxlen=self.pre_pad_frames)

        # State tracking
        self.state = self.STATE_LISTENING
        self.onset_count: int = 0
        self.pause_count: int = 0
        self.consecutive_silence_frames: int = 0

        # Utterance accumulator
        self._speech_frames: List[np.ndarray] = []
        self._speech_probs: List[float] = []
        self._utterance_start_timestamp_ms: float = 0.0
        self._last_interim_timestamp_ms: float = 0.0

    def process_frame(
        self,
        frame: np.ndarray,
        probability: float,
        is_speech_hysteresis: bool,
        timestamp_ms: float
    ) -> Tuple[List[SpeechChunk], bool]:
        """
        Processes a single 32ms clean frame.
        Returns:
            emitted_chunks: List of SpeechChunk (empty, interim, or final)
            should_reset_vad: bool (True if continuous silence exceeded 2.0s)
        """
        emitted_chunks: List[SpeechChunk] = []
        should_reset_vad = False

        if self.state == self.STATE_LISTENING:
            self._pre_pad_buffer.append(frame.copy())

            # Check Speech Onset condition: P >= 0.42 for 3 consecutive frames
            if probability >= self.onset_threshold:
                self.onset_count += 1
                if self.onset_count >= self.onset_consecutive_frames:
                    # Transition to ACCUMULATING
                    self.state = self.STATE_ACCUMULATING
                    self.pause_count = 0
                    self.consecutive_silence_frames = 0
                    self._utterance_start_timestamp_ms = timestamp_ms - (len(self._pre_pad_buffer) * self.frame_duration_ms)
                    self._last_interim_timestamp_ms = timestamp_ms

                    # Prepend pre-pad rolling buffer to accumulator
                    self._speech_frames = list(self._pre_pad_buffer)
                    self._speech_probs = [probability] * len(self._speech_frames)
                    self.onset_count = 0
            else:
                self.onset_count = 0
                self.consecutive_silence_frames += 1
                if self.consecutive_silence_frames >= self.silence_reset_frames:
                    should_reset_vad = True
                    self.consecutive_silence_frames = 0

        elif self.state == self.STATE_ACCUMULATING:
            self._speech_frames.append(frame.copy())
            self._speech_probs.append(probability)

            current_duration_ms = len(self._speech_frames) * self.frame_duration_ms

            # Hysteresis offset tracking: P < 0.30
            if probability < self.pause_threshold:
                self.pause_count += 1
            else:
                self.pause_count = 0

            # Condition A: Natural Pause Split (silence >= 350ms)
            if self.pause_count >= self.pause_frames_required:
                chunk = self._finalize_natural_pause()
                if chunk is not None:
                    emitted_chunks.append(chunk)
                self.state = self.STATE_LISTENING
                self.pause_count = 0
                self.onset_count = 0
                # Preserve trailing pause frames in pre-pad for upcoming speech
                self._pre_pad_buffer.clear()
                self._pre_pad_buffer.append(frame.copy())
                return emitted_chunks, should_reset_vad

            # Condition B: Hard Ceiling Cutoff (duration >= 3.5s) -> Energy Valley Split
            if current_duration_ms >= self.max_speech_duration_ms:
                split_chunk = self._finalize_energy_valley_split(timestamp_ms)
                if split_chunk is not None:
                    emitted_chunks.append(split_chunk)
                # Accumulator continues in ACCUMULATING state with remaining audio
                return emitted_chunks, should_reset_vad

            # Condition C: Interim Streaming Trigger (duration > 2.0s without pause)
            if current_duration_ms >= self.interim_trigger_ms:
                if (timestamp_ms - self._last_interim_timestamp_ms) >= self.interim_interval_ms:
                    interim_chunk = self._generate_interim_chunk(timestamp_ms)
                    if interim_chunk is not None:
                        emitted_chunks.append(interim_chunk)
                    self._last_interim_timestamp_ms = timestamp_ms

        return emitted_chunks, should_reset_vad

    def _finalize_natural_pause(self) -> Optional[SpeechChunk]:
        """Finalizes speech chunk upon natural pause detection (350ms silence)."""
        # Exclude trailing silence beyond post-pad (200ms)
        excess_silence_frames = max(0, self.pause_count - self.post_pad_frames)
        if excess_silence_frames > 0:
            final_frames = self._speech_frames[:-excess_silence_frames]
            final_probs = self._speech_probs[:-excess_silence_frames]
        else:
            final_frames = self._speech_frames
            final_probs = self._speech_probs

        if not final_frames:
            return None

        audio_data = np.concatenate(final_frames)
        duration_ms = (len(audio_data) / self.sample_rate) * 1000.0

        # Anti-hallucination checks: min duration & acoustic sanity
        if duration_ms < self.min_speech_duration_ms:
            return None

        rms = np.sqrt(np.mean(audio_data ** 2) + 1e-12)
        rms_dbfs = 20.0 * np.log10(rms)
        if rms_dbfs < self.min_rms_dbfs:
            return None

        mean_prob = float(np.mean(final_probs))
        if mean_prob < self.min_mean_probability:
            return None

        return SpeechChunk(
            timestamp_ms=self._utterance_start_timestamp_ms,
            duration_ms=duration_ms,
            audio_data=audio_data,
            is_final=True,
            is_interim=False,
            confidence=mean_prob
        )

    def _finalize_energy_valley_split(self, current_timestamp_ms: float) -> Optional[SpeechChunk]:
        """Splits speech accumulator at local energy valley in preceding 1.0s."""
        full_audio = np.concatenate(self._speech_frames)
        split_sample = find_energy_valley(full_audio, sample_rate=self.sample_rate, search_window_s=1.0)
        # Align split_sample to frame_samples boundary to guarantee zero dropped samples
        split_sample = (split_sample // self.frame_samples) * self.frame_samples
        if len(self._speech_frames) > 1:
            split_sample = max(self.frame_samples, min(split_sample, len(full_audio) - self.frame_samples))

        chunk1_audio = full_audio[:split_sample]
        remainder_audio = full_audio[split_sample:]

        split_frame_idx = split_sample // self.frame_samples
        chunk1_probs = self._speech_probs[:split_frame_idx]

        # Reset accumulator with remaining frames
        remainder_frames = []
        for i in range(split_sample, len(full_audio), self.frame_samples):
            f = full_audio[i : i + self.frame_samples]
            if len(f) == self.frame_samples:
                remainder_frames.append(f)
        self._speech_frames = remainder_frames
        self._speech_probs = self._speech_probs[split_frame_idx:]

        duration_ms = (len(chunk1_audio) / self.sample_rate) * 1000.0
        start_ts = self._utterance_start_timestamp_ms
        self._utterance_start_timestamp_ms = current_timestamp_ms - ((len(remainder_audio) / self.sample_rate) * 1000.0)
        self._last_interim_timestamp_ms = current_timestamp_ms

        mean_prob = float(np.mean(chunk1_probs)) if chunk1_probs else 0.5

        return SpeechChunk(
            timestamp_ms=start_ts,
            duration_ms=duration_ms,
            audio_data=chunk1_audio,
            is_final=True,
            is_interim=False,
            confidence=mean_prob
        )

    def _generate_interim_chunk(self, timestamp_ms: float) -> Optional[SpeechChunk]:
        """Emits partial interim audio chunk for continuous speech > 2.0s."""
        if not self._speech_frames:
            return None
        audio_data = np.concatenate(self._speech_frames)
        duration_ms = (len(audio_data) / self.sample_rate) * 1000.0
        return SpeechChunk(
            timestamp_ms=self._utterance_start_timestamp_ms,
            duration_ms=duration_ms,
            audio_data=audio_data.copy(),
            is_final=False,
            is_interim=True,
            confidence=float(np.mean(self._speech_probs))
        )

    def reset(self) -> None:
        """Reset state machine to initial LISTENING state."""
        self.state = self.STATE_LISTENING
        self.onset_count = 0
        self.pause_count = 0
        self.consecutive_silence_frames = 0
        self._speech_frames.clear()
        self._speech_probs.clear()
        self._pre_pad_buffer.clear()
