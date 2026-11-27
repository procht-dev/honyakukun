using System.Collections.Concurrent;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using HonyakuKun.UI.Models;

namespace HonyakuKun.UI.Services;

/// <summary>
/// Duplex RPC client over \\.\pipe\honyakukun_control.
/// Emits command requests and correlates responses via request_id with 2000ms timeout.
/// </summary>
public class NamedPipeRpcClient : IAsyncDisposable
{
    private readonly string _pipeName;
    private NamedPipeClientStream? _pipeClient;
    private readonly SemaphoreSlim _connectionLock = new(1, 1);
    private readonly ConcurrentDictionary<string, TaskCompletionSource<CommandResponse>> _pendingRequests = new();
    private CancellationTokenSource? _cts;
    private Task? _readLoopTask;
    private long _nextRequestId = 1;
    private bool _disposed;

    public bool IsConnected => _pipeClient?.IsConnected ?? false;

    public NamedPipeRpcClient(string pipeName = "honyakukun_control")
    {
        _pipeName = pipeName;
    }

    public async Task EnsureConnectedAsync(CancellationToken ct = default)
    {
        if (IsConnected) return;

        await _connectionLock.WaitAsync(ct);
        try
        {
            if (IsConnected) return;

            _cts?.Cancel();
            _cts?.Dispose();
            _cts = new CancellationTokenSource();

            _pipeClient?.Dispose();
            _pipeClient = new NamedPipeClientStream(".", _pipeName, PipeDirection.InOut, PipeOptions.Asynchronous);
            await _pipeClient.ConnectAsync(3000, ct);

            // In Windows, explicitly set transmission mode to Message if supported
            if (OperatingSystem.IsWindows() && _pipeClient.TransmissionMode == PipeTransmissionMode.Byte)
            {
                try
                {
                    _pipeClient.ReadMode = PipeTransmissionMode.Message;
                }
                catch
                {
                    // Fall back to byte mode if not permitted
                }
            }

            _readLoopTask = Task.Run(() => ReadLoopAsync(_pipeClient, _cts.Token));
        }
        finally
        {
            _connectionLock.Release();
        }
    }

    public async Task<CommandResponse> SendCommandAsync(
        string command,
        object? parameters = null,
        int timeoutMs = 2000,
        CancellationToken ct = default)
    {
        await EnsureConnectedAsync(ct);

        long reqId = Interlocked.Increment(ref _nextRequestId);
        string reqIdStr = reqId.ToString();

        var tcs = new TaskCompletionSource<CommandResponse>(TaskCreationOptions.RunContinuationsAsynchronously);
        _pendingRequests[reqIdStr] = tcs;

        try
        {
            var request = new UiCommandRequest(command, reqId, parameters ?? new { });
            var json = JsonSerializer.Serialize(request);
            var bytes = Encoding.UTF8.GetBytes(json);

            if (_pipeClient == null || !_pipeClient.IsConnected)
            {
                throw new InvalidOperationException("Control pipe is not connected.");
            }

            await _pipeClient.WriteAsync(bytes, ct);

            using var timeoutCts = new CancellationTokenSource(timeoutMs);
            using var linkedCts = CancellationTokenSource.CreateLinkedTokenSource(ct, timeoutCts.Token);

            using (linkedCts.Token.Register(() =>
            {
                if (timeoutCts.IsCancellationRequested)
                {
                    tcs.TrySetException(new TimeoutException($"Command '{command}' timed out after {timeoutMs}ms."));
                }
                else
                {
                    tcs.TrySetCanceled(ct);
                }
            }))
            {
                return await tcs.Task;
            }
        }
        finally
        {
            _pendingRequests.TryRemove(reqIdStr, out _);
        }
    }

    private async Task ReadLoopAsync(NamedPipeClientStream client, CancellationToken ct)
    {
        byte[] buffer = new byte[8192];
        var ms = new MemoryStream();

        try
        {
            while (!ct.IsCancellationRequested && client.IsConnected)
            {
                int bytesRead = await client.ReadAsync(buffer, 0, buffer.Length, ct);
                if (bytesRead == 0) break;

                ms.Write(buffer, 0, bytesRead);

                // If message mode is used, or full JSON is available
                if (client.ReadMode == PipeTransmissionMode.Message ? client.IsMessageComplete : true)
                {
                    byte[] payload = ms.ToArray();
                    ms.SetLength(0);

                    string rawJson = Encoding.UTF8.GetString(payload);
                    ProcessResponse(rawJson);
                }
            }
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { }
        catch (Exception) { }
        finally
        {
            // Cancel any remaining pending requests
            foreach (var kvp in _pendingRequests)
            {
                kvp.Value.TrySetException(new IOException("Named pipe connection terminated."));
            }
            _pendingRequests.Clear();
        }
    }

    public void ProcessResponse(string json)
    {
        try
        {
            var response = JsonSerializer.Deserialize<CommandResponse>(json);
            if (response != null && response.ResponseTo != null)
            {
                string respToStr = response.ResponseTo.ToString() ?? "";
                if (_pendingRequests.TryGetValue(respToStr, out var tcs))
                {
                    tcs.TrySetResult(response);
                }
            }
        }
        catch (JsonException) { }
    }

    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        _disposed = true;

        _cts?.Cancel();

        if (_pipeClient != null)
        {
            try
            {
                _pipeClient.Dispose();
            }
            catch { }
            _pipeClient = null;
        }

        if (_readLoopTask != null)
        {
            try
            {
                await _readLoopTask;
            }
            catch { }
            _readLoopTask = null;
        }

        _cts?.Dispose();
        _connectionLock.Dispose();
    }
}
