"""
Stage 1 Japanese ASR Engine for Project Honyakukun.
Provides KotobaWhisperEngine (CTranslate2 int8_float16 on CUDA) and MockASREngine for offline testing.
Strictly enforces anti-hallucination guardrails and acoustic energy gating.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple
import logging
import os
import threading
import time
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class ASRResult:
    """Represents the output of a Japanese ASR transcription."""
    text: str                               # Cleaned Japanese transcription string
    language: str = "ja"                    # Transcribed language code (always "ja")
    duration_ms: float = 0.0                # Audio chunk duration in milliseconds
    latency_ms: float = 0.0                 # Wall-clock inference time in milliseconds
    confidence: float = 1.0                 # Estimated confidence score [0.0, 1.0]
    is_final: bool = True                   # True for boundary chunks, False for interim
    no_speech_prob: float = 0.0             # Probability of segment containing no speech
    compression_ratio: float = 1.0          # Text compression ratio (anti-repetition metric)
    segments: List[Dict[str, Any]] = field(default_factory=list)  # Segment-level details


class BaseASREngine(ABC):
    """Abstract base interface for ASR engines."""

    @abstractmethod
    def transcribe(self, audio: np.ndarray, is_final: bool = True) -> ASRResult:
        """Transcribe a 16kHz mono float32 audio chunk."""
        pass

    @abstractmethod
    def close(self) -> None:
        """Release underlying model weights and reclaim GPU/system memory."""
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    @property
    @abstractmethod
    def device(self) -> str:
        pass

    @property
    @abstractmethod
    def compute_type(self) -> str:
        pass

    @property
    @abstractmethod
    def is_mock(self) -> bool:
        pass


class KotobaWhisperEngine(BaseASREngine):
    """
    Production Japanese ASR using Kotoba-Whisper-v2.0 via CTranslate2.
    Enforces int8_float16 on CUDA with automatic CPU fallback converting to int8.
    """

    DEFAULT_MODEL = "kotoba-tech/kotoba-whisper-v2.0-faster"
    ACOUSTIC_SILENCE_DBFS = -45.0  # Chunks quieter than -45 dBFS skipped as silence
    MIN_SAMPLES = 800              # 50ms at 16kHz; anything shorter returned empty

    def __init__(
        self,
        model_size_or_path: Optional[str] = None,
        device: str = "cuda",
        device_index: int = 0,
        compute_type: str = "int8_float16",
        cpu_threads: int = 4,
        download_root: Optional[str] = None,
        local_files_only: bool = False,
    ):
        self._model_path = model_size_or_path or os.environ.get("HONYAKU_ASR_MODEL_DIR") or self.DEFAULT_MODEL
        self._requested_device = device.lower()
        self._requested_compute_type = compute_type
        self._cpu_threads = cpu_threads
        self._lock = threading.Lock()

        # Resolve device and compute_type with automatic CPU fallback
        self._device, self._compute_type = self._resolve_device_and_compute_type(
            self._requested_device, self._requested_compute_type
        )

        logger.info(
            f"Initializing KotobaWhisperEngine (model={self._model_path}, "
            f"device={self._device}, compute_type={self._compute_type})"
        )

        import faster_whisper
        self._model: Optional[faster_whisper.WhisperModel] = faster_whisper.WhisperModel(
            model_size_or_path=self._model_path,
            device=self._device,
            device_index=device_index,
            compute_type=self._compute_type,
            cpu_threads=self._cpu_threads,
            download_root=download_root,
            local_files_only=local_files_only,
        )

    def _resolve_device_and_compute_type(self, device: str, compute_type: str) -> Tuple[str, str]:
        """Validates hardware support and automatically selects valid compute_type."""
        import ctranslate2
        if device == "cuda":
            cuda_count = ctranslate2.get_cuda_device_count()
            if cuda_count == 0:
                logger.warning("CUDA requested but no CUDA devices found. Falling back to CPU.")
                return "cpu", "int8"

            supported_cuda = ctranslate2.get_supported_compute_types("cuda")
            if compute_type not in supported_cuda:
                logger.warning(
                    f"Compute type '{compute_type}' not supported on CUDA. Supported: {supported_cuda}. "
                    "Falling back to 'float16'."
                )
                return "cuda", "float16" if "float16" in supported_cuda else "default"
            return "cuda", compute_type

        # CPU mode
        supported_cpu = ctranslate2.get_supported_compute_types("cpu")
        if compute_type not in supported_cpu:
            mapped = "int8" if "int8" in supported_cpu else "float32"
            logger.info(f"Compute type '{compute_type}' mapped to '{mapped}' for CPU.")
            return "cpu", mapped
        return "cpu", compute_type

    @property
    def device(self) -> str:
        return self._device

    @property
    def compute_type(self) -> str:
        return self._compute_type

    @property
    def is_mock(self) -> bool:
        return False

    def _preprocess_audio(self, audio: np.ndarray) -> Tuple[Optional[np.ndarray], float]:
        """Sanitizes audio, verifies RMS energy, and returns duration in ms."""
        if not isinstance(audio, np.ndarray):
            audio = np.array(audio, dtype=np.float32)

        # Squeeze multidimensional inputs to 1D
        if audio.ndim > 1:
            audio = audio.squeeze()
        if audio.ndim == 0:
            audio = np.array([audio.item()], dtype=np.float32)
        if audio.ndim != 1:
            raise ValueError(f"Expected 1D audio array, got shape {audio.shape}")

        if audio.dtype != np.float32:
            audio = audio.astype(np.float32)

        duration_ms = (len(audio) / 16000.0) * 1000.0 if len(audio) > 0 else 0.0

        # Check if audio has no finite elements (pure NaN or pure Inf)
        if np.all(~np.isfinite(audio)):
            return None, duration_ms

        # Sanitize NaNs and Infs: map NaNs/Infs to 0.0 to prevent DC blowup
        if not np.isfinite(audio).all():
            audio = np.nan_to_num(audio, nan=0.0, posinf=0.0, neginf=0.0)

        # Minimum duration gate
        if len(audio) < self.MIN_SAMPLES:
            return None, duration_ms

        # Acoustic Sanity Check: RMS energy gate (< -45 dBFS)
        rms = float(np.sqrt(np.mean(np.square(audio))))
        dbfs = 20.0 * np.log10(rms + 1e-9)
        if dbfs < self.ACOUSTIC_SILENCE_DBFS:
            return None, duration_ms

        # Peak normalization if clipped
        max_val = float(np.max(np.abs(audio)))
        if max_val > 1.0:
            audio = audio / max_val

        return audio, duration_ms

    def transcribe(self, audio: np.ndarray, is_final: bool = True) -> ASRResult:
        """
        Executes Japanese ASR transcription with strictly enforced anti-hallucination guardrails.
        """
        cleaned_audio, duration_ms = self._preprocess_audio(audio)
        if cleaned_audio is None:
            return ASRResult(
                text="",
                language="ja",
                duration_ms=duration_ms,
                latency_ms=0.0,
                confidence=0.0,
                is_final=is_final,
            )

        if self._model is None:
            raise RuntimeError("KotobaWhisperEngine has been closed.")

        beam_size = 5 if is_final else 1  # Greedier search for fast interim streaming
        t0 = time.perf_counter()

        with self._lock:
            # Mandated anti-hallucination decoding parameters
            segments_gen, info = self._model.transcribe(
                cleaned_audio,
                language="ja",
                task="transcribe",
                beam_size=beam_size,
                best_of=beam_size,
                temperature=0.0,                  # Deterministic decoding
                compression_ratio_threshold=2.4,  # Anti-hallucination guardrail 1
                no_speech_threshold=0.6,          # Anti-hallucination guardrail 2
                condition_on_previous_text=False, # Anti-hallucination guardrail 3
                vad_filter=False,                 # Upstream Silero VAD already applied
                without_timestamps=True,
            )

            # Evaluate generator inside lock to ensure CTranslate2 execution finishes
            text_parts: List[str] = []
            segment_dicts: List[Dict[str, Any]] = []
            total_no_speech = 0.0
            total_comp_ratio = 0.0
            valid_segs = 0

            for seg in segments_gen:
                if seg.no_speech_prob > 0.6 or seg.compression_ratio > 2.4:
                    continue
                seg_text = seg.text.strip()
                if seg_text:
                    text_parts.append(seg_text)
                    total_no_speech += seg.no_speech_prob
                    total_comp_ratio += seg.compression_ratio
                    valid_segs += 1
                    segment_dicts.append({
                        "id": seg.id,
                        "text": seg_text,
                        "no_speech_prob": seg.no_speech_prob,
                        "compression_ratio": seg.compression_ratio,
                    })

        latency_ms = (time.perf_counter() - t0) * 1000.0

        if valid_segs > 0:
            avg_no_speech = total_no_speech / valid_segs
            avg_comp_ratio = total_comp_ratio / valid_segs
            confidence = max(0.0, min(1.0, 1.0 - avg_no_speech))
        else:
            avg_no_speech = 1.0
            avg_comp_ratio = 1.0
            confidence = 0.0

        # Japanese characters are joined without space
        final_text = "".join(text_parts).strip()

        return ASRResult(
            text=final_text,
            language="ja",
            duration_ms=duration_ms,
            latency_ms=latency_ms,
            confidence=confidence,
            is_final=is_final,
            no_speech_prob=avg_no_speech,
            compression_ratio=avg_comp_ratio,
            segments=segment_dicts,
        )

    def close(self) -> None:
        """Safely release model weights and free GPU memory."""
        with self._lock:
            if self._model is not None:
                del self._model
                self._model = None
                try:
                    import torch
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except Exception:
                    pass


class MockASREngine(BaseASREngine):
    """
    Deterministic stub engine for offline unit tests and non-GPU environments.
    Requires no weights or CUDA hardware.
    """

    MOCK_CORPUS = [
        "美咲ちゃん、どこに行ったの？",
        "おい、何やってんだよ、お前！",
        "ちょっと買い物に出かけたみたい。",
        "行っちゃった…",
        "大丈夫ですか？",
        "はい、分かりました。",
        "嘘でしょ…信じられない！",
        "早く逃げろ！",
    ]

    def __init__(
        self,
        canned_responses: Optional[List[str]] = None,
        simulated_latency_ms: float = 10.0,
    ):
        self._canned = list(canned_responses) if canned_responses else None
        self._canned_idx = 0
        self._simulated_latency_ms = simulated_latency_ms
        self._closed = False
        self.raise_on_transcribe: Optional[Exception] = None

    @property
    def device(self) -> str:
        return "mock"

    @property
    def compute_type(self) -> str:
        return "mock"

    @property
    def is_mock(self) -> bool:
        return True

    def transcribe(self, audio: np.ndarray, is_final: bool = True) -> ASRResult:
        if self._closed:
            raise RuntimeError("MockASREngine is closed.")

        if self.raise_on_transcribe:
            raise self.raise_on_transcribe

        if not isinstance(audio, np.ndarray):
            audio = np.array(audio, dtype=np.float32)

        # Squeeze multidimensional inputs to 1D
        if audio.ndim > 1:
            audio = audio.squeeze()
        if audio.ndim == 0:
            audio = np.array([audio.item()], dtype=np.float32)

        duration_ms = (len(audio) / 16000.0) * 1000.0 if len(audio) > 0 else 0.0

        # Minimum sample check (< 800 samples = 50ms)
        if len(audio) < 800:
            return ASRResult(text="", duration_ms=duration_ms, is_final=is_final, confidence=0.0)

        # Acoustic Silence Check: pure non-finite audio (all NaN or all Inf) rejected
        if np.all(~np.isfinite(audio)):
            return ASRResult(text="", duration_ms=duration_ms, is_final=is_final, confidence=0.0)

        # Sanitize NaNs and Infs before computing RMS
        if not np.isfinite(audio).all():
            audio = np.nan_to_num(audio, nan=0.0, posinf=0.0, neginf=0.0)

        rms = float(np.sqrt(np.mean(np.square(audio))))
        dbfs = 20.0 * np.log10(rms + 1e-9)
        if dbfs < -45.0:
            return ASRResult(text="", duration_ms=duration_ms, is_final=is_final, confidence=0.0)

        if self._simulated_latency_ms > 0:
            time.sleep(self._simulated_latency_ms / 1000.0)

        # Determine transcript text
        if self._canned:
            text = self._canned[self._canned_idx % len(self._canned)]
            self._canned_idx += 1
        else:
            # Deterministic selection based on audio duration
            if duration_ms < 1000.0:
                text = "はい。" if is_final else "は"
            elif duration_ms < 2000.0:
                text = "美咲ちゃん、どこに行ったの？" if is_final else "美咲ちゃん、どこに"
            elif duration_ms < 3000.0:
                text = "おい、何やってんだよ、お前！" if is_final else "おい、何やって"
            else:
                text = "ちょっと買い物に出かけたみたい。" if is_final else "ちょっと買い物を"

        return ASRResult(
            text=text,
            language="ja",
            duration_ms=duration_ms,
            latency_ms=self._simulated_latency_ms,
            confidence=0.95,
            is_final=is_final,
            no_speech_prob=0.02,
            compression_ratio=1.2,
            segments=[{"id": 0, "text": text, "no_speech_prob": 0.02, "compression_ratio": 1.2}],
        )

    def close(self) -> None:
        self._closed = True


def create_asr_engine(
    model_size_or_path: Optional[str] = None,
    device: str = "cuda",
    compute_type: str = "int8_float16",
    mock: bool = False,
    fallback_to_mock: bool = False,
    **kwargs,
) -> BaseASREngine:
    """
    Factory creating either KotobaWhisperEngine or MockASREngine.
    Environment variable HONYAKU_MOCK_ASR=1 forces mock mode.
    """
    env_mock = os.environ.get("HONYAKU_MOCK_ASR", "0").lower() in ("1", "true", "yes")
    if mock or env_mock:
        return MockASREngine(**kwargs)

    try:
        return KotobaWhisperEngine(
            model_size_or_path=model_size_or_path,
            device=device,
            compute_type=compute_type,
            **kwargs,
        )
    except Exception as e:
        if fallback_to_mock:
            logger.warning(f"Failed to initialize KotobaWhisperEngine ({e}). Falling back to MockASREngine.")
            return MockASREngine()
        raise
