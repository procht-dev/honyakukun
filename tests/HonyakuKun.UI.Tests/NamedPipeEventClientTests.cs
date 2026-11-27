using System.IO.Pipes;
using System.Text;
using HonyakuKun.UI.Models;
using HonyakuKun.UI.Services;

namespace HonyakuKun.UI.Tests;

public class NamedPipeEventClientTests
{
    [Fact]
    public void ProcessEventLine_InterimEvent_TriggersCallback()
    {
        var client = new NamedPipeEventClient("test_pipe");
        TranscriptionInterimEvent? received = null;
        client.TranscriptionInterimReceived += evt => received = evt;

        string json = """{"event":"transcription_interim","session_id":"s1","timestamp_ms":100,"duration_ms":200,"ja_text":"テスト","en_text":null,"is_final":false}""";
        client.ProcessEventLine(json);

        Assert.NotNull(received);
        Assert.Equal("テスト", received.JaText);
        Assert.Null(received.EnText);
        Assert.False(received.IsFinal);
    }

    [Fact]
    public void ProcessEventLine_FinalEvent_TriggersCallback()
    {
        var client = new NamedPipeEventClient("test_pipe");
        TranscriptionFinalEvent? received = null;
        client.TranscriptionFinalReceived += evt => received = evt;

        string json = """{"event":"transcription_final","session_id":"s1","timestamp_ms":100,"duration_ms":200,"display_duration_ms":1000,"ja_text":"完了","en_text":"Done","confidence":0.99,"is_final":true,"meta":null}""";
        client.ProcessEventLine(json);

        Assert.NotNull(received);
        Assert.Equal("完了", received.JaText);
        Assert.Equal("Done", received.EnText);
        Assert.True(received.IsFinal);
        Assert.Equal(0.99, received.Confidence);
    }

    [Fact]
    public void ProcessEventLine_VadStateEvent_TriggersCallback()
    {
        var client = new NamedPipeEventClient("test_pipe");
        VadStateEvent? received = null;
        client.VadStateReceived += evt => received = evt;

        string json = """{"event":"vad_state","is_speech":true,"probability":0.85,"audio_rms_db":-24.5}""";
        client.ProcessEventLine(json);

        Assert.NotNull(received);
        Assert.True(received.IsSpeech);
        Assert.Equal(0.85, received.Probability);
        Assert.Equal(-24.5, received.AudioRmsDb);
    }

    [Fact]
    public void ProcessEventLine_SystemStatusEvent_TriggersCallback()
    {
        var client = new NamedPipeEventClient("test_pipe");
        SystemStatusEvent? received = null;
        client.SystemStatusReceived += evt => received = evt;

        string json = """{"event":"system_status","core_status":"ok","gpu_vram_used_mb":2048,"inference_latency_ms":120.5,"gpu_utilization_pct":30.0,"audio_dropped_frames":0,"current_chunk_buffer_ms":250}""";
        client.ProcessEventLine(json);

        Assert.NotNull(received);
        Assert.Equal("ok", received.CoreStatus);
        Assert.Equal(2048, received.GpuVramUsedMb);
        Assert.Equal(120.5, received.InferenceLatencyMs);
    }

    [Fact]
    public void ProcessEventLine_CorruptedJson_DoesNotThrow()
    {
        var client = new NamedPipeEventClient("test_pipe");
        bool anyCallbackFired = false;
        client.TranscriptionInterimReceived += _ => anyCallbackFired = true;
        client.TranscriptionFinalReceived += _ => anyCallbackFired = true;
        client.VadStateReceived += _ => anyCallbackFired = true;
        client.SystemStatusReceived += _ => anyCallbackFired = true;

        // Malformed JSON strings
        client.ProcessEventLine("{malformed json");
        client.ProcessEventLine("");
        client.ProcessEventLine("   ");
        client.ProcessEventLine("{\"event\":\"unknown_type\"}");

        Assert.False(anyCallbackFired);
    }

    [Fact]
    public async Task NamedPipeEventClient_EndToEndStreaming_ReceivesEvents()
    {
        string pipeName = "test_e2e_events_" + Guid.NewGuid().ToString("N");
        using var server = new NamedPipeServerStream(pipeName, PipeDirection.Out, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous);

        var client = new NamedPipeEventClient(pipeName);
        var tcs = new TaskCompletionSource<TranscriptionFinalEvent>();
        client.TranscriptionFinalReceived += evt => tcs.TrySetResult(evt);

        client.Start();

        await server.WaitForConnectionAsync();

        string eventJson = """{"event":"transcription_final","session_id":"s99","timestamp_ms":500,"duration_ms":1200,"display_duration_ms":2000,"ja_text":"リアルタイム翻訳","en_text":"Real-time translation","confidence":0.97,"is_final":true,"meta":null}""" + "\n";
        byte[] bytes = Encoding.UTF8.GetBytes(eventJson);
        await server.WriteAsync(bytes, 0, bytes.Length);
        await server.FlushAsync();

        var completedTask = await Task.WhenAny(tcs.Task, Task.Delay(3000));
        Assert.Equal(tcs.Task, completedTask);

        var result = await tcs.Task;
        Assert.Equal("リアルタイム翻訳", result.JaText);
        Assert.Equal("Real-time translation", result.EnText);

        await client.DisposeAsync();
    }
}
