using System.Text.Json;
using HonyakuKun.UI.Models;

namespace HonyakuKun.UI.Tests;

public class SubtitleEventSerializationTests
{
    [Fact]
    public void Deserialize_TranscriptionInterim_ParsesNullEnText()
    {
        string json = """
        {
          "event": "transcription_interim",
          "session_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
          "timestamp_ms": 142050,
          "duration_ms": 2100,
          "ja_text": "おい、何やってんだよ...",
          "en_text": null,
          "is_final": false
        }
        """;

        var evt = JsonSerializer.Deserialize<TranscriptionInterimEvent>(json);
        Assert.NotNull(evt);
        Assert.Equal("9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d", evt.SessionId);
        Assert.Equal(142050, evt.TimestampMs);
        Assert.Equal(2100, evt.DurationMs);
        Assert.Equal("おい、何やってんだよ...", evt.JaText);
        Assert.Null(evt.EnText);
        Assert.False(evt.IsFinal);
    }

    [Fact]
    public void Deserialize_TranscriptionFinal_ParsesMetadataAndLatencies()
    {
        string json = """
        {
          "event": "transcription_final",
          "session_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
          "timestamp_ms": 142050,
          "duration_ms": 1850,
          "display_duration_ms": 2800,
          "ja_text": "おい、何やってんだよ、お前！",
          "en_text": "Hey, what the hell are you doing?!",
          "confidence": 0.942,
          "is_final": true,
          "meta": {
            "asr_model": "kotoba-whisper-v2.0-int8",
            "translation_model": "qwen2.5-1.5b-q4km",
            "asr_latency_ms": 42.4,
            "translation_latency_ms": 91.8
          }
        }
        """;

        var evt = JsonSerializer.Deserialize<TranscriptionFinalEvent>(json);
        Assert.NotNull(evt);
        Assert.Equal(1850, evt.DurationMs);
        Assert.Equal(2800, evt.DisplayDurationMs);
        Assert.Equal("おい、何やってんだよ、お前！", evt.JaText);
        Assert.Equal("Hey, what the hell are you doing?!", evt.EnText);
        Assert.Equal(0.942, evt.Confidence);
        Assert.True(evt.IsFinal);
        Assert.NotNull(evt.Meta);
        Assert.Equal("kotoba-whisper-v2.0-int8", evt.Meta.AsrModel);
        Assert.Equal(42.4, evt.Meta.AsrLatencyMs);
        Assert.Equal(91.8, evt.Meta.TranslationLatencyMs);
    }

    [Fact]
    public void Deserialize_VadState_ParsesSpeechAndRms()
    {
        string json = """
        {
          "event": "vad_state",
          "is_speech": true,
          "probability": 0.884,
          "audio_rms_db": -22.4
        }
        """;

        var evt = JsonSerializer.Deserialize<VadStateEvent>(json);
        Assert.NotNull(evt);
        Assert.True(evt.IsSpeech);
        Assert.Equal(0.884, evt.Probability);
        Assert.Equal(-22.4, evt.AudioRmsDb);
    }

    [Fact]
    public void Deserialize_SystemStatus_ParsesCanonicalVramAndHealth()
    {
        string json = """
        {
          "event": "system_status",
          "core_status": "ok",
          "gpu_vram_used_mb": 2340,
          "inference_latency_ms": 142,
          "gpu_utilization_pct": 28,
          "audio_dropped_frames": 0,
          "current_chunk_buffer_ms": 320
        }
        """;

        var evt = JsonSerializer.Deserialize<SystemStatusEvent>(json);
        Assert.NotNull(evt);
        Assert.Equal("ok", evt.CoreStatus);
        Assert.Equal(2340, evt.GpuVramUsedMb);
        Assert.Equal(142, evt.InferenceLatencyMs);
        Assert.Equal(28, evt.GpuUtilizationPct);
        Assert.Equal(0, evt.AudioDroppedFrames);
        Assert.Equal(320, evt.CurrentChunkBufferMs);
    }

    [Fact]
    public void Serialize_UiCommandRequest_MatchesSchema()
    {
        var req = new UiCommandRequest("set_vad_threshold", 101, new { threshold_onset = 0.42, threshold_offset = 0.30 });
        string json = JsonSerializer.Serialize(req);

        Assert.Contains("\"command\":\"set_vad_threshold\"", json);
        Assert.Contains("\"request_id\":101", json);
        Assert.Contains("\"threshold_onset\":0.42", json);
    }

    [Fact]
    public void Deserialize_CommandResponse_SuccessAndErrorNack()
    {
        string successJson = """
        {
          "response_to": 101,
          "status": "success",
          "error_code": null,
          "message": "VAD thresholds updated to 0.42 / 0.30"
        }
        """;

        var successResp = JsonSerializer.Deserialize<CommandResponse>(successJson);
        Assert.NotNull(successResp);
        Assert.Equal("101", successResp.ResponseTo?.ToString());
        Assert.Equal("success", successResp.Status);
        Assert.Null(successResp.ErrorCode);
        Assert.Contains("0.42", successResp.Message);

        string errorJson = """
        {
          "response_to": 102,
          "status": "error",
          "error_code": 4001,
          "message": "Process PID 14280 has no active audio session (HRESULT 0x80070002)"
        }
        """;

        var errorResp = JsonSerializer.Deserialize<CommandResponse>(errorJson);
        Assert.NotNull(errorResp);
        Assert.Equal("102", errorResp.ResponseTo?.ToString());
        Assert.Equal("error", errorResp.Status);
        Assert.Equal(4001, errorResp.ErrorCode);
        Assert.Contains("0x80070002", errorResp.Message);
    }
}
