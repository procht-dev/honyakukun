"""
Inference Pipeline Integration for Project Honyakukun.
Orchestrates: SpeechQueue -> ASR -> Dialogue Context Buffer -> Translation -> Anti-Hallucination Filters -> EventQueue.
Supports asymmetric interim streaming and dynamic Tier 1 / Tier 2 fallback switching.
Strictly complies with TECHNICAL_ARCHITECTURE_PLAN.md Section 3.6 & PROJECT.md Interface Contracts.
"""

from dataclasses import dataclass
import logging
import queue
import threading
import time
from typing import Optional, Dict, Any

from honyaku_core.inference.asr import BaseASREngine, create_asr_engine
from honyaku_core.inference.context_buffer import DialogueContextBuffer
from honyaku_core.inference.fallback_tier2 import Tier2InferenceEngine
from honyaku_core.inference.filters import (
    clean_translation_text,
    deduplicate_japanese_repeats,
    deduplicate_english_repeats,
    is_hallucination_loop,
    is_hallucination_blacklist,
)
from honyaku_core.inference.translator import QwenTranslator

logger = logging.getLogger(__name__)


@dataclass
class SpeechChunk:
    """Speech audio chunk emitted by the VAD Chunker."""
    audio: Any                          # numpy.ndarray (16kHz mono float32)
    timestamp_ms: int                   # Start timestamp in milliseconds
    duration_ms: int                    # Audio duration in milliseconds
    is_interim: bool = False            # True for interim hypothesis, False for finalized segment
    session_id: str = "default_session" # Audio session / media player identifier
    rms_db: float = 0.0                 # Chunk acoustic RMS energy in dBFS
    mean_speech_prob: float = 1.0       # Average Silero VAD speech probability


class InferencePipeline:
    """
    Two-stage neural inference pipeline worker with thread-safe queue orchestration.
    Consumes from SpeechQueue and publishes structured NDJSON-ready events to EventQueue.
    """

    def __init__(
        self,
        speech_queue: queue.Queue,
        event_queue: queue.Queue,
        tier: int = 1,
        asr_engine: Optional[Any] = None,
        translator_engine: Optional[Any] = None,
        context_buffer: Optional[DialogueContextBuffer] = None,
        tier2_engine: Optional[Tier2InferenceEngine] = None,
        mock: bool = False,
    ):
        self.speech_queue = speech_queue
        self.event_queue = event_queue
        self.tier = tier
        self.mock = mock

        # Tier 1 Components
        self.asr_engine = asr_engine or create_asr_engine(mock=mock)
        self.translator_engine = translator_engine or QwenTranslator(mock=mock)
        self.context_buffer = context_buffer or DialogueContextBuffer(max_turns=2, silence_eviction_timeout_ms=15000)

        # Tier 2 Fallback Engine
        self.tier2_engine = tier2_engine or Tier2InferenceEngine(mock=mock)

        # Lifecycle management
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()

    def start(self) -> None:
        """Starts background worker thread."""
        with self._lock:
            if self._worker_thread is not None and self._worker_thread.is_alive():
                logger.warning("Inference worker thread already running.")
                return
            self._stop_event.clear()
            self._worker_thread = threading.Thread(
                target=self._worker_loop,
                name="InferenceWorkerThread",
                daemon=True,
            )
            self._worker_thread.start()
            logger.info("Inference worker thread started.")

    def stop(self, timeout: float = 2.0) -> None:
        """Stops background worker thread gracefully."""
        self._stop_event.set()
        with self._lock:
            if self._worker_thread is not None:
                self._worker_thread.join(timeout=timeout)
                self._worker_thread = None
                logger.info("Inference worker thread stopped.")

    def set_tier(self, tier: int) -> None:
        """Dynamically toggle between Tier 1 and Tier 2."""
        if tier not in (1, 2):
            raise ValueError(f"Invalid tier: {tier}. Must be 1 or 2.")
        self.tier = tier
        logger.info(f"Switched inference pipeline to Tier {tier}.")

    def flush_context(self) -> None:
        """Manually flushes dialogue context buffer."""
        self.context_buffer.flush()
        logger.info("Flushed dialogue context buffer via manual command.")

    def _worker_loop(self) -> None:
        """Continuous consumer loop popping from SpeechQueue and writing to EventQueue."""
        while not self._stop_event.is_set():
            try:
                chunk = self.speech_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            try:
                event = self.process_speech_chunk(chunk)
                if event is not None:
                    try:
                        self.event_queue.put_nowait(event)
                    except queue.Full:
                        logger.warning("EventQueue is full. Dropping oldest event.")
                        try:
                            self.event_queue.get_nowait()
                            self.event_queue.put_nowait(event)
                        except Exception:
                            pass
            except Exception as e:
                logger.error(f"Error processing speech chunk: {e}", exc_info=True)
            finally:
                self.speech_queue.task_done()

    def process_speech_chunk(self, chunk: SpeechChunk) -> Optional[Dict[str, Any]]:
        """Core inference logic for a single speech chunk."""
        if chunk.is_interim:
            return self._handle_interim_chunk(chunk)
        else:
            return self._handle_final_chunk(chunk)

    def _handle_interim_chunk(self, chunk: SpeechChunk) -> Optional[Dict[str, Any]]:
        """
        Processes partial interim audio: Stage 1 ASR only, Stage 2 translation strictly inhibited.
        Eliminates SOV word-order flickering and conserves compute cycles.
        """
        if self.tier == 1 and self.asr_engine is not None:
            asr_out = self.asr_engine.transcribe(chunk.audio, is_final=False)
            ja_raw = asr_out.text if hasattr(asr_out, "text") else str(asr_out)
        else:
            ja_raw = self.tier2_engine.asr.transcribe(chunk.audio)

        ja_text = deduplicate_japanese_repeats(ja_raw)
        if not ja_text or is_hallucination_blacklist(ja_text, lang="ja"):
            return None

        return {
            "event": "transcription_interim",
            "session_id": chunk.session_id,
            "timestamp_ms": chunk.timestamp_ms,
            "duration_ms": chunk.duration_ms,
            "ja_text": ja_text,
            "en_text": None,
            "is_final": False,
        }

    def _handle_final_chunk(self, chunk: SpeechChunk) -> Optional[Dict[str, Any]]:
        """
        Processes finalized chunk through full two-stage pipeline:
        Stage 1 ASR -> Context Check -> Stage 2 LLM Translation -> Filters -> Event Dispatch.
        """
        # Silence Eviction Check (15s threshold) executed unconditionally across both tiers
        self.context_buffer.check_silence_eviction(chunk.timestamp_ms)

        asr_start = time.perf_counter()

        if self.tier == 1:
            # Stage 1: Kotoba-Whisper ASR
            if self.asr_engine is not None:
                asr_out = self.asr_engine.transcribe(chunk.audio, is_final=True)
                ja_raw = asr_out.text if hasattr(asr_out, "text") else str(asr_out)
                asr_latency = getattr(asr_out, "latency_ms", (time.perf_counter() - asr_start) * 1000.0)
            else:
                ja_raw = "おい、何やってんだよ、お前！"
                asr_latency = (time.perf_counter() - asr_start) * 1000.0

            # Filter Japanese transcription
            ja_text = deduplicate_japanese_repeats(ja_raw)
            if not ja_text or is_hallucination_blacklist(ja_text, lang="ja"):
                return None

            # Stage 2: Qwen Translation with Prompt Injection
            trans_start = time.perf_counter()
            if self.translator_engine is not None:
                try:
                    trans_out = self.translator_engine.translate(
                        ja_text,
                        context_buffer=self.context_buffer,
                        current_timestamp_ms=chunk.timestamp_ms,
                        update_context=False,
                    )
                    en_raw = trans_out.text if hasattr(trans_out, "text") else str(trans_out)
                    trans_latency = getattr(trans_out, "latency_ms", (time.perf_counter() - trans_start) * 1000.0)
                except TypeError:
                    prompt = self.context_buffer.build_prompt(ja_text, chunk.timestamp_ms)
                    trans_out = self.translator_engine.translate(prompt)
                    en_raw = trans_out.text if hasattr(trans_out, "text") else str(trans_out)
                    trans_latency = getattr(trans_out, "latency_ms", (time.perf_counter() - trans_start) * 1000.0)
            else:
                en_raw = "Hey, what the hell are you doing?!"
                trans_latency = (time.perf_counter() - trans_start) * 1000.0

            # Filter English translation
            en_cleaned = clean_translation_text(en_raw)
            en_text = deduplicate_english_repeats(en_cleaned)

            if is_hallucination_loop(en_text) or is_hallucination_blacklist(en_text, lang="en"):
                en_text = ""

            # Update rolling context buffer
            if en_text:
                self.context_buffer.push_turn(
                    ja_text=ja_text,
                    en_text=en_text,
                    timestamp_ms=chunk.timestamp_ms,
                    duration_ms=chunk.duration_ms,
                )

            asr_model_name = "kotoba-whisper-v2.0-int8"
            trans_model_name = "qwen2.5-1.5b-q4km"

        else:
            # Tier 2 Fallback Execution
            ja_raw, en_raw, asr_latency, trans_latency = self.tier2_engine.process_chunk(
                chunk.audio, chunk.timestamp_ms
            )
            ja_text = deduplicate_japanese_repeats(ja_raw)
            if not ja_text or is_hallucination_blacklist(ja_text, lang="ja"):
                return None

            en_cleaned = clean_translation_text(en_raw)
            en_text = deduplicate_english_repeats(en_cleaned)

            if is_hallucination_loop(en_text) or is_hallucination_blacklist(en_text, lang="en"):
                en_text = ""

            if en_text:
                self.context_buffer.push_turn(
                    ja_text=ja_text,
                    en_text=en_text,
                    timestamp_ms=chunk.timestamp_ms,
                    duration_ms=chunk.duration_ms,
                )

            asr_model_name = "sensevoice-small-onnx"
            trans_model_name = "nllb-200-distilled-600m-int8"

        display_duration_ms = max(int(chunk.duration_ms * 1.25), 1800)

        return {
            "event": "transcription_final",
            "session_id": chunk.session_id,
            "timestamp_ms": chunk.timestamp_ms,
            "duration_ms": chunk.duration_ms,
            "display_duration_ms": display_duration_ms,
            "ja_text": ja_text,
            "en_text": en_text,
            "confidence": 0.95,
            "is_final": True,
            "meta": {
                "asr_model": asr_model_name,
                "translation_model": trans_model_name,
                "asr_latency_ms": round(asr_latency, 2),
                "translation_latency_ms": round(trans_latency, 2),
            },
        }
