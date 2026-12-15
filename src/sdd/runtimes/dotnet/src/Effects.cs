// Side-effect recorder, checked against a requirement's `side_effects`.

using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using Sdd.Ir;

namespace Sdd;

/// <summary>A change to a table/collection: a row delta (+1) or a word ("updated").</summary>
public sealed record DbChange(long? Rows, string? Word)
{
    public override string ToString() =>
        Rows is { } n ? n.ToString(CultureInfo.InvariantCulture) : Word ?? "";
}

/// <summary>Everything recorded so far.</summary>
public sealed class Recorded
{
    public List<(string Table, DbChange Change)> Db { get; } = [];
    public List<string> Events { get; } = [];
    public List<(string Service, string Operation)> Calls { get; } = [];
    public List<string> CacheWrites { get; } = [];
    public List<string> CacheInvalidations { get; } = [];

    internal Recorded Copy()
    {
        var copy = new Recorded();
        copy.Db.AddRange(Db);
        copy.Events.AddRange(Events);
        copy.Calls.AddRange(Calls);
        copy.CacheWrites.AddRange(CacheWrites);
        copy.CacheInvalidations.AddRange(CacheInvalidations);
        return copy;
    }
}

/// <summary>
/// Records a test's side effects. Hand it to your test doubles:
/// <c>effects.Db("orders", 1)</c>, <c>effects.Event("OrderPlaced")</c>, ...
/// </summary>
public sealed class Effects
{
    private readonly object _lock = new();
    private Recorded _recorded = new();
    private readonly Func<string, (string Id, SideEffects? Expected)>? _resolver;
    private readonly string? _default;

    public Effects()
    {
    }

    internal Effects(Func<string, (string Id, SideEffects? Expected)> resolver, string? defaultRequirement)
    {
        _resolver = resolver;
        _default = defaultRequirement;
    }

    private void With(Action<Recorded> f)
    {
        lock (_lock)
        {
            f(_recorded);
        }
    }

    public void Db(string table, long rows) => With(r => r.Db.Add((table, new DbChange(rows, null))));

    public void Db(string table, string word) => With(r => r.Db.Add((table, new DbChange(null, word))));

    public void Event(string name) => With(r => r.Events.Add(name));

    public void Call(string service, string operation) => With(r => r.Calls.Add((service, operation)));

    public void CacheSet(string key) => With(r => r.CacheWrites.Add(key));

    public void CacheInvalidated(string key) => With(r => r.CacheInvalidations.Add(key));

    /// <summary>Forget everything recorded so far (call it after a test's setup).</summary>
    public void Clear()
    {
        lock (_lock)
        {
            _recorded = new Recorded();
        }
    }

    /// <summary>A copy of everything recorded so far.</summary>
    public Recorded Recorded
    {
        get
        {
            lock (_lock)
            {
                return _recorded.Copy();
            }
        }
    }

    public bool IsEmpty => Compare(new SideEffects(), Recorded).Count == 0;

    /// <summary>
    /// Whether the test checked the recording itself (<see cref="Verify"/>, <see cref="VerifyFor"/>
    /// or <see cref="AssertNone"/>, passing or not). <see cref="Clear"/> keeps it. A requirement
    /// test that did neither is checked automatically when it passes.
    /// </summary>
    public bool Verified { get; private set; }

    /// <summary>Fail if anything at all was recorded (e.g. at the end of a failure path).</summary>
    public void AssertNone()
    {
        Verified = true;
        var problems = Compare(new SideEffects(), Recorded);
        if (problems.Count > 0)
        {
            throw new SddFailure($"expected no side effects:\n  - {string.Join("\n  - ", problems)}");
        }
    }

    /// <summary>
    /// Check the recording against the side effects of the requirement the test is
    /// registered for: everything declared happened, nothing undeclared happened.
    /// </summary>
    public void Verify()
    {
        Verified = true;
        if (_default is null)
        {
            throw new SddFailure(
                "Verify() needs a requirement: register the test for exactly one requirement, "
                + "or call VerifyFor(\"FR-001\")");
        }
        VerifyFor(_default);
    }

    public void VerifyFor(string requirement)
    {
        Verified = true;
        if (_resolver is null)
        {
            throw new SddFailure("this Effects is not attached to a spec; use ctx.Effects in spec tests");
        }
        var (id, expected) = _resolver(requirement);
        if (expected is null)
        {
            throw new SddFailure(
                $"{id} does not specify side effects. Add side_effects to the spec (use {{}} if there must be none).");
        }
        Check(id, expected, "");
    }

    internal const string AutoVerified = "checked after the test, which did not call Verify() or AssertNone()";

    /// <summary>
    /// After a passing requirement test that called neither <see cref="Verify"/> nor
    /// <see cref="AssertNone"/>: check the recording against each of the test's requirements
    /// that declares side effects, in order.
    /// </summary>
    internal void AutoVerify(IEnumerable<(string Id, SideEffects? Expected)> requirements)
    {
        if (Verified)
        {
            return;
        }
        foreach (var (id, expected) in requirements)
        {
            if (expected is not null)
            {
                Check(id, expected, $" ({AutoVerified})");
            }
        }
    }

    private void Check(string id, SideEffects expected, string note)
    {
        var problems = Compare(expected, Recorded);
        if (problems.Count > 0)
        {
            throw new SddFailure($"side effects do not match {id}{note}:\n  - {string.Join("\n  - ", problems)}");
        }
    }

    private static readonly Regex Placeholder = new(@"\{[^{}]+\}");

    /// <summary>"cart:{customer_id}" matches "cart:42".</summary>
    private static Regex KeyPattern(string key)
    {
        var parts = Placeholder.Split(key).Select(Regex.Escape);
        return new Regex($"^{string.Join(".+?", parts)}$");
    }

    private static string Signed(long n) => n.ToString("+0;-0;+0", CultureInfo.InvariantCulture);

    /// <summary>Problems found comparing a recording with declared side effects (empty if they match).</summary>
    public static List<string> Compare(SideEffects expected, Recorded recorded)
    {
        var problems = new List<string>();

        var byTable = new List<(string Table, List<DbChange> Changes)>();
        foreach (var (table, change) in recorded.Db)
        {
            var found = byTable.FindIndex(t => t.Table == table);
            if (found >= 0)
            {
                byTable[found].Changes.Add(change);
            }
            else
            {
                byTable.Add((table, [change]));
            }
        }
        foreach (var (table, want) in expected.Db)
        {
            var position = byTable.FindIndex(t => t.Table == table);
            if (position < 0)
            {
                var shown = want is JsonValue v && v.GetValueKind() == JsonValueKind.String
                    ? v.GetValue<string>()
                    : SddJson.Show(want);
                problems.Add($"expected a change to `{table}` ({shown}), none recorded");
                continue;
            }
            var got = byTable[position].Changes;
            byTable.RemoveAt(position);
            if (want is JsonValue value && value.GetValueKind() == JsonValueKind.Number
                && JsonSerializer.SerializeToElement(value).TryGetInt64(out var wantRows))
            {
                var delta = got.Sum(c => c.Rows ?? 0);
                if (delta != wantRows)
                {
                    problems.Add($"`{table}`: expected {Signed(wantRows)} rows, recorded {Signed(delta)}");
                }
            }
        }
        foreach (var (table, got) in byTable)
        {
            problems.Add($"undeclared change to `{table}`: {string.Join(", ", got)}");
        }

        foreach (var (name, count) in expected.Events)
        {
            var got = recorded.Events.Count(e => e == name);
            if (got == 0)
            {
                problems.Add($"expected event `{name}`, not emitted");
            }
            else if (count is { } want && got != want)
            {
                problems.Add($"event `{name}`: expected {want}, emitted {got}");
            }
        }
        var declaredEvents = expected.Events.Select(e => e.Name).ToHashSet();
        foreach (var name in recorded.Events.Where(e => !declaredEvents.Contains(e))
                     .Distinct().Order(StringComparer.Ordinal))
        {
            problems.Add($"undeclared event `{name}`");
        }

        var declared = expected.ExternalCalls.Select(c => (c.Service, c.Operation)).ToList();
        foreach (var call in expected.ExternalCalls
                     .OrderBy(c => c.Service, StringComparer.Ordinal)
                     .ThenBy(c => c.Operation, StringComparer.Ordinal))
        {
            var (service, operation) = (call.Service, call.Operation);
            var got = recorded.Calls.Count(c => c == (service, operation));
            if (got == 0)
            {
                problems.Add($"expected external call `{service}.{operation}`, not made");
            }
            else if (call.Count is { } want && got != want)
            {
                problems.Add($"external call `{service}.{operation}`: expected {want}, made {got}");
            }
        }
        foreach (var (service, operation) in recorded.Calls.Where(c => !declared.Contains(c)).Distinct()
                     .OrderBy(c => c.Service, StringComparer.Ordinal)
                     .ThenBy(c => c.Operation, StringComparer.Ordinal))
        {
            problems.Add($"undeclared external call `{service}.{operation}`");
        }

        var caches = new[]
        {
            ("cache write", expected.CacheSet, recorded.CacheWrites),
            ("cache invalidation", expected.CacheInvalidated, recorded.CacheInvalidations),
        };
        foreach (var (label, keys, got) in caches)
        {
            var patterns = keys.Select(k => (Pattern: KeyPattern(k), Key: k)).ToList();
            foreach (var (pattern, key) in patterns)
            {
                if (!got.Any(pattern.IsMatch))
                {
                    problems.Add($"expected {label} `{key}`, none recorded");
                }
            }
            foreach (var key in got)
            {
                if (!patterns.Any(p => p.Pattern.IsMatch(key)))
                {
                    problems.Add($"undeclared {label} `{key}`");
                }
            }
        }

        return problems;
    }
}
