using System.Text.Json.Serialization;

namespace HonyakuKun.UI.Models;

public record UiCommandRequest(
    [property: JsonPropertyName("command")] string Command,
    [property: JsonPropertyName("request_id")] object RequestId,
    [property: JsonPropertyName("params")] object? Params = null
);

public record CommandResponse(
    [property: JsonPropertyName("response_to")] object? ResponseTo,
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("error_code")] int? ErrorCode,
    [property: JsonPropertyName("message")] string Message
);
