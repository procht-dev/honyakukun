using System.Text.Json.Serialization;

namespace HonyakuKun.UI.Models;

public record TranscriptionMeta(
    [property: JsonPropertyName("asr_model")] string? AsrModel,
    [property: JsonPropertyName("translation_model")] string? TranslationModel,
    [property: JsonPropertyName("asr_latency_ms")] double AsrLatencyMs,
    [property: JsonPropertyName("translation_latency_ms")] double TranslationLatencyMs
);

public record TranscriptionInterimEvent(
    [property: JsonPropertyName("session_id")] string SessionId,
    [property: JsonPropertyName("timestamp_ms")] long TimestampMs,
    [property: JsonPropertyName("duration_ms")] long DurationMs,
    [property: JsonPropertyName("ja_text")] string JaText,
    [property: JsonPropertyName("en_text")] string? EnText,
    [property: JsonPropertyName("is_final")] bool IsFinal
);

public record TranscriptionFinalEvent(
    [property: JsonPropertyName("session_id")] string SessionId,
    [property: JsonPropertyName("timestamp_ms")] long TimestampMs,
    [property: JsonPropertyName("duration_ms")] long DurationMs,
    [property: JsonPropertyName("display_duration_ms")] long DisplayDurationMs,
    [property: JsonPropertyName("ja_text")] string JaText,
    [property: JsonPropertyName("en_text")] string EnText,
    [property: JsonPropertyName("confidence")] double Confidence,
    [property: JsonPropertyName("is_final")] bool IsFinal,
    [property: JsonPropertyName("meta")] TranscriptionMeta? Meta
);

public record VadStateEvent(
    [property: JsonPropertyName("is_speech")] bool IsSpeech,
    [property: JsonPropertyName("probability")] double Probability,
    [property: JsonPropertyName("audio_rms_db")] double AudioRmsDb
);

public record SystemStatusEvent(
    [property: JsonPropertyName("core_status")] string CoreStatus,
    [property: JsonPropertyName("gpu_vram_used_mb")] int GpuVramUsedMb,
    [property: JsonPropertyName("inference_latency_ms")] double InferenceLatencyMs,
    [property: JsonPropertyName("gpu_utilization_pct")] double? GpuUtilizationPct,
    [property: JsonPropertyName("audio_dropped_frames")] int? AudioDroppedFrames,
    [property: JsonPropertyName("current_chunk_buffer_ms")] int? CurrentChunkBufferMs
);
