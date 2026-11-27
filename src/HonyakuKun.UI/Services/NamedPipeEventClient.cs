using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using HonyakuKun.UI.Models;

namespace HonyakuKun.UI.Services;

/// <summary>
/// Simplex NDJSON client consuming \\.\pipe\honyakukun_events.
/// Reads line-by-line events asynchronously with exponential backoff auto-reconnect.
/// </summary>
public class NamedPipeEventClient : IAsyncDisposable
{
    private readonly string _pipeName;
    private CancellationTokenSource? _cts;
    private Task? _readLoopTask;
    private bool _disposed;

    public event Action<TranscriptionInterimEvent>? TranscriptionInterimReceived;
    public event Action<TranscriptionFinalEvent>? TranscriptionFinalReceived;
    public event Action<VadStateEvent>? VadStateReceived;
    public event Action<SystemStatusEvent>? SystemStatusReceived;
    public event Action<bool>? ConnectionStateChanged;

    public bool IsConnected { get; private set; }

    public NamedPipeEventClient(string pipeName = "honyakukun_events")
    {
        _pipeName = pipeName;
    }

    public void Start()
    {
        if (_readLoopTask != null) return;
        _cts = new CancellationTokenSource();
        _readLoopTask = Task.Run(() => ReadLoopAsync(_cts.Token));
    }

    public async Task StopAsync()
    {
        if (_cts != null)
        {
            _cts.Cancel();
            if (_readLoopTask != null)
            {
                try
                {
                    await _readLoopTask;
                }
                catch (OperationCanceledException) { }
            }
            _cts.Dispose();
            _cts = null;
            _readLoopTask = null;
        }
    }

    private async Task ReadLoopAsync(CancellationToken ct)
    {
        int backoffMs = 500;
        const int maxBackoffMs = 5000;

        while (!ct.IsCancellationRequested)
        {
            NamedPipeClientStream? pipeClient = null;
            try
            {
                pipeClient = new NamedPipeClientStream(".", _pipeName, PipeDirection.In, PipeOptions.Asynchronous);
                await pipeClient.ConnectAsync(ct);

                IsConnected = true;
                ConnectionStateChanged?.Invoke(true);
                backoffMs = 500; // Reset backoff upon successful connection

                using var reader = new StreamReader(pipeClient, Encoding.UTF8, detectEncodingFromByteOrderMarks: false, bufferSize: 4096, leaveOpen: false);

                while (!ct.IsCancellationRequested && pipeClient.IsConnected)
                {
                    string? line = await reader.ReadLineAsync(ct);
                    if (line == null)
                    {
                        // End of stream / pipe disconnected
                        break;
                    }

                    if (string.IsNullOrWhiteSpace(line)) continue;

                    ProcessEventLine(line);
                }
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                break;
            }
            catch (Exception)
            {
                // Connection or I/O error; enter backoff retry loop
            }
            finally
            {
                if (IsConnected)
                {
                    IsConnected = false;
                    ConnectionStateChanged?.Invoke(false);
                }

                if (pipeClient != null)
                {
                    await pipeClient.DisposeAsync();
                }
            }

            if (!ct.IsCancellationRequested)
            {
                try
                {
                    await Task.Delay(backoffMs, ct);
                    backoffMs = Math.Min(backoffMs * 2, maxBackoffMs);
                }
                catch (OperationCanceledException)
                {
                    break;
                }
            }
        }
    }

    public void ProcessEventLine(string jsonLine)
    {
        try
        {
            using var doc = JsonDocument.Parse(jsonLine);
            var root = doc.RootElement;
            if (!root.TryGetProperty("event", out var eventProp)) return;

            string? eventType = eventProp.GetString();
            switch (eventType)
            {
                case "transcription_interim":
                    var interim = JsonSerializer.Deserialize<TranscriptionInterimEvent>(jsonLine);
                    if (interim != null) TranscriptionInterimReceived?.Invoke(interim);
                    break;

                case "transcription_final":
                    var final = JsonSerializer.Deserialize<TranscriptionFinalEvent>(jsonLine);
                    if (final != null) TranscriptionFinalReceived?.Invoke(final);
                    break;

                case "vad_state":
                    var vad = JsonSerializer.Deserialize<VadStateEvent>(jsonLine);
                    if (vad != null) VadStateReceived?.Invoke(vad);
                    break;

                case "system_status":
                    var status = JsonSerializer.Deserialize<SystemStatusEvent>(jsonLine);
                    if (status != null) SystemStatusReceived?.Invoke(status);
                    break;
            }
        }
        catch (JsonException)
        {
            // Skip corrupted JSON line without breaking pipe
        }
    }

    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        _disposed = true;
        await StopAsync();
    }
}
