"""
Honyakukun Neural Inference Subsystem (Milestone 2).
Exposes Japanese ASR (Kotoba-Whisper), rolling dialogue context buffer,
neural translation (Qwen2.5-1.5B), anti-hallucination filters, and Tier 2 fallback.
"""

from honyaku_core.inference.asr import (
    ASRResult,
    BaseASREngine,
    KotobaWhisperEngine,
    MockASREngine,
    create_asr_engine,
)
from honyaku_core.inference.context_buffer import (
    DialogueTurn,
    DialogueContextBuffer,
    SYSTEM_PROMPT_ANIME,
)
from honyaku_core.inference.translator import (
    TranslatorBackend,
    TranslationResult,
    QwenTranslator,
    clean_translation,
    MOCK_ANIME_DICTIONARY,
    ENFORCED_N_CTX,
    ENFORCED_N_BATCH,
    ENFORCED_N_THREADS,
)
from honyaku_core.inference.filters import (
    clean_translation_text,
    deduplicate_japanese_repeats,
    deduplicate_english_repeats,
    is_hallucination_loop,
    is_hallucination_blacklist,
)
from honyaku_core.inference.fallback_tier2 import (
    Tier2ASREngine,
    Tier2TranslatorEngine,
    Tier2InferenceEngine,
)
from honyaku_core.inference.pipeline import (
    SpeechChunk,
    InferencePipeline,
)

__all__ = [
    "ASRResult",
    "BaseASREngine",
    "KotobaWhisperEngine",
    "MockASREngine",
    "create_asr_engine",
    "DialogueTurn",
    "DialogueContextBuffer",
    "SYSTEM_PROMPT_ANIME",
    "TranslatorBackend",
    "TranslationResult",
    "QwenTranslator",
    "clean_translation",
    "clean_translation_text",
    "deduplicate_japanese_repeats",
    "deduplicate_english_repeats",
    "is_hallucination_loop",
    "is_hallucination_blacklist",
    "MOCK_ANIME_DICTIONARY",
    "ENFORCED_N_CTX",
    "ENFORCED_N_BATCH",
    "ENFORCED_N_THREADS",
    "Tier2ASREngine",
    "Tier2TranslatorEngine",
    "Tier2InferenceEngine",
    "SpeechChunk",
    "InferencePipeline",
]
