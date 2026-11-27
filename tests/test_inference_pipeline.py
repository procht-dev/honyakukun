"""
Comprehensive Unit and Integration Test Suite for Project Honyakukun Milestone 2:
Local Offline Neural Inference Pipeline.

Tests:
1. TestFiltersAndSanitization: Deduplication, code fences, prefixes, hallucination loops & blacklists.
2. TestContextBuffer: FIFO deque capacity, silence watchdog (15s), relative indexing, ChatML prompt structure.
3. TestStage1ASR: ASRResult dataclass, acoustic gating (-45 dBFS), CPU fallback compute types, mock transcription.
4. TestStage2Translator: Parameter enforcement (n_ctx=512, n_threads=4), zero-anaphora evaluation, mock translation.
5. TestTier2FallbackEngine: SenseVoiceSmall & NLLB-200 fallback integration, latency metrics.
6. TestInferencePipelineIntegration: Queue orchestration, asymmetric streaming (interim suppression), tier switching.

100% offline runnable in pytest without external network or GPU weight download dependencies.
"""

import queue
import time
import numpy as np
import pytest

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
from honyaku_core.inference.fallback_tier2 import (
    Tier2ASREngine,
    Tier2TranslatorEngine,
    Tier2InferenceEngine,
)
from honyaku_core.inference.filters import (
    clean_translation_text,
    clean_translation,
    deduplicate_japanese_repeats,
    deduplicate_english_repeats,
    is_hallucination_loop,
    is_hallucination_blacklist,
)
from honyaku_core.inference.pipeline import (
    SpeechChunk,
    InferencePipeline,
)
from honyaku_core.inference.translator import (
    QwenTranslator,
    TranslationResult,
    TranslatorBackend,
    ENFORCED_N_CTX,
    ENFORCED_N_BATCH,
    ENFORCED_N_THREADS,
)


# ============================================================================
# 1. Filters & Sanitization Tests
# ============================================================================
class TestFiltersAndSanitization:
    """Tests for regex deduplication, artifact cleaning, and hallucination guardrails."""

    def test_clean_translation_text_code_fences(self):
        raw_markdown = "```markdown\nWhat are you doing?\n```"
        assert clean_translation_text(raw_markdown) == "What are you doing?"

        raw_json = "```json\nHey, look at that!\n```"
        assert clean_translation_text(raw_json) == "Hey, look at that!"

        raw_generic = "```\nRun away!\n```"
        assert clean_translation_text(raw_generic) == "Run away!"

        # Multi-backtick and nested fences
        four_backticks = "````markdown\n```\nDeep content\n```\n````"
        assert clean_translation_text(four_backticks) == "Deep content"

    def test_clean_translation_text_prefixes(self):
        cases = [
            ("Translation: Where did you go?", "Where did you go?"),
            ("English: Where did you go?", "Where did you go?"),
            ("English subtitle: Where did you go?", "Where did you go?"),
            ("English SUBTTL: Where did you go?", "Where did you go?"),
            ("Subtitles: Where did you go?", "Where did you go?"),
            ("punchy_translation: Where did you go?", "Where did you go?"),
            ("JA: どこに行った？ EN: Where did you go?", "どこに行った？ EN: Where did you go?"),
            ("EN: Where did you go?", "Where did you go?"),
            ("FLAWED_EN: Where did you go?", "Where did you go?"),
            ("Here is the English translation: Where did you go?", "Where did you go?"),
            # Parenthesized and bracketed prefix descriptors
            ("English (Strict Grammar): Where did you go?", "Where did you go?"),
            ("Translation (casual): Where did you go?", "Where did you go?"),
            ("English [formal]: Where did you go?", "Where did you go?"),
            ("Subtitles (anime style): Where did you go?", "Where did you go?"),
            ("punchy_translation (short): Where did you go?", "Where did you go?"),
        ]
        for inp, expected in cases:
            assert clean_translation_text(inp) == expected

    def test_clean_translation_text_quotes_and_notes(self):
        cases = [
            ('"Hey, what are you doing?"', "Hey, what are you doing?"),
            ("'Wait for me!'", "Wait for me!"),
            ("“Seriously?!”", "Seriously?!"),
            ("「大丈夫ですか？」", "大丈夫ですか？"),
            ("『信じられない』", "信じられない"),
            ("She left... (whispering)", "She left..."),
            ("What's up? (shocked expression)", "What's up?"),
            ("She left... [TL Note: Subject omitted]", "She left..."),
            ("Failed to save... (failed to translate)", "Failed to save..."),
            # Nested parentheticals and sound effects
            ("(Note: (whispering) please be quiet) Welcome!", "Welcome!"),
            ("Wait... (unintelligible)", "Wait..."),
            ("No way! (screaming)", "No way!"),
            ("I can't believe it (crying) (gasping)", "I can't believe it"),
        ]
        for inp, expected in cases:
            assert clean_translation_text(inp) == expected

    def test_clean_translation_alias(self):
        assert clean_translation('English subtitle: "Hello!"') == "Hello!"

    def test_deduplicate_japanese_repeats(self):
        # Character repetitions (>= 3 consecutive chars)
        assert deduplicate_japanese_repeats("ああああああ") == "ああ"
        assert deduplicate_japanese_repeats("うううううううう") == "ああ".replace("あ", "う")

        # 3-8 character phrase repetitions (>= 2 times)
        assert deduplicate_japanese_repeats("ありがとうありがとうありがとう") == "ありがとう"
        assert deduplicate_japanese_repeats("何これ何これ何これ何これ") == "何これ"
        assert deduplicate_japanese_repeats("ちょっと待ってちょっと待って") == "ちょっと待って"

        # Preservation of legitimate 2-character reduplications (畳語) and onomatopoeia
        assert deduplicate_japanese_repeats("いよいよ始まる") == "いよいよ始まる"
        assert deduplicate_japanese_repeats("だんだん寒くなってきた。") == "だんだん寒くなってきた。"
        assert deduplicate_japanese_repeats("勝負はまだまだこれからだ！") == "勝負はまだまだこれからだ！"
        assert deduplicate_japanese_repeats("ギリギリセーフ！") == "ギリギリセーフ！"
        assert deduplicate_japanese_repeats("胸がドキドキする。") == "胸がドキドキする。"
        assert deduplicate_japanese_repeats("そろそろ行こうか。") == "そろそろ行こうか。"
        assert deduplicate_japanese_repeats("事態はますます悪化している。") == "事態はますます悪化している。"
        assert deduplicate_japanese_repeats("キラキラ光る") == "キラキラ光る"
        assert deduplicate_japanese_repeats("明日がワクワク楽しみだ。") == "明日がワクワク楽しみだ。"
        assert deduplicate_japanese_repeats("日本語がペラペラだ。") == "日本語がペラペラだ。"
        assert deduplicate_japanese_repeats("ニコニコ笑っている") == "ニコニコ笑っている"
        assert deduplicate_japanese_repeats("バタバタと忙しい") == "バタバタと忙しい"

        # 2-character sequences repeated >= 3 times collapse correctly
        assert deduplicate_japanese_repeats("まだまだまだまだまだまだ") == "まだまだ"
        assert deduplicate_japanese_repeats("いよいよいよ") == "いよいよ"
        assert deduplicate_japanese_repeats("これこれこれ") == "これ"
        assert deduplicate_japanese_repeats("ダメダメダメ") == "ダメ"

    def test_deduplicate_english_repeats(self):
        # Repeated sentences
        assert deduplicate_english_repeats("Thank you. Thank you. Thank you.") == "Thank you."
        assert deduplicate_english_repeats("I don't know! I don't know! I don't know!") == "I don't know!"

        # Repeated words (>= 3 repeats collapse to single word)
        assert deduplicate_english_repeats("no no no no no") == "no"
        assert deduplicate_english_repeats("Wait wait wait") == "Wait"
        assert deduplicate_english_repeats("no, no, no, no") == "no"
        assert deduplicate_english_repeats("Wait... wait... wait!") == "Wait!"

        # Legitimate 2-word pairs preserved (not collapsed)
        assert deduplicate_english_repeats("I know that that is true.") == "I know that that is true."
        assert deduplicate_english_repeats("He had had a very difficult day.") == "He had had a very difficult day."
        assert deduplicate_english_repeats("Bye bye! See you tomorrow.") == "Bye bye! See you tomorrow."
        assert deduplicate_english_repeats("It was so so.") == "It was so so."
        assert deduplicate_english_repeats("Knock knock, anyone home?") == "Knock knock, anyone home?"

        # Repeated phrases
        assert deduplicate_english_repeats("What are you doing? What are you doing?") == "What are you doing?"

    def test_deduplicate_english_redos_stress(self):
        """Verifies that unpunctuated long texts do not trigger catastrophic ReDoS backtracking."""
        long_unpunctuated = "word " * 4000  # 20,000 characters
        t0 = time.perf_counter()
        result = deduplicate_english_repeats(long_unpunctuated)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        # Must execute comfortably under 50ms (typically ~1-3ms)
        assert elapsed_ms < 50.0, f"ReDoS vulnerability detected: took {elapsed_ms:.2f}ms"
        assert len(result) < len(long_unpunctuated)

    def test_is_hallucination_loop(self):
        # Repetitive degenerate loop with >=8 words and < 0.40 unique ratio
        loop_text = "no no no no no no no no no no no no"
        assert is_hallucination_loop(loop_text, threshold=0.40) is True

        # Normal diverse sentence
        normal_text = "Hey Misaki, did you find the store that Ken was talking about?"
        assert is_hallucination_loop(normal_text, threshold=0.40) is False

        # Short sentence under 8 words (should not be rejected solely on ratio)
        short_text = "no no no no"
        assert is_hallucination_loop(short_text, threshold=0.40) is False

    def test_is_hallucination_blacklist(self):
        # Known Japanese YouTube/Whisper artifacts
        assert is_hallucination_blacklist("ご視聴ありがとうございました", lang="ja") is True
        assert is_hallucination_blacklist("チャンネル登録よろしくお願いします", lang="ja") is True
        assert is_hallucination_blacklist("高評価もお願いします", lang="ja") is True
        assert is_hallucination_blacklist("おい、何やってんだよ！", lang="ja") is False

        # Known English YouTube/Whisper artifacts
        assert is_hallucination_blacklist("Thank you for watching!", lang="en") is True
        assert is_hallucination_blacklist("Please like and subscribe", lang="en") is True
        assert is_hallucination_blacklist("Subtitles by Community", lang="en") is True
        assert is_hallucination_blacklist("Where did she go?", lang="en") is False


# ============================================================================
# 2. Dialogue Context Buffer Tests
# ============================================================================
class TestContextBuffer:
    """Tests for rolling FIFO capacity, 15s silence eviction, and ChatML prompt assembly."""

    def test_fifo_turn_capacity(self):
        buf = DialogueContextBuffer(max_turns=2)
        assert buf.is_empty is True
        assert buf.turn_count == 0

        # Push Turn 1
        t1 = buf.push_turn("美咲ちゃん、どこに行ったの？", "Where did Misaki go?", 1000, 1500)
        assert buf.turn_count == 1
        assert t1.turn_id == 1

        # Push Turn 2
        t2 = buf.push_turn("ちょっと買い物に出かけたみたい。", "Looks like she stepped out to buy something.", 3000, 2000)
        assert buf.turn_count == 2
        assert t2.turn_id == 2

        # Push Turn 3 (should evict Turn 1)
        t3 = buf.push_turn("行っちゃった…", "She left...", 6000, 1000)
        assert buf.turn_count == 2
        turns = buf.get_turns()
        assert len(turns) == 2
        assert turns[0].turn_id == 2
        assert turns[1].turn_id == 3

    def test_cold_start_prompt_formatting(self):
        buf = DialogueContextBuffer(max_turns=2)
        prompt = buf.build_prompt("おい、何やってんだよ、お前！")

        # Must strictly have ChatML structure
        assert prompt.startswith("<|im_start|>system\n")
        assert SYSTEM_PROMPT_ANIME in prompt
        assert "<|im_end|>\n<|im_start|>user\n" in prompt

        # In cold start (K=0), [Dialogue Context] must NOT appear
        assert "[Dialogue Context]" not in prompt
        assert "[Current Utterance to Translate]\nJA: おい、何やってんだよ、お前！" in prompt
        assert prompt.endswith("<|im_end|>\n<|im_start|>assistant\n")

    def test_active_context_prompt_formatting(self):
        buf = DialogueContextBuffer(max_turns=2)
        buf.push_turn("美咲ちゃん、どこに行ったの？", "Where did Misaki go?", 1000, 1500)
        buf.push_turn("ちょっと買い物に出かけたみたい。", "Looks like she stepped out to buy something.", 3000, 2000)

        prompt = buf.build_prompt("行っちゃった…", current_timestamp_ms=6000)
        assert "[Dialogue Context]" in prompt
        assert "Turn -2:\nJA: 美咲ちゃん、どこに行ったの？\nEN: Where did Misaki go?" in prompt
        assert "Turn -1:\nJA: ちょっと買い物に出かけたみたい。\nEN: Looks like she stepped out to buy something." in prompt
        assert "[Current Utterance to Translate]\nJA: 行っちゃった…" in prompt

    def test_silence_eviction_timeout(self):
        buf = DialogueContextBuffer(max_turns=2, silence_eviction_timeout_ms=15000)
        # Speech ends at 1000 + 2000 = 3000ms
        buf.push_turn("美咲ちゃん、どこに行ったの？", "Where did Misaki go?", 1000, 2000)

        # Gap = 17500 - 3000 = 14500ms (< 15000ms) -> No eviction
        evicted = buf.check_silence_eviction(current_timestamp_ms=17500)
        assert evicted is False
        assert buf.turn_count == 1

        # Gap = 18001 - 3000 = 15001ms (>= 15000ms) -> Eviction triggered
        evicted = buf.check_silence_eviction(current_timestamp_ms=18001)
        assert evicted is True
        assert buf.turn_count == 0
        assert buf.is_empty is True

    def test_push_turn_defensive_silence_eviction(self):
        """Verifies push_turn defensively evicts stale turns on >=15s silence gap at entry."""
        buf = DialogueContextBuffer(max_turns=2, silence_eviction_timeout_ms=15000)
        # Turn 1: ends at 1000 + 1500 = 2500ms
        buf.push_turn("美咲ちゃん、どこに行ったの？", "Where did Misaki go?", 1000, 1500)
        assert buf.turn_count == 1

        # Turn 2: pushed directly with ts=18000ms (gap = 15500ms >= 15000ms)
        t2 = buf.push_turn("行っちゃった…", "She left...", 18000, 1000)
        assert buf.turn_count == 1
        assert t2.turn_id == 2
        turns = buf.get_turns()
        assert len(turns) == 1
        assert turns[0].timestamp_ms == 18000

    def test_manual_flush(self):
        buf = DialogueContextBuffer(max_turns=2)
        buf.push_turn("テスト1", "Test 1", 1000)
        buf.push_turn("テスト2", "Test 2", 2000)
        assert buf.turn_count == 2

        buf.flush()
        assert buf.is_empty is True
        assert buf.turn_count == 0
        assert buf.format_context_block() == ""

    def test_chat_messages_structure(self):
        buf = DialogueContextBuffer(max_turns=2)
        buf.push_turn("美咲ちゃん、どこに行ったの？", "Where did Misaki go?", 1000)
        messages = buf.build_chat_messages("行っちゃった…")
        assert len(messages) == 2
        assert messages[0]["role"] == "system"
        assert messages[0]["content"] == SYSTEM_PROMPT_ANIME
        assert messages[1]["role"] == "user"
        assert "Turn -1:" in messages[1]["content"]

    def test_push_turn_signatures_and_keyword_arguments(self):
        """Verifies push_turn handles mixed positional/keyword timestamp and duration."""
        buf = DialogueContextBuffer(max_turns=3)

        # Keyword timestamp_ms and duration_ms with positional text
        t1 = buf.push_turn("美咲ちゃん、どこに行ったの？", "Where did Misaki go?", timestamp_ms=5000, duration_ms=1200)
        assert t1.timestamp_ms == 5000
        assert t1.duration_ms == 1200
        assert t1.ja_text == "美咲ちゃん、どこに行ったの？"
        assert t1.en_text == "Where did Misaki go?"

        # 4 positional: ja, en, ts, dur
        t2 = buf.push_turn("ちょっと待って", "Wait a minute", 8000, 1500)
        assert t2.timestamp_ms == 8000
        assert t2.duration_ms == 1500

        # 4 positional: ts, ja, en, dur
        t3 = buf.push_turn(12000, "行っちゃった…", "She left...", 1000)
        assert t3.timestamp_ms == 12000
        assert t3.ja_text == "行っちゃった…"
        assert t3.en_text == "She left..."
        assert t3.duration_ms == 1000


# ============================================================================
# 3. Stage 1 Japanese ASR Tests
# ============================================================================
class TestStage1ASR:
    """Tests for Stage 1 Japanese ASR contracts, acoustic gating, and mock engine."""

    def test_asr_result_dataclass(self):
        res = ASRResult(
            text="美咲ちゃん、どこに行ったの？",
            language="ja",
            duration_ms=1500.0,
            latency_ms=42.5,
            confidence=0.98,
            is_final=True,
            no_speech_prob=0.01,
            compression_ratio=1.1,
            segments=[{"id": 0, "text": "美咲ちゃん、どこに行ったの？"}],
        )
        assert res.text == "美咲ちゃん、どこに行ったの？"
        assert res.language == "ja"
        assert res.duration_ms == 1500.0
        assert res.latency_ms == 42.5
        assert res.confidence == 0.98
        assert res.is_final is True
        assert len(res.segments) == 1

    def test_mock_asr_engine_deterministic(self):
        engine = MockASREngine(simulated_latency_ms=0.0)
        # Synthetic audio: 1.5s 16kHz sine wave
        audio_1500ms = (0.5 * np.sin(np.linspace(0, 1000, 24000))).astype(np.float32)
        res = engine.transcribe(audio_1500ms, is_final=True)
        assert res.text == "美咲ちゃん、どこに行ったの？"
        assert res.language == "ja"
        assert res.is_final is True
        assert res.confidence > 0.9

        # Interim call on 1.5s audio returns partial
        res_interim = engine.transcribe(audio_1500ms, is_final=False)
        assert res_interim.is_final is False
        assert "美咲ちゃん" in res_interim.text

    def test_acoustic_sanity_filter(self):
        engine = MockASREngine()

        # Pure silence (RMS = 0.0 < -45 dBFS)
        silence = np.zeros(16000, dtype=np.float32)
        res = engine.transcribe(silence)
        assert res.text == ""
        assert res.confidence == 0.0

        # Sub-threshold whisper/noise (< -45 dBFS = 0.0056 RMS)
        quiet_noise = (np.random.normal(0, 0.001, 16000)).astype(np.float32)
        res_quiet = engine.transcribe(quiet_noise)
        assert res_quiet.text == ""

        # Micro-chunk under 800 samples (50ms)
        micro_chunk = np.ones(500, dtype=np.float32) * 0.5
        res_micro = engine.transcribe(micro_chunk)
        assert res_micro.text == ""

    def test_create_asr_engine_factory(self):
        engine = create_asr_engine(mock=True)
        assert engine.is_mock is True
        assert engine.device == "mock"
        assert engine.compute_type == "mock"

    def test_kotoba_whisper_cpu_fallback_compute_type(self):
        """Verifies that resolving compute type on CPU maps int8_float16 to int8."""
        # Use KotobaWhisperEngine method directly without instantiating model weights
        engine_cls = KotobaWhisperEngine
        dev, c_type = engine_cls._resolve_device_and_compute_type(None, "cpu", "int8_float16")
        assert dev == "cpu"
        assert c_type == "int8"

    def test_nan_inf_acoustic_gating_and_squeezing(self):
        """Verifies NaN/Inf audio rejection and multidimensional array squeezing."""
        engine = MockASREngine()

        # Pure NaN audio rejected as silence
        nan_audio = np.full(16000, np.nan, dtype=np.float32)
        res_nan = engine.transcribe(nan_audio)
        assert res_nan.text == ""
        assert res_nan.confidence == 0.0

        # Pure Inf audio rejected as silence
        inf_audio = np.full(16000, np.inf, dtype=np.float32)
        res_inf = engine.transcribe(inf_audio)
        assert res_inf.text == ""
        assert res_inf.confidence == 0.0

        # Multidimensional squeezable audio array shape (1, 16000)
        sine_2d = (0.5 * np.sin(np.linspace(0, 1000, 16000))).astype(np.float32).reshape(1, 16000)
        res_2d = engine.transcribe(sine_2d)
        assert res_2d.text != ""
        assert res_2d.duration_ms == 1000.0

        # KotobaWhisperEngine preprocessing rejects pure non-finite audio
        class DummyWhisper(KotobaWhisperEngine):
            def __init__(self):
                self.MIN_SAMPLES = 800
                self.ACOUSTIC_SILENCE_DBFS = -45.0

        whisper_stub = DummyWhisper()
        out_nan, dur_nan = whisper_stub._preprocess_audio(nan_audio)
        assert out_nan is None
        assert dur_nan == 1000.0

        out_inf, dur_inf = whisper_stub._preprocess_audio(inf_audio)
        assert out_inf is None
        assert dur_inf == 1000.0


# ============================================================================
# 4. Stage 2 Translator Tests
# ============================================================================
class TestStage2Translator:
    """Tests for Stage 2 LLM translation, ChatML prompt injection, and zero-anaphora."""

    def test_enforced_parameters(self):
        translator = QwenTranslator(mock=True)
        assert translator.n_ctx == ENFORCED_N_CTX
        assert translator.n_ctx == 512
        assert translator.n_batch == ENFORCED_N_BATCH
        assert translator.n_batch == 512
        assert translator.n_threads == ENFORCED_N_THREADS
        assert translator.n_threads == 4

    def test_translator_mock_execution(self):
        translator = QwenTranslator(mock=True)
        res = translator.translate("おい、何やってんだよ、お前！")
        assert isinstance(res, TranslationResult)
        assert res.text == "Hey, what the hell are you doing?!"
        assert res.backend_used == "mock"

    def test_zero_anaphora_mock_resolution(self):
        translator = QwenTranslator(mock=True)
        ctx = DialogueContextBuffer(max_turns=2)

        # Case A: Context contains Misaki -> 'She left...'
        ctx.push_turn("美咲ちゃん、どこに行ったの？", "Where did Misaki go?", 1000)
        res_she = translator.translate("行っちゃった…", context_buffer=ctx)
        assert res_she.text == "She left..."

        # Case B: Context contains Ken -> 'He left...'
        ctx.flush()
        ctx.push_turn("Kenはどこに行った？", "Where did Ken go?", 2000)
        res_he = translator.translate("行っちゃった…", context_buffer=ctx)
        assert res_he.text == "He left..."

    def test_clean_translation_integration(self):
        translator = QwenTranslator(mock=True)
        # Test cleaning logic
        assert translator.translate("").text == ""
        assert translator.translate("   ").text == ""


# ============================================================================
# 5. Fallback Tier 2 Engine Tests
# ============================================================================
class TestTier2FallbackEngine:
    """Tests for ultra-fast Tier 2 fallback engine (SenseVoice + NLLB-200)."""

    def test_tier2_asr_mock(self):
        engine = Tier2ASREngine(mock=True)
        audio = (0.5 * np.sin(np.linspace(0, 1000, 16000))).astype(np.float32) # 1.0s
        ja_text = engine.transcribe(audio)
        assert ja_text == "ありがとう"

    def test_tier2_translator_mock(self):
        engine = Tier2TranslatorEngine(mock=True)
        en_text = engine.translate("おい、何やってんだよ！")
        assert en_text == "Hey, what are you doing?!"

    def test_tier2_unified_process_chunk(self):
        engine = Tier2InferenceEngine(mock=True)
        audio = (0.5 * np.sin(np.linspace(0, 1000, 32000))).astype(np.float32) # 2.0s
        ja_text, en_text, asr_lat, trans_lat = engine.process_chunk(audio, timestamp_ms=5000)
        assert ja_text == "美咲ちゃん、どこに行ったの？"
        assert en_text == "Where did Misaki go?"
        assert asr_lat >= 0.0
        assert trans_lat >= 0.0


# ============================================================================
# 6. Inference Pipeline Integration Tests
# ============================================================================
class TestInferencePipelineIntegration:
    """End-to-end integration tests for InferencePipeline queue orchestration."""

    def test_interim_chunk_emits_interim_event(self):
        speech_q = queue.Queue(maxsize=8)
        event_q = queue.Queue(maxsize=64)
        pipeline = InferencePipeline(speech_queue=speech_q, event_queue=event_q, mock=True)

        audio = (0.5 * np.sin(np.linspace(0, 1000, 24000))).astype(np.float32)
        chunk = SpeechChunk(
            audio=audio,
            timestamp_ms=2000,
            duration_ms=1500,
            is_interim=True,
            session_id="test_session",
        )
        event = pipeline.process_speech_chunk(chunk)

        assert event is not None
        assert event["event"] == "transcription_interim"
        assert event["session_id"] == "test_session"
        assert event["timestamp_ms"] == 2000
        assert event["duration_ms"] == 1500
        assert event["ja_text"] != ""
        # CRITICAL ARCHITECTURE REQUIREMENT: LLM translation strictly inhibited during interim
        assert event["en_text"] is None
        assert event["is_final"] is False

    def test_final_chunk_emits_final_event(self):
        speech_q = queue.Queue(maxsize=8)
        event_q = queue.Queue(maxsize=64)
        pipeline = InferencePipeline(speech_queue=speech_q, event_queue=event_q, mock=True)

        audio = (0.5 * np.sin(np.linspace(0, 1000, 24000))).astype(np.float32)
        chunk = SpeechChunk(
            audio=audio,
            timestamp_ms=1000,
            duration_ms=1500,
            is_interim=False,
            session_id="test_session",
        )
        event = pipeline.process_speech_chunk(chunk)

        assert event is not None
        assert event["event"] == "transcription_final"
        assert event["session_id"] == "test_session"
        assert event["timestamp_ms"] == 1000
        assert event["duration_ms"] == 1500
        assert event["display_duration_ms"] >= 1800
        assert event["ja_text"] == "美咲ちゃん、どこに行ったの？"
        assert event["en_text"] == "Where did Misaki go?"
        assert event["is_final"] is True
        assert "meta" in event
        assert event["meta"]["asr_model"] == "kotoba-whisper-v2.0-int8"
        assert event["meta"]["translation_model"] == "qwen2.5-1.5b-q4km"

    def test_multi_turn_pipeline_context_accumulation(self):
        speech_q = queue.Queue(maxsize=8)
        event_q = queue.Queue(maxsize=64)
        pipeline = InferencePipeline(speech_queue=speech_q, event_queue=event_q, mock=True)

        # Turn 1: 1.5s speech -> 'Where did Misaki go?'
        audio1 = (0.5 * np.sin(np.linspace(0, 1000, 24000))).astype(np.float32)
        chunk1 = SpeechChunk(audio=audio1, timestamp_ms=1000, duration_ms=1500, is_interim=False)
        pipeline.process_speech_chunk(chunk1)
        assert pipeline.context_buffer.turn_count == 1

        # Turn 2: 3.2s speech -> 'Looks like she stepped out to buy something.'
        audio2 = (0.5 * np.sin(np.linspace(0, 1000, 51200))).astype(np.float32)
        chunk2 = SpeechChunk(audio=audio2, timestamp_ms=3000, duration_ms=3200, is_interim=False)
        pipeline.process_speech_chunk(chunk2)
        assert pipeline.context_buffer.turn_count == 2

    def test_pipeline_silence_eviction_integration(self):
        speech_q = queue.Queue(maxsize=8)
        event_q = queue.Queue(maxsize=64)
        pipeline = InferencePipeline(speech_queue=speech_q, event_queue=event_q, mock=True)

        # Turn 1: ends at 1000 + 1500 = 2500ms
        audio1 = (0.5 * np.sin(np.linspace(0, 1000, 24000))).astype(np.float32)
        chunk1 = SpeechChunk(audio=audio1, timestamp_ms=1000, duration_ms=1500, is_interim=False)
        pipeline.process_speech_chunk(chunk1)
        assert pipeline.context_buffer.turn_count == 1

        # Turn 2 arriving at timestamp 18000ms (gap = 18000 - 2500 = 15500ms >= 15000ms)
        chunk2 = SpeechChunk(audio=audio1, timestamp_ms=18000, duration_ms=1500, is_interim=False)
        pipeline.process_speech_chunk(chunk2)

        # Turn 1 was evicted prior to translation; Turn 2 is now the only turn in buffer
        assert pipeline.context_buffer.turn_count == 1
        turns = pipeline.context_buffer.get_turns()
        assert turns[0].timestamp_ms == 18000

    def test_pipeline_tier2_silence_eviction_integration(self):
        """Verifies that a SpeechChunk arriving in Tier 2 after a >=15,000ms silence gap flushes prior turns."""
        speech_q = queue.Queue(maxsize=8)
        event_q = queue.Queue(maxsize=64)
        pipeline = InferencePipeline(speech_queue=speech_q, event_queue=event_q, tier=1, mock=True)

        # Turn 1 (Tier 1): ends at 1000 + 1500 = 2500ms
        audio = (0.5 * np.sin(np.linspace(0, 1000, 24000))).astype(np.float32)
        chunk1 = SpeechChunk(audio=audio, timestamp_ms=1000, duration_ms=1500, is_interim=False)
        ev1 = pipeline.process_speech_chunk(chunk1)
        assert ev1 is not None
        assert pipeline.context_buffer.turn_count == 1
        assert pipeline.context_buffer.get_turns()[0].timestamp_ms == 1000

        # Dynamic switch to Tier 2
        pipeline.set_tier(2)
        assert pipeline.tier == 2

        # Turn 2 arriving in Tier 2 at 18000ms (gap = 18000 - 2500 = 15500ms >= 15000ms)
        chunk2 = SpeechChunk(audio=audio, timestamp_ms=18000, duration_ms=1500, is_interim=False)
        ev2 = pipeline.process_speech_chunk(chunk2)
        assert ev2 is not None
        assert ev2["meta"]["asr_model"] == "sensevoice-small-onnx"

        # Prior turn from Tier 1 MUST be evicted; only Turn 2 remains in context buffer
        assert pipeline.context_buffer.turn_count == 1
        turns = pipeline.context_buffer.get_turns()
        assert turns[0].timestamp_ms == 18000
        assert turns[0].turn_id == 2

        # Consecutive Turn 3 in Tier 2 arriving after another >=15,000ms silence gap (35000ms)
        chunk3 = SpeechChunk(audio=audio, timestamp_ms=35000, duration_ms=1500, is_interim=False)
        ev3 = pipeline.process_speech_chunk(chunk3)
        assert ev3 is not None
        assert pipeline.context_buffer.turn_count == 1
        turns3 = pipeline.context_buffer.get_turns()
        assert turns3[0].timestamp_ms == 35000
        assert turns3[0].turn_id == 3

    def test_pipeline_tier_switch(self):
        speech_q = queue.Queue(maxsize=8)
        event_q = queue.Queue(maxsize=64)
        pipeline = InferencePipeline(speech_queue=speech_q, event_queue=event_q, tier=1, mock=True)

        # Process with Tier 1
        audio = (0.5 * np.sin(np.linspace(0, 1000, 24000))).astype(np.float32)
        chunk = SpeechChunk(audio=audio, timestamp_ms=1000, duration_ms=1500, is_interim=False)
        ev1 = pipeline.process_speech_chunk(chunk)
        assert ev1["meta"]["asr_model"] == "kotoba-whisper-v2.0-int8"

        # Switch to Tier 2
        pipeline.set_tier(2)
        assert pipeline.tier == 2
        ev2 = pipeline.process_speech_chunk(chunk)
        assert ev2["meta"]["asr_model"] == "sensevoice-small-onnx"
        assert ev2["meta"]["translation_model"] == "nllb-200-distilled-600m-int8"

    def test_pipeline_thread_start_stop(self):
        speech_q = queue.Queue(maxsize=8)
        event_q = queue.Queue(maxsize=64)
        pipeline = InferencePipeline(speech_queue=speech_q, event_queue=event_q, mock=True)

        pipeline.start()
        assert pipeline._worker_thread is not None
        assert pipeline._worker_thread.is_alive()

        # Send chunk through queue
        audio = (0.5 * np.sin(np.linspace(0, 1000, 24000))).astype(np.float32)
        chunk = SpeechChunk(audio=audio, timestamp_ms=1000, duration_ms=1500, is_interim=False)
        speech_q.put(chunk)

        # Receive from event queue
        event = event_q.get(timeout=2.0)
        assert event is not None
        assert event["event"] == "transcription_final"

        # Graceful stop
        pipeline.stop(timeout=2.0)
        assert pipeline._worker_thread is None
