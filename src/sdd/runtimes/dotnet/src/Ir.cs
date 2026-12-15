// The spec document produced by `sdd export` (the "IR"). The Python core validates
// specs; this side only reads what it needs.

using System.Text.Json.Nodes;

namespace Sdd.Ir;

public static class IrDocument
{
    public const int Version = 2;

    /// <summary>Parse the output of `sdd export`.</summary>
    public static (int Version, List<SpecEntry> Specs) Parse(string json)
    {
        var root = JsonNode.Parse(json) as JsonObject
            ?? throw new FormatException("the document is not a JSON object");
        var version = root["sdd_ir"]?.GetValue<int>()
            ?? throw new FormatException("missing sdd_ir");
        var specs = new List<SpecEntry>();
        foreach (var entry in Array(root["specs"]))
        {
            var obj = (JsonObject)entry!;
            specs.Add(new SpecEntry(Str(obj["source"]), Spec.From((JsonObject)obj["spec"]!)));
        }
        return (version, specs);
    }

    internal static string Str(JsonNode? node) => node?.GetValue<string>() ?? "";

    internal static IEnumerable<JsonNode?> Array(JsonNode? node) =>
        node as JsonArray ?? [];

    internal static List<string> Strings(JsonNode? node) =>
        node switch
        {
            JsonArray array => array.Select(Str).ToList(),
            JsonValue value => [value.GetValue<string>()],
            _ => [],
        };

    internal static OrderedDictionary<string, T> Map<T>(JsonNode? node, Func<JsonNode?, T> f)
    {
        var map = new OrderedDictionary<string, T>();
        if (node is JsonObject obj)
        {
            foreach (var (key, value) in obj)
            {
                map[key] = f(value);
            }
        }
        return map;
    }
}

public sealed record SpecEntry(string Source, Spec Spec);

public sealed class Spec
{
    public string Feature { get; init; } = "";
    public string Title { get; init; } = "";
    public OrderedDictionary<string, Requirement> Requirements { get; init; } = new();
    public OrderedDictionary<string, Contract> Contracts { get; init; } = new();
    public OrderedDictionary<string, Rule> Rules { get; init; } = new();
    public OrderedDictionary<string, StateMachineSpec> States { get; init; } = new();
    public OrderedDictionary<string, ErrorDef> Errors { get; init; } = new();
    public Security Security { get; init; } = new();
    public OrderedDictionary<string, Budget> Performance { get; init; } = new();

    public static Spec From(JsonObject o) => new()
    {
        Feature = IrDocument.Str(o["feature"]),
        Title = IrDocument.Str(o["title"]),
        Requirements = IrDocument.Map(o["requirements"], n => Requirement.From((JsonObject)n!)),
        Contracts = IrDocument.Map(o["contracts"], n => Contract.From((JsonObject)n!)),
        Rules = IrDocument.Map(o["rules"], n => Rule.From((JsonObject)n!)),
        States = IrDocument.Map(o["states"], n => StateMachineSpec.From((JsonObject)n!)),
        Errors = IrDocument.Map(o["errors"], n => ErrorDef.From((JsonObject)n!)),
        Security = o["security"] is JsonObject s ? Security.From(s) : new Security(),
        Performance = IrDocument.Map(o["performance"], n => Budget.From((JsonObject)n!)),
    };

    /// <summary>The catalog ID for an error code ("CART_EMPTY") or an ID ("ERR-001").</summary>
    public string? ErrorIdFor(string code) =>
        Errors.FirstOrDefault(e => e.Value.Code == code || e.Key == code).Key;

    public bool ErrorMatches(string errorId, string code) =>
        Errors.TryGetValue(errorId, out var error) && (error.Code == code || errorId == code);
}

public sealed record Requirement(string Title, SideEffects? SideEffects)
{
    public static Requirement From(JsonObject o) => new(
        IrDocument.Str(o["title"]),
        o["side_effects"] is JsonObject s ? SideEffects.From(s) : null);
}

public sealed class SideEffects
{
    public OrderedDictionary<string, JsonNode?> Db { get; init; } = new();
    public List<EventEffect> Events { get; init; } = [];
    public List<ExternalCall> ExternalCalls { get; init; } = [];
    public List<string> CacheSet { get; init; } = [];
    public List<string> CacheInvalidated { get; init; } = [];

    public static SideEffects From(JsonObject o) => new()
    {
        Db = IrDocument.Map(o["db"], n => n?.DeepClone()),
        Events = IrDocument.Array(o["events"])
            .Select(e => new EventEffect(IrDocument.Str(e!["name"]), Count(e!["count"])))
            .ToList(),
        ExternalCalls = IrDocument.Array(o["external_calls"])
            .Select(c => new ExternalCall(
                IrDocument.Str(c!["service"]), IrDocument.Str(c!["operation"]), Count(c!["count"])))
            .ToList(),
        CacheSet = IrDocument.Strings(o["cache_set"]),
        CacheInvalidated = IrDocument.Strings(o["cache_invalidated"]),
    };

    /// <summary>A declared count: a positive integer, or null for "at least once" (`any`).</summary>
    private static long? Count(JsonNode? node) => node?.GetValue<long>();
}

/// <summary>An expected event; <paramref name="Count"/> null means at least once (`any`).</summary>
public sealed record EventEffect(string Name, long? Count = 1);

/// <summary>An expected external call; <paramref name="Count"/> null means at least once (`any`).</summary>
public sealed record ExternalCall(string Service, string Operation, long? Count = 1);

public sealed record Contract(JsonNode Input, JsonNode? Output, List<string> Raises)
{
    public static Contract From(JsonObject o) => new(
        o["input"]?.DeepClone() ?? new JsonObject(),
        o["output"]?.DeepClone(),
        IrDocument.Strings(o["raises"]));
}

public sealed record Rule(string Title, List<string> Inputs, List<string> Outputs, List<JsonObject> DecisionTable)
{
    public static Rule From(JsonObject o) => new(
        IrDocument.Str(o["title"]),
        IrDocument.Strings(o["inputs"]),
        IrDocument.Strings(o["outputs"]),
        IrDocument.Array(o["decision_table"]).Select(r => (JsonObject)r!.DeepClone()).ToList());
}

public sealed record StateMachineSpec(List<string> Initial, OrderedDictionary<string, List<string>> Transitions)
{
    public static StateMachineSpec From(JsonObject o) => new(
        IrDocument.Strings(o["initial"]),
        IrDocument.Map(o["transitions"], IrDocument.Strings));
}

public sealed record ErrorDef(string Title, string Code)
{
    public static ErrorDef From(JsonObject o) => new(IrDocument.Str(o["title"]), IrDocument.Str(o["code"]));
}

public sealed class Security
{
    public OrderedDictionary<string, List<string>> Authz { get; init; } = new();
    public string? DeniedError { get; init; }

    public static Security From(JsonObject o) => new()
    {
        Authz = IrDocument.Map(o["authz"], IrDocument.Strings),
        DeniedError = o["denied_error"]?.GetValue<string>(),
    };
}

public sealed record Budget(double? P50Ms, double? P95Ms, double? P99Ms, double? ThroughputRps)
{
    public static Budget From(JsonObject o) => new(
        o["p50_ms"]?.GetValue<double>(),
        o["p95_ms"]?.GetValue<double>(),
        o["p99_ms"]?.GetValue<double>(),
        o["throughput_rps"]?.GetValue<double>());
}
