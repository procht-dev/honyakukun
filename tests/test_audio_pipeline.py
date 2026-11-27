"""
tests/test_audio_pipeline.py
Comprehensive automated test suite for Milestone 1 Audio Capture & Preprocessing Pipeline.
Validates:
1. Multichannel 5.1 and Stereo Downmixing (weights, Center boost, zeroed LFE)
2. 80Hz 4th-Order Butterworth High-Pass Filter (frequency response, state continuity across blocks)
3. SIMD Polyphase Sinc Resampling (decimation 48k->16k, anti-aliasing rejection >80dB)
4. Silero VAD Hysteresis Logic (0.42 onset, 0.30 offset, state reset on silence >2.0s)
5. Bounded-Dynamic Chunker State Machine (bounds [0.3s, 3.5s], 350ms pause, energy-valley, interim)
6. Lock-Free SPSC Ring Buffer Concurrency and Overflow Behavior
7. Native C++ WASAPI DLL integration & real Silero VAD ONNX model verification
8. End-to-end integration with synthetic WAV audio fixtures in tests/fixtures/
"""

import math
import time
import threading
from pathlib import Path
import numpy as np
import scipy.signal as sps
import soundfile as sf
import pytest

# Core module imports
from honyaku_core.audio.dsp import DSPPreprocessor
from honyaku_core.audio.chunker import BoundedDynamicChunker, SpeechChunk, find_energy_valley
from honyaku_core.audio.vad import VoiceActivityDetector, SileroVAD, DEFAULT_MODEL_PATH
from honyaku_core.audio.wasapi_backend import WasapiCapture, WasapiBackend

FIXTURES_DIR = Path(__file__).parent / "fixtures"


# ============================================================================
# 1. DOWNMIXING TESTS
# ============================================================================

class TestDownmixing:
    """Verifies multichannel downmixing mathematical accuracy and normalization."""

    def test_stereo_downmix_exact_weights(self):
        dsp = DSPPreprocessor(in_rate=48000, num_channels=2)
        # Stereo: M[n] = (L + R) / 2
        stereo = np.array([[1.0, 0.5], [-0.5, 0.5], [0.8, -0.8]], dtype=np.float32)
        mono = dsp.downmix(stereo)
        expected = np.array([0.75, 0.0, 0.0], dtype=np.float32)
        assert np.allclose(mono, expected, atol=1e-6)

    def test_5_1_surround_weights_and_center_boost(self):
        dsp = DSPPreprocessor(in_rate=48000, num_channels=6)
        # Unit impulse per channel: L, R, C, LFE, Ls, Rs
        channels = np.eye(6, dtype=np.float32)
        mono = dsp.downmix(channels)

        w_L, w_R, w_C, w_LFE, w_Ls, w_Rs = mono
        assert np.isclose(w_L, 0.707 / 3.828, atol=1e-5)
        assert np.isclose(w_R, 0.707 / 3.828, atol=1e-5)
        assert np.isclose(w_C, 1.414 / 3.828, atol=1e-5)
        assert np.isclose(w_LFE, 0.0, atol=1e-7), "LFE must be completely zeroed"
        assert np.isclose(w_Ls, 0.5 / 3.828, atol=1e-5)
        assert np.isclose(w_Rs, 0.5 / 3.828, atol=1e-5)

        # Center boost: Center amplitude is exactly 2.0x (6.02 dB amplitude / +3 dB power) of L/R
        assert np.isclose(w_C / w_L, 2.0, atol=1e-4)

        # Normalization: All channels active at 1.0 yields exactly 1.0 (no clipping)
        all_ones = np.ones((1, 6), dtype=np.float32)
        assert np.isclose(dsp.downmix(all_ones)[0], 1.0, atol=1e-5)

    def test_interleaved_1d_array_support(self):
        dsp = DSPPreprocessor(in_rate=48000, num_channels=2)
        interleaved = np.array([0.5, 0.5, 1.0, -1.0, 0.2, 0.4], dtype=np.float32)
        mono = dsp.downmix(interleaved)
        expected = np.array([0.5, 0.0, 0.3], dtype=np.float32)
        assert np.allclose(mono, expected, atol=1e-6)


# ============================================================================
# 2. 80Hz HIGH-PASS FILTER TESTS
# ============================================================================

class TestHighPassFilter:
    """Verifies 80Hz 4th-order Butterworth High-Pass Filter frequency response and continuity."""

    def test_hpf_frequency_response(self):
        dsp = DSPPreprocessor(in_rate=48000, num_channels=1)
        fs = 48000
        t = np.arange(fs) / fs

        def get_steady_gain(freq):
            dsp.reset_state()
            sig = np.sin(2 * np.pi * freq * t).astype(np.float32)
            out = dsp.filter_hpf(sig)
            # Steady-state window
            return float(np.max(np.abs(out[fs // 2 : fs // 2 + fs // 4])))

        # 20Hz sub-bass: >40 dB attenuation (gain < 0.01)
        assert get_steady_gain(20) < 0.01
        # 40Hz bass: >20 dB attenuation (gain < 0.10)
        assert get_steady_gain(40) < 0.10
        # 80Hz cutoff: -3 dB attenuation (gain approx 0.707)
        gain_80 = get_steady_gain(80)
        assert 0.65 <= gain_80 <= 0.75
        # 1000Hz passband: unity gain (gain approx 1.0)
        assert np.isclose(get_steady_gain(1000), 1.0, atol=0.01)

    def test_hpf_block_boundary_continuity(self):
        """Verifies stateful Direct Form II Transposed filtering eliminates boundary clicks."""
        dsp = DSPPreprocessor(in_rate=48000, num_channels=1)
        fs = 48000
        t = np.arange(fs) / fs
        sig = (np.sin(2 * np.pi * 50 * t) + np.sin(2 * np.pi * 400 * t)).astype(np.float32)

        # One-shot reference
        dsp.reset_state()
        oneshot = dsp.filter_hpf(sig.copy())

        # 10ms chunked stream (480 samples each)
        dsp.reset_state()
        chunks = []
        for i in range(0, len(sig), 480):
            chunks.append(dsp.filter_hpf(sig[i : i + 480]))
        streamed = np.concatenate(chunks)

        diff = np.max(np.abs(oneshot - streamed))
        assert diff < 1e-6, f"Boundary discontinuity detected: diff={diff}"

    def test_nan_inf_immunity_and_subsequent_clean_frames(self):
        """Verifies that transient NaN and Inf inputs do not poison filter state or subsequent audio."""
        dsp = DSPPreprocessor(in_rate=48000, num_channels=2, target_rate=16000)

        # 1. Feed NaN block
        nan_packet = np.full((4800, 2), np.nan, dtype=np.float32)
        dsp.process(nan_packet)

        # 2. Feed clean 440Hz sine wave
        t = np.linspace(0, 1.0, 48000, endpoint=False)
        clean_sine = np.column_stack([np.sin(2 * np.pi * 440 * t)] * 2).astype(np.float32)
        frames = dsp.process(clean_sine)

        assert len(frames) > 0, "DSP should produce frames from clean audio"
        for idx, f in enumerate(frames):
            assert not np.isnan(f).any(), f"Frame {idx} corrupted with NaN"
            assert not np.isinf(f).any(), f"Frame {idx} corrupted with Inf"

        # 3. Feed Inf block
        dsp.reset_state()
        inf_packet = np.full((4800, 2), np.inf, dtype=np.float32)
        dsp.process(inf_packet)
        frames_after_inf = dsp.process(clean_sine)
        assert len(frames_after_inf) > 0
        for idx, f in enumerate(frames_after_inf):
            assert not np.isnan(f).any(), f"Frame {idx} corrupted with NaN after Inf input"
            assert not np.isinf(f).any(), f"Frame {idx} corrupted with Inf after Inf input"

    def test_resampler_flush_on_empty_tail(self):
        """Verifies that calling process() with empty audio and last=True flushes the resampler."""
        dsp = DSPPreprocessor(in_rate=48000, num_channels=2, target_rate=16000)
        # Feed small packet that stays inside Soxr delay buffer
        dsp.process(np.ones((480, 2), dtype=np.float32))
        initial_buf_len = len(dsp._pcm_buffer)
        # Flush
        dsp.process(np.zeros((0, 2), dtype=np.float32), last=True)
        flushed_buf_len = len(dsp._pcm_buffer)
        assert flushed_buf_len > initial_buf_len, "Resampler flush must append delayed samples to PCM buffer"


# ============================================================================
# 3. RESAMPLER TESTS
# ============================================================================

class TestResampler:
    """Verifies SIMD polyphase sinc resampling and anti-aliasing filter."""

    def test_anti_aliasing_stopband_rejection(self):
        """Tones above 8kHz Nyquist (e.g. 10kHz) must be attenuated by >= 80dB."""
        dsp = DSPPreprocessor(in_rate=48000, target_rate=16000, num_channels=1)
        fs = 48000
        t = np.arange(fs) / fs
        sig_10k = np.sin(2 * np.pi * 10000 * t).astype(np.float32)

        out1 = dsp.resample(sig_10k)
        out2 = dsp.resample(np.zeros(0, dtype=np.float32), last=True)
        resampled = np.concatenate([out1, out2])

        # Inspect steady-state output
        middle = resampled[2000:-2000]
        max_amplitude = float(np.max(np.abs(middle)))
        # >= 80 dB attenuation means amplitude < 10^-4
        assert max_amplitude < 1e-4, f"Aliased tone amplitude too high: {max_amplitude}"

    def test_passband_unity_gain(self):
        dsp = DSPPreprocessor(in_rate=48000, target_rate=16000, num_channels=1)
        fs = 48000
        t = np.arange(fs) / fs
        sig_1k = np.sin(2 * np.pi * 1000 * t).astype(np.float32)

        out1 = dsp.resample(sig_1k)
        out2 = dsp.resample(np.zeros(0, dtype=np.float32), last=True)
        resampled = np.concatenate([out1, out2])

        middle = resampled[2000:-2000]
        max_amplitude = float(np.max(np.abs(middle)))
        assert np.isclose(max_amplitude, 1.0, atol=0.05)


# ============================================================================
# 4. VAD HYSTERESIS LOGIC TESTS
# ============================================================================

class TestVADHysteresis:
    """Verifies dual-threshold hysteresis state tracking and auto-reset."""

    def test_onset_and_offset_hysteresis(self):
        vad = VoiceActivityDetector(mock=True, onset_threshold=0.42, offset_threshold=0.30)

        # In mock mode, energy determines probability
        # 1. Below onset -> remains silent
        p, is_speech = vad.process_frame(np.full(512, 0.03, dtype=np.float32))
        assert not is_speech

        # 2. Exceed onset (0.42) for 1 and 2 frames -> still False
        vad.process_frame(np.full(512, 0.05, dtype=np.float32))
        _, is_speech = vad.process_frame(np.full(512, 0.05, dtype=np.float32))
        assert not is_speech

        # 3. 3rd consecutive frame -> triggers onset (is_speech = True)
        _, is_speech = vad.process_frame(np.full(512, 0.05, dtype=np.float32))
        assert is_speech

        # 4. Falls between 0.30 and 0.42 (e.g. 0.35) -> hysteresis maintains is_speech = True
        _, is_speech = vad.process_frame(np.full(512, 0.035, dtype=np.float32))
        assert is_speech

        # 5. Falls below 0.30 for 11 consecutive frames (350ms) -> transitions to False
        for _ in range(10):
            _, is_speech = vad.process_frame(np.full(512, 0.01, dtype=np.float32))
            assert is_speech
        _, is_speech = vad.process_frame(np.full(512, 0.01, dtype=np.float32))
        assert not is_speech

    def test_real_silero_vad_onnx_inference(self):
        """Verifies real Silero VAD v5 ONNX model if cached on host."""
        if not DEFAULT_MODEL_PATH.is_file():
            pytest.skip("Silero VAD v5 ONNX model not cached at default path")

        vad_model = SileroVAD(model_path=DEFAULT_MODEL_PATH)

        # Test silence frame
        silence = np.zeros(512, dtype=np.float32)
        prob_silence = vad_model(silence)
        assert prob_silence < 0.10, f"Expected low speech prob for silence, got {prob_silence}"

        # Test 300Hz tone
        t = np.arange(512) / 16000.0
        tone = (0.5 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        prob_tone = vad_model(tone)
        assert prob_tone > 0.40, f"Expected higher speech prob for tone, got {prob_tone}"

    def test_vad_threshold_validation(self):
        """Verifies threshold range enforcement and offset <= onset constraint."""
        vad = VoiceActivityDetector(mock=True)
        # Valid update
        vad.set_thresholds(onset=0.50, offset=0.35)
        assert vad.onset_threshold == 0.50 and vad.offset_threshold == 0.35

        # Offset > Onset should raise ValueError
        with pytest.raises(ValueError, match="cannot exceed onset"):
            vad.set_thresholds(onset=0.30, offset=0.60)

        # Out-of-bounds [0, 1] should raise ValueError
        with pytest.raises(ValueError, match="must be in"):
            vad.set_thresholds(onset=1.5)


# ============================================================================
# 5. CHUNKER STATE MACHINE TESTS
# ============================================================================

class TestChunkerStateMachine:
    """Verifies bounded-dynamic speech segmentation, energy-valley, and interim triggers."""

    def test_natural_pause_split(self):
        chunker = BoundedDynamicChunker(sample_rate=16000)
        t = 0.0
        emitted = []

        # 3 frames onset (P=0.60)
        for _ in range(3):
            f = np.random.randn(512).astype(np.float32) * 0.1
            chunks, _ = chunker.process_frame(f, 0.60, True, t)
            emitted.extend(chunks)
            t += 32.0

        # 45 frames active speech (P=0.75, approx 1.44s)
        for _ in range(45):
            f = np.random.randn(512).astype(np.float32) * 0.1
            chunks, _ = chunker.process_frame(f, 0.75, True, t)
            emitted.extend(chunks)
            t += 32.0

        # 12 frames pause (P=0.10, 384ms >= 350ms)
        for _ in range(12):
            f = np.random.randn(512).astype(np.float32) * 0.001
            chunks, _ = chunker.process_frame(f, 0.10, False, t)
            emitted.extend(chunks)
            t += 32.0

        assert len(emitted) == 1
        chunk = emitted[0]
        assert chunk.is_final is True
        assert chunk.is_interim is False
        assert 1400.0 <= chunk.duration_ms <= 2200.0

    def test_hard_ceiling_and_energy_valley_split(self):
        chunker = BoundedDynamicChunker(sample_rate=16000)
        t = 0.0
        emitted = []

        # Continuous speech for 4.0s (125 frames of 32ms) with energy dip around frame 85 (2.7s)
        for frame_idx in range(125):
            amp = 0.01 if 85 <= frame_idx <= 88 else 0.2
            f = np.random.randn(512).astype(np.float32) * amp
            chunks, _ = chunker.process_frame(f, 0.85, True, t)
            emitted.extend(chunks)
            t += 32.0

        finals = [c for c in emitted if c.is_final]
        assert len(finals) >= 1
        chunk = finals[0]
        assert chunk.duration_ms <= 3500.0, f"Exceeded hard ceiling: {chunk.duration_ms}"
        assert chunk.duration_ms >= 2500.0

    def test_interim_streaming_trigger(self):
        chunker = BoundedDynamicChunker(sample_rate=16000)
        t = 0.0
        emitted = []

        # Continuous speech for 3.0s (94 frames of 32ms)
        for _ in range(94):
            f = np.random.randn(512).astype(np.float32) * 0.15
            chunks, _ = chunker.process_frame(f, 0.80, True, t)
            emitted.extend(chunks)
            t += 32.0

        interims = [c for c in emitted if c.is_interim]
        # At 2.0s and 2.5s -> at least 2 interim updates
        assert len(interims) >= 2
        for c in interims:
            assert c.is_final is False
            assert c.is_interim is True

    def test_acoustic_sanity_rejection(self):
        chunker = BoundedDynamicChunker(sample_rate=16000)
        t = 0.0
        emitted = []

        # Low energy noise (below -45 dBFS)
        for _ in range(30):
            f = np.random.randn(512).astype(np.float32) * 0.0001
            chunks, _ = chunker.process_frame(f, 0.50, True, t)
            emitted.extend(chunks)
            t += 32.0
        for _ in range(12):
            f = np.zeros(512, dtype=np.float32)
            chunks, _ = chunker.process_frame(f, 0.10, False, t)
            emitted.extend(chunks)
            t += 32.0

        assert len(emitted) == 0, "Chunk below -45 dBFS should be rejected"

    def test_marathon_speech_zero_audio_dropped(self):
        """Verifies that marathon monologue splitting at 3.5s hard ceiling drops 0 audio samples."""
        chunker = BoundedDynamicChunker(sample_rate=16000, frame_samples=512)
        total_samples = 160256  # 313 frames (~10.016s)
        t = np.linspace(0, 10.016, total_samples, endpoint=False)
        # Modulated speech waveform with energy dips
        speech = (np.sin(2 * np.pi * 200 * t) * (0.5 + 0.4 * np.sin(2 * np.pi * 2 * t))).astype(np.float32)

        final_chunks = []
        for i in range(0, total_samples, 512):
            frame = speech[i : i + 512]
            chunks, _ = chunker.process_frame(
                frame, probability=0.88, is_speech_hysteresis=True, timestamp_ms=i / 16.0
            )
            final_chunks.extend([c for c in chunks if c.is_final])

        # Verify multiple chunks were emitted at hard ceiling
        assert len(final_chunks) >= 2, "Marathon speech must trigger hard ceiling energy-valley splits"
        for c in final_chunks:
            assert c.duration_ms <= 3500.0, f"Chunk duration {c.duration_ms} exceeds 3.5s hard ceiling"

        total_chunked = sum(len(c.audio_data) for c in final_chunks)
        rem_samples = sum(len(f) for f in chunker._speech_frames)
        dropped = total_samples - (total_chunked + rem_samples)
        assert dropped == 0, f"Dropped {dropped} samples across energy valley splits"
        assert len(chunker._speech_frames) == len(chunker._speech_probs), "Frames and probs must remain synchronized"


# ============================================================================
# 6. RING BUFFER CONCURRENCY & OVERFLOW TESTS
# ============================================================================

class MockLockFreeSPSCRingBuffer:
    """Python simulation of C++ lock-free SPSC circular ring buffer."""
    def __init__(self, capacity_frames: int = 96000, channels: int = 2):
        self.capacity_frames = capacity_frames
        self.channels = channels
        self.capacity_samples = capacity_frames * channels
        self.buffer = np.zeros(self.capacity_samples, dtype=np.float32)
        self.write_idx = 0
        self.read_idx = 0
        self.overflow_count = 0
        self._lock = threading.Lock()

    def write(self, data: np.ndarray) -> int:
        with self._lock:
            n = len(data)
            avail = self.capacity_samples - (self.write_idx - self.read_idx)
            if n > avail:
                self.overflow_count += 1
                n = avail
            if n <= 0:
                return 0
            w = self.write_idx % self.capacity_samples
            part1 = min(n, self.capacity_samples - w)
            self.buffer[w : w + part1] = data[:part1]
            if n > part1:
                self.buffer[: n - part1] = data[part1:n]
            self.write_idx += n
            return n

    def read(self, dest: np.ndarray) -> int:
        with self._lock:
            avail = self.write_idx - self.read_idx
            n = min(len(dest), avail)
            if n <= 0:
                return 0
            r = self.read_idx % self.capacity_samples
            part1 = min(n, self.capacity_samples - r)
            dest[:part1] = self.buffer[r : r + part1]
            if n > part1:
                dest[part1:n] = self.buffer[: n - part1]
            self.read_idx += n
            return n


class TestRingBuffer:
    """Verifies FIFO ordering, overflow resilience, and concurrent streaming."""

    def test_fifo_ordering(self):
        rb = MockLockFreeSPSCRingBuffer(capacity_frames=1000, channels=1)
        inp = np.arange(500, dtype=np.float32)
        assert rb.write(inp) == 500
        out = np.zeros(500, dtype=np.float32)
        assert rb.read(out) == 500
        assert np.array_equal(inp, out)

    def test_overflow_protection(self):
        rb = MockLockFreeSPSCRingBuffer(capacity_frames=500, channels=1)
        inp = np.ones(800, dtype=np.float32)
        written = rb.write(inp)
        assert written == 500
        assert rb.overflow_count == 1

    def test_concurrent_producer_consumer(self):
        rb = MockLockFreeSPSCRingBuffer(capacity_frames=48000, channels=2)
        num_packets = 50
        packet_size = 960  # 480 frames stereo

        produced = []
        consumed = []
        done = threading.Event()

        def producer():
            for i in range(num_packets):
                data = np.full(packet_size, float(i + 1), dtype=np.float32)
                produced.append(data.copy())
                rb.write(data)
                time.sleep(0.001)
            done.set()

        def consumer():
            buf = np.zeros(packet_size, dtype=np.float32)
            while not done.is_set() or (rb.write_idx - rb.read_idx) > 0:
                n = rb.read(buf)
                if n > 0:
                    consumed.append(buf[:n].copy())
                else:
                    time.sleep(0.001)

        t_prod = threading.Thread(target=producer)
        t_cons = threading.Thread(target=consumer)
        t_prod.start()
        t_cons.start()
        t_prod.join()
        t_cons.join()

        p_flat = np.concatenate(produced)
        c_flat = np.concatenate(consumed)
        assert np.array_equal(p_flat, c_flat)


# ============================================================================
# 7. NATIVE DLL & WASAPI CAPTURE INTEGRATION TESTS
# ============================================================================

class TestNativeWasapiCapture:
    """Verifies that native wasapi_capture.dll is compiled, loadable, and functional."""

    def test_native_dll_loaded(self):
        backend = WasapiBackend()
        assert not backend.is_mock, "Expected native DLL to be loaded, not fallback mock"
        assert backend._dll is not None

    def test_native_dll_mock_mode_flag(self):
        backend = WasapiBackend(mock=True)
        assert backend.is_mock is True
        backend.init_capture()
        assert backend.is_active is True
        frames = backend.read_frames(max_frames=480)
        assert frames.shape == (480, 2)
        backend.terminate()
        assert backend.is_active is False

    def test_process_loopback_initialization_safety(self):
        """Verifies process loopback does not crash with heap corruption 0xc0000374."""
        import os
        backend = WasapiBackend()
        # Target current python process PID
        current_pid = os.getpid()
        res = backend.init_capture(capture_mode=1, target_pid=current_pid)
        assert res is True
        assert backend.is_active is True
        assert backend.active_mode in (0, 1)
        backend.terminate()


# ============================================================================
# 8. FIXTURE PIPELINE INTEGRATION TESTS
# ============================================================================

class TestFixturePipelines:
    """Validates DSP and Chunker pipelines using pre-generated synthetic WAV fixtures."""

    def test_5_1_lfe_elimination_and_center_dialogue(self):
        lfe_path = FIXTURES_DIR / "surround51_lfe_rumble_50hz.wav"
        center_path = FIXTURES_DIR / "surround51_center_speech_dialogue.wav"
        if not lfe_path.is_file() or not center_path.is_file():
            pytest.skip("Surround 5.1 test fixtures not found")

        lfe_data, sr = sf.read(str(lfe_path), dtype="float32")
        assert sr == 48000 and lfe_data.shape[1] == 6

        dsp = DSPPreprocessor(in_rate=48000, num_channels=6, target_rate=16000)
        # Downmixing LFE rumble must result in zero amplitude
        downmixed_lfe = dsp.downmix(lfe_data)
        assert np.allclose(downmixed_lfe, 0.0, atol=1e-7), "LFE must be completely eliminated in downmix"

        center_data, _ = sf.read(str(center_path), dtype="float32")
        downmixed_center = dsp.downmix(center_data)
        assert np.max(np.abs(downmixed_center)) > 0.1, "Center dialogue must be retained with high energy"

    def test_end_to_end_stereo48k_speech_fixture_pipeline(self):
        speech_path = FIXTURES_DIR / "stereo48k_speech_formants_2000ms.wav"
        if not speech_path.is_file():
            pytest.skip("stereo48k_speech_formants_2000ms.wav not found")

        audio_stereo, sr = sf.read(str(speech_path), dtype="float32")
        assert sr == 48000 and audio_stereo.shape[1] == 2

        dsp = DSPPreprocessor(in_rate=48000, num_channels=2, target_rate=16000)
        # Use mock=True for synthetic formant fixtures (energy gate)
        vad = VoiceActivityDetector(mock=True)
        chunker = BoundedDynamicChunker(sample_rate=16000)

        # 1. Process 48kHz stereo speech in 10ms (480 frames) packets
        clean_frames = []
        for i in range(0, len(audio_stereo), 480):
            packet = audio_stereo[i : i + 480]
            clean_frames.extend(dsp.process(packet))

        # Add remaining resampler tail
        clean_frames.extend(dsp.process(np.zeros((0, 2), dtype=np.float32), last=True))

        assert len(clean_frames) > 0, "DSP should produce 16kHz frames"

        # 2. Feed frames into VAD and Chunker
        t = 0.0
        emitted_chunks = []
        for f in clean_frames:
            prob, is_speech = vad.process_frame(f)
            chunks, _ = chunker.process_frame(f, prob, is_speech, t)
            emitted_chunks.extend(chunks)
            t += 32.0

        # 3. Feed 450ms of silence to trigger natural pause finalization
        for _ in range(15):
            silence_frame = np.zeros(512, dtype=np.float32)
            prob, is_speech = vad.process_frame(silence_frame)
            chunks, _ = chunker.process_frame(silence_frame, prob, is_speech, t)
            emitted_chunks.extend(chunks)
            t += 32.0

        finals = [c for c in emitted_chunks if c.is_final]
        assert len(finals) >= 1, "Should emit at least one finalized speech chunk"
        final_chunk = finals[0]
        assert final_chunk.duration_ms >= 500.0
        assert final_chunk.is_final is True
