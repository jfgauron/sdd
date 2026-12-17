// Contract guard: validates inputs, outputs and errors against a spec contract.

using System.Runtime.ExceptionServices;
using System.Text.Json;
using System.Text.Json.Nodes;
using Json.Schema;
using Sdd.Ir;

namespace Sdd;

/// <summary>Calls an implementation and enforces its contract. Get one with <c>ctx.Contract("name")</c>.</summary>
public sealed class ContractGuard
{
    private readonly string _name;
    private readonly Contract _contract;
    private readonly Spec _spec;
    private readonly JsonSerializerOptions _json;
    private readonly Action<string?> _used;
    private readonly Talk _talk;
    private readonly string? _directory;

    internal ContractGuard(
        Spec spec, string name, string? directory, JsonSerializerOptions json, Action<string?> used, Talk talk)
    {
        if (!spec.Contracts.TryGetValue(name, out var contract))
        {
            throw new SddFailure($"unknown contract `{name}` in {spec.Feature}");
        }
        if (contract.Mode != "call")
        {
            throw new SddFailure(
                $"contract `{name}` is a {contract.Kind} interface, not a function: use Interface(\"{name}\")");
        }
        _name = name;
        _contract = contract;
        _spec = spec;
        _json = json;
        _used = used;
        _talk = talk;
        _directory = directory is null ? null : Path.GetFullPath(directory);
    }

    /// <summary>
    /// Validate <paramref name="input"/>, call <paramref name="f"/>, validate its output.
    /// An error fails the test (use <see cref="ExpectError{TIn}"/> when one is expected).
    /// </summary>
    public TOut Call<TIn, TOut>(TIn input, Func<TIn, TOut> f)
    {
        TOut value;
        try
        {
            value = Run(input, f);
        }
        catch (Exception error) when (error is not SddFailure)
        {
            var (id, code) = Declared(error);
            // Still an error of the catalog: an authorization binding can let it through.
            throw new SpecError(code, $"`{_name}` failed with {id} ({code}): {ErrorCodes.Describe(error)}", error);
        }
        if (_contract.Output is { } schema)
        {
            Schemas.Validate(schema, ToJson(value, "output", _json), $"{_name} output");
        }
        return value;
    }

    /// <summary>Like <see cref="Call{TIn,TOut}"/> for code that returns nothing.</summary>
    public void Call<TIn>(TIn input, Action<TIn> f) => Call(input, Returning(f));

    /// <summary>Validate <paramref name="input"/>, call <paramref name="f"/>, and require it to fail with <paramref name="errorId"/>.</summary>
    public void ExpectError<TIn>(string errorId, TIn input, Action<TIn> f)
    {
        if (!_spec.Errors.TryGetValue(errorId, out var expected))
        {
            throw new SddFailure($"unknown error {errorId}");
        }
        try
        {
            Run(input, Returning(f));
        }
        catch (Exception error) when (error is not SddFailure)
        {
            var (id, code) = Declared(error);
            if (id != errorId)
            {
                throw new SddFailure(
                    $"expected {errorId} ({expected.Code}), got {id} ({code}): {ErrorCodes.Describe(error)}");
            }
            return;
        }
        throw new SddFailure($"expected {errorId} ({expected.Code}), but `{_name}` succeeded");
    }

    private static Func<TIn, object?> Returning<TIn>(Action<TIn> f) => input =>
    {
        f(input);
        return null;
    };

    /// <summary>Call <paramref name="f"/> while sdd looks at what leaves the process.</summary>
    private TOut Run<TIn, TOut>(TIn input, Func<TIn, TOut> f)
    {
        Schemas.Validate(_contract.Input, ToJson(input, "input", _json), $"{_name} input");
        _used(null);
        _talk.Ask("begin", Request());
        var failed = true;
        try
        {
            var value = f(input);
            failed = false;
            return value;
        }
        finally
        {
            var end = Request();
            end["failed"] = failed;
            _talk.Ask("end", end);
        }
    }

    private JsonObject Request()
    {
        var options = new JsonObject();
        if (_directory is not null)
        {
            options["directory"] = _directory;
        }
        return new JsonObject { ["contract"] = $"{_spec.Feature}:{_name}", ["options"] = options };
    }

    internal static JsonNode? ToJson<T>(T value, string what, JsonSerializerOptions json)
    {
        try
        {
            return value is JsonNode node ? node : JsonSerializer.SerializeToNode(value, json);
        }
        catch (Exception e)
        {
            throw new SddFailure($"cannot serialize {what}: {e.Message}");
        }
    }

    /// <summary>The catalog ID of an error, which must be declared in the contract's raises.</summary>
    private (string Id, string Code) Declared(Exception error)
    {
        var code = ErrorCodes.Of(error);
        if (code is null)
        {
            // Not a spec error (a bug, or a failed assertion): let it fail the test as is.
            ExceptionDispatchInfo.Capture(error).Throw();
        }
        var id = _spec.ErrorIdFor(code!) ?? throw new SddFailure(
            $"`{_name}` returned error code \"{code}\" ({ErrorCodes.Describe(error)}), which is not in the spec's error catalog");
        if (!_contract.Raises.Contains(id))
        {
            throw new SddFailure(
                $"`{_name}` returned {id} ({code}), which the contract does not declare in raises");
        }
        return (id, code!);
    }
}

/// <summary>JSON Schema validation (draft 2020-12, formats included).</summary>
public static class Schemas
{
    private static readonly EvaluationOptions Options = new()
    {
        OutputFormat = OutputFormat.List,
        RequireFormatValidation = true,
    };

    /// <summary>Validate <paramref name="instance"/> against <paramref name="schema"/>; throws <see cref="SddFailure"/>.</summary>
    public static void Validate(JsonNode schema, JsonNode? instance, string what)
    {
        JsonSchema built;
        try
        {
            var options = new BuildOptions { SchemaRegistry = new SchemaRegistry() };
            built = JsonSchema.FromText(schema.ToJsonString(), options);
        }
        catch (Exception e)
        {
            throw new SddFailure($"{what}: invalid schema: {e.Message}");
        }
        var element = JsonSerializer.SerializeToElement(instance);
        var results = built.Evaluate(element, Options);
        if (results.IsValid)
        {
            return;
        }
        var problems = new List<string>();
        foreach (var detail in results.Details ?? [])
        {
            Collect(detail, problems);
        }
        if (results.Errors is { } rootErrors)
        {
            Add(results, rootErrors, problems);
        }
        if (problems.Count == 0)
        {
            problems.Add("<root>: invalid");
        }
        problems = problems.Distinct().Order(StringComparer.Ordinal).ToList();
        throw new SddFailure($"{what} violates its schema:\n  - {string.Join("\n  - ", problems)}");
    }

    private static void Collect(EvaluationResults results, List<string> problems)
    {
        if (results.Errors is { } errors)
        {
            Add(results, errors, problems);
        }
        foreach (var detail in results.Details ?? [])
        {
            Collect(detail, problems);
        }
    }

    private static void Add(EvaluationResults results, IReadOnlyDictionary<string, string> errors, List<string> problems)
    {
        var path = results.InstanceLocation.ToString().TrimStart('/');
        foreach (var message in errors.Values)
        {
            problems.Add($"{(path.Length == 0 ? "<root>" : path)}: {message}");
        }
    }
}
