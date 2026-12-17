using System.Globalization;
using System.Reflection;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Sdd;

/// <summary>A spec violation found by a guard, a generated test or `sdd test`.</summary>
public class SddFailure(string message) : Exception(message);

/// <summary>The runner's configuration does not match the specs (unknown IDs, bad bindings, unreadable specs).</summary>
public class SddConfigurationException(string message) : Exception(message);

/// <summary>
/// An error from the spec's error catalog, by code ("CART_EMPTY") or ID ("ERR-001").
/// Your own exceptions work too: any exception with a public <c>Code</c> (or
/// <c>ErrorCode</c>) property is matched to the catalog by that code.
/// </summary>
public class SpecError(string code, string? message = null, Exception? inner = null) : Exception(message ?? code, inner)
{
    public string Code { get; } = code;
}

/// <summary>How exceptions map to the spec's error catalog.</summary>
public static class ErrorCodes
{
    /// <summary>The spec error code carried by <paramref name="error"/>, or null if it carries none.</summary>
    public static string? Of(Exception error)
    {
        if (error is SpecError spec)
        {
            return spec.Code;
        }
        foreach (var name in new[] { "Code", "ErrorCode" })
        {
            var property = error.GetType().GetProperty(name, BindingFlags.Public | BindingFlags.Instance);
            if (property is null || property.GetIndexParameters().Length > 0)
            {
                continue;
            }
            var value = property.GetValue(error);
            if (value is string or Enum)
            {
                return Convert.ToString(value, CultureInfo.InvariantCulture);
            }
        }
        return null;
    }

    internal static string Describe(Exception error) => $"{error.GetType().Name}: {error.Message}";
}

/// <summary>
/// Binds a spec state machine to your code. Every (from, to) pair is tried: allowed
/// transitions must succeed, all others must fail (throw) without changing the state.
/// </summary>
public interface IStateMachine<TEntity>
{
    /// <summary>An entity in <paramref name="state"/>.</summary>
    TEntity Start(string state);

    /// <summary>Attempt the transition; throw if it is refused.</summary>
    void Apply(TEntity entity, string target);

    /// <summary>The entity's current state.</summary>
    string StateOf(TEntity entity);
}

/// <summary>JSON helpers shared by the runtime.</summary>
public static class SddJson
{
    /// <summary>
    /// Default serializer options: property names in snake_case (as specs name fields),
    /// so <c>record GreetRequest(string Name)</c> is <c>{"name": ...}</c>.
    /// </summary>
    public static JsonSerializerOptions DefaultOptions() => new(JsonSerializerDefaults.General)
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true,
    };

    private static readonly JsonSerializerOptions Display = new()
    {
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    /// <summary>Compact JSON text of a value (null shows as <c>null</c>).</summary>
    public static string Show(JsonNode? node) => node is null ? "null" : node.ToJsonString(Display);

    /// <summary>JSON equality; numbers compare by value (1 == 1.0), object keys in any order.</summary>
    public static bool Equal(JsonNode? a, JsonNode? b)
    {
        var x = JsonSerializer.SerializeToElement(a);
        var y = JsonSerializer.SerializeToElement(b);
        return Equal(x, y);
    }

    private static bool Equal(JsonElement a, JsonElement b)
    {
        if (a.ValueKind != b.ValueKind)
        {
            return false;
        }
        switch (a.ValueKind)
        {
            case JsonValueKind.Number:
                if (a.TryGetDecimal(out var da) && b.TryGetDecimal(out var db))
                {
                    return da == db;
                }
                return a.GetDouble().Equals(b.GetDouble());
            case JsonValueKind.String:
                return a.GetString() == b.GetString();
            case JsonValueKind.Array:
                var left = a.EnumerateArray().ToList();
                var right = b.EnumerateArray().ToList();
                return left.Count == right.Count && left.Zip(right).All(p => Equal(p.First, p.Second));
            case JsonValueKind.Object:
                var props = a.EnumerateObject().ToList();
                if (props.Count != b.EnumerateObject().Count())
                {
                    return false;
                }
                return props.All(p => b.TryGetProperty(p.Name, out var other) && Equal(p.Value, other));
            default:
                return true;
        }
    }
}
