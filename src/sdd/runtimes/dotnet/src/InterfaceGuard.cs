// Interface guard: uses a command, a server, an event or a file the way its user does.
// sdd does the work, so that every language uses interfaces in the same way.

using System.Text.Json;
using System.Text.Json.Nodes;
using Sdd.Ir;

namespace Sdd;

/// <summary>
/// What the code of the feature takes in: the <paramref name="Payload"/> and
/// <paramref name="Headers"/> of a consumed event, or the <paramref name="Path"/> of a file it reads.
/// </summary>
public sealed record Delivery(string? Path, JsonNode? Payload, JsonObject? Headers);

/// <summary>What an interface answered. Check it with <see cref="Expect"/>.</summary>
public sealed class Answer
{
    private readonly Spec _spec;
    private readonly Talk _talk;

    internal Answer(string name, Spec spec, Talk talk, JsonObject told)
    {
        Name = name;
        _spec = spec;
        _talk = talk;
        Outcome = IrDocument.Str(told["outcome"]);
        Error = told["error"]?.GetValue<string>();
        Observation = told["observation"] as JsonObject ?? [];
    }

    internal string Name { get; }

    /// <summary>An exit code, an HTTP or gRPC status, "data", "accepted"...</summary>
    public string Outcome { get; }

    /// <summary>The catalog ID of the error, if any.</summary>
    public string? Error { get; }

    /// <summary>What came back: "stdout", "body", "response", "content"...</summary>
    public JsonObject Observation { get; }

    /// <summary>A text of the observation, such as "stdout" (empty if there is none).</summary>
    public string Text(string name) =>
        Observation[name] is JsonValue value && value.TryGetValue<string>(out var text) ? text : "";

    /// <summary>Require an outcome ("409", "NOT_FOUND") or an error of the catalog ("ERR-002").</summary>
    public Answer Expect(string wanted)
    {
        _talk.Checked(this);
        if (wanted != (_spec.Errors.ContainsKey(wanted) ? Error : Outcome))
        {
            var error = Error is null ? "" : $" ({Error})";
            throw new SddFailure(
                $"`{Name}`: expected {wanted}, got outcome {Outcome}{error}: {SddJson.Show(Observation)}");
        }
        return this;
    }

    /// <summary>Throw the error that the interface answered with, if any. End an authorization binding with it.</summary>
    public void ThrowIfError()
    {
        if (Error is not null)
        {
            throw new SpecError(_spec.Errors[Error].Code);
        }
    }
}

/// <summary>Uses an interface and enforces its contract. Get one with <c>ctx.Interface("name", ...)</c>.</summary>
public sealed class InterfaceGuard
{
    private readonly Spec _spec;
    private readonly string _name;
    private readonly Contract _contract;
    private readonly JsonObject _options;
    private readonly JsonSerializerOptions _json;
    private readonly Action<string?> _used;
    private readonly Talk _talk;
    private readonly Action<Delivery>? _receiver;

    internal InterfaceGuard(
        Spec spec, string name, JsonObject options, JsonSerializerOptions json, Action<string?> used, Talk talk,
        Action<Delivery>? receiver = null)
    {
        _spec = spec;
        _name = name;
        _contract = spec.Contracts[name];
        _options = options;
        _json = json;
        _used = used;
        _talk = talk;
        _receiver = receiver;
    }

    internal static JsonObject Options(
        string? baseUrl, string? directory, IReadOnlyDictionary<string, string?>? environment, TimeSpan? timeout)
    {
        var options = new JsonObject();
        if (baseUrl is not null)
        {
            options["base_url"] = baseUrl;
        }
        if (directory is not null)
        {
            options["directory"] = Path.GetFullPath(directory);
        }
        if (environment is not null)
        {
            options["environment"] = new JsonObject(
                environment.Select(v => KeyValuePair.Create(v.Key, (JsonNode?)v.Value)));
        }
        if (timeout is { } limit)
        {
            options["timeout"] = limit.TotalSeconds;
        }
        return options;
    }

    /// <summary>
    /// A guard with the code that takes in what the feature reads: a consumed event (its payload and
    /// headers) or a file (its path). An exception is the outcome "rejected".
    /// </summary>
    public InterfaceGuard Receive(Action<Delivery> f) => new(_spec, _name, _options, _json, _used, _talk, f);

    /// <summary>
    /// Use the interface once, then check the answer:
    /// <c>ctx.Interface("place_order").Use(new { body = order }).Expect("201")</c>. An outcome that the
    /// contract does not declare, or one that is not as declared, fails the test.
    /// </summary>
    /// <param name="input">A dictionary or an object, whose property names become snake_case.</param>
    public Answer Use(object? input = null)
    {
        var given = ContractGuard.ToJson(input, "input", _json)?.DeepClone() ?? new JsonObject();
        JsonObject told;
        if (_contract.Mode == "deliver")
        {
            told = Deliver(given);
        }
        else if (_receiver is not null)
        {
            throw new SddFailure($"`{_name}` is a {_contract.Kind} interface: sdd uses the real one, not a function");
        }
        else
        {
            told = Ask("exchange", new JsonObject { ["input"] = given });
        }
        var answer = _talk.Add(new Answer(_name, _spec, _talk, told));
        _used(answer.Outcome);
        return answer;
    }

    private JsonObject Deliver(JsonNode input)
    {
        if (_receiver is null)
        {
            throw new SddFailure($"`{_name}`: give the code that reads the {_contract.Kind} with Receive");
        }
        var prepared = Ask("prepare", new JsonObject { ["input"] = input });
        var given = prepared["given"]!;
        var delivery = new Delivery(
            given["path"]?.GetValue<string>(), given["payload"], given["headers"] as JsonObject);
        var judged = new JsonObject { ["refused"] = prepared["refused"]?.DeepClone() };
        try
        {
            _receiver(delivery);
        }
        catch (SddFailure)
        {
            Ask("end", new JsonObject { ["failed"] = true });
            throw;
        }
        catch (Exception error)
        {
            // Not null, which means that the input was accepted.
            judged["error"] = ErrorCodes.Of(error) ?? "";
            judged["message"] = ErrorCodes.Describe(error);
        }
        return Ask("judge", judged);
    }

    private JsonObject Ask(string step, JsonObject request)
    {
        request["contract"] = $"{_spec.Feature}:{_name}";
        request["options"] = _options.DeepClone();
        return _talk.Ask(step, request);
    }
}
