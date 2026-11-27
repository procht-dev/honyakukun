using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using HonyakuKun.UI.Models;
using HonyakuKun.UI.Services;

namespace HonyakuKun.UI.Tests;

public class NamedPipeRpcClientTests
{
    [Fact]
    public async Task SendCommandAsync_TimesOut_WhenNoResponse()
    {
        string pipeName = "test_rpc_timeout_" + Guid.NewGuid().ToString("N");
        using var server = new NamedPipeServerStream(pipeName, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous);

        var client = new NamedPipeRpcClient(pipeName);

        var serverTask = Task.Run(async () =>
        {
            await server.WaitForConnectionAsync();
            byte[] buf = new byte[4096];
            int _ = await server.ReadAsync(buf, 0, buf.Length);
            // Deliberately delay to trigger client timeout, then disconnect
            await Task.Delay(1000);
            try
            {
                server.Disconnect();
            }
            catch { }
        });

        // Server does NOT respond within 300ms -> client should throw TimeoutException
        await Assert.ThrowsAsync<TimeoutException>(async () =>
            await client.SendCommandAsync("test_cmd", timeoutMs: 300));

        await serverTask;
        await client.DisposeAsync();
    }

    [Fact]
    public async Task SendCommandAsync_EndToEnd_CorrelatesResponse()
    {
        string pipeName = "test_rpc_e2e_" + Guid.NewGuid().ToString("N");
        using var server = new NamedPipeServerStream(pipeName, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous);

        var client = new NamedPipeRpcClient(pipeName);

        var serverTask = Task.Run(async () =>
        {
            await server.WaitForConnectionAsync();
            byte[] buf = new byte[4096];
            int read = await server.ReadAsync(buf, 0, buf.Length);
            string raw = Encoding.UTF8.GetString(buf, 0, read);
            var req = JsonSerializer.Deserialize<UiCommandRequest>(raw);

            var resp = new CommandResponse(req!.RequestId, "success", null, "Command executed successfully");
            string respJson = JsonSerializer.Serialize(resp);
            byte[] respBytes = Encoding.UTF8.GetBytes(respJson);
            await server.WriteAsync(respBytes, 0, respBytes.Length);
            await server.FlushAsync();
        });

        var response = await client.SendCommandAsync("set_vad_threshold", new { onset = 0.42 }, timeoutMs: 3000);

        Assert.NotNull(response);
        Assert.Equal("success", response.Status);
        Assert.Null(response.ErrorCode);
        Assert.Equal("Command executed successfully", response.Message);

        await serverTask;
        await client.DisposeAsync();
    }
}
