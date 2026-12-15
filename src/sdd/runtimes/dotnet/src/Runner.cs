// The test runner: generated tests, registered tests, coverage and strict mode.

using System.Diagnostics;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sdd.Ir;

namespace Sdd;

/// <summary>One decision-table row's inputs.</summary>
public sealed class Row
{
    private readonly JsonObject _values;
    private readonly JsonSerializerOptions _json;

    internal Row(string @case, JsonObject values, JsonSerializerOptions json)
    {
        Case = @case;
        _values = values;
        _json = json;
    }

    /// <summary>"BR-001 row 2 (n=0)".</summary>
    public string Case { get; }

    /// <summary>The input <paramref name="name"/>, converted to <typeparamref name="T"/>. Fails the test if it does not fit.</summary>
    public T Get<T>(string name)
    {
        if (!_values.TryGetPropertyValue(name, out var value))
        {
            throw new SddFailure($"{Case}: no input named `{name}`");
        }
        try
        {
            return value is null ? default! : value.Deserialize<T>(_json)!;
        }
        catch (Exception e) when (e is JsonException or InvalidOperationException or NotSupportedException)
        {
            throw new SddFailure($"{Case}: input `{name}` = {SddJson.Show(value)} has the wrong type: {e.Message}");
        }
    }

    /// <summary>The raw JSON value of input <paramref name="name"/> (null if absent).</summary>
    public JsonNode? Value(string name) => _values[name];
}

/// <summary>What a registered test gets: the effects recorder and contract guards.</summary>
public sealed class SpecContext
{
    private readonly Index _index;
    private readonly int? _feature;
    private readonly JsonSerializerOptions _json;

    internal SpecContext(Index index, Effects effects, int? feature, JsonSerializerOptions json)
    {
        _index = index;
        Effects = effects;
        _feature = feature;
        _json = json;
    }

    /// <summary>The test's side-effect recorder: hand it to your test doubles.</summary>
    public Effects Effects { get; }

    /// <summary>A guard enforcing contract <paramref name="name"/> ("place_order" or "feature:place_order").</summary>
    public ContractGuard Contract(string name)
    {
        var (spec, id) = _index.ResolveIn(name, "contracts", _feature);
        return new ContractGuard(_index.Specs[spec].Spec, id, _json);
    }
}

public enum OutcomeKind
{
    Passed,
    Failed,
    Skipped,
}

/// <summary>Outcome of one test.</summary>
public sealed record Outcome(OutcomeKind Kind, string Message = "")
{
    public static readonly Outcome Passed = new(OutcomeKind.Passed);
}

/// <summary>Coverage status of one spec item (status: passed | failed | skipped | missing).</summary>
public sealed record CoverageLine(string Feature, string Item, string Status, string Detail);

/// <summary>The result of a run.</summary>
public sealed class Report
{
    public SortedDictionary<string, Outcome> Outcomes { get; init; } = new(StringComparer.Ordinal);
    public List<CoverageLine> Coverage { get; init; } = [];
    public bool TestsFailed { get; init; }
    public bool StrictFailed { get; init; }

    public bool Success => !TestsFailed && !StrictFailed;

    public Outcome? Outcome(string test) => Outcomes.GetValueOrDefault(test);
}

/// <summary>
/// Builds the spec tests. Configure it in <see cref="SpecFixture{TSelf}.Configure"/>
/// (or call <see cref="Execute"/> to run everything in-process).
/// </summary>
public sealed class Runner
{
    private string[] _specPaths = ["spec"];
    private bool _strict;
    private int _perfRuns = 30;
    private string? _root;
    private string? _irJson;
    private JsonSerializerOptions _json = SddJson.DefaultOptions();
    private readonly List<(string Id, Func<Row, object?> F)> _rules = [];
    private readonly List<(string Name, StateFn F)> _states = [];
    private readonly List<(string Name, Func<Action> F)> _performance = [];
    private readonly List<(string Name, Action<string, Effects> F)> _authorization = [];
    private readonly List<(string[] Ids, string Name, Action<SpecContext> F)> _tests = [];

    internal delegate string? StateFn(string machine, StateMachineSpec spec, string source);

    /// <summary>Spec files or directories, relative to the project root (default: "spec").</summary>
    public Runner Specs(params string[] paths)
    {
        _specPaths = paths;
        return this;
    }

    /// <summary>
    /// The project root, where `sdd export` runs. Default: the nearest directory above
    /// the test assembly that contains the first spec path, else the current directory.
    /// </summary>
    public Runner Root(string directory)
    {
        _root = directory;
        return this;
    }

    /// <summary>Use an already exported spec document instead of running `sdd export`.</summary>
    public Runner WithIrJson(string json)
    {
        _irJson = json;
        return this;
    }

    /// <summary>Fail the run when a spec item has no passing test (not enforced on filtered runs).</summary>
    public Runner Strict(bool strict = true)
    {
        _strict = strict;
        return this;
    }

    /// <summary>Timed runs per performance budget (default 30).</summary>
    public Runner PerfRuns(int runs)
    {
        _perfRuns = Math.Max(1, runs);
        return this;
    }

    /// <summary>How inputs, outputs and rule rows are converted to JSON (default: snake_case names).</summary>
    public Runner Json(JsonSerializerOptions options)
    {
        _json = options;
        return this;
    }

    /// <summary>
    /// Bind a business rule: called once per decision-table row with that row's inputs.
    /// Return the outputs (<c>new { status = "approved" }</c>, a dictionary or a JsonObject),
    /// or throw the error the row expects.
    /// </summary>
    public Runner Rule(string id, Func<Row, object?> f)
    {
        _rules.Add((id, f));
        return this;
    }

    /// <summary>Bind a state machine: every (from, to) pair is tried.</summary>
    public Runner StateMachine<TEntity>(string name, IStateMachine<TEntity> machine)
    {
        _states.Add((name, (n, spec, source) => Checks.State(machine, n, spec, source)));
        return this;
    }

    /// <summary>Bind a performance budget: <paramref name="factory"/> does the setup and returns the code to time.</summary>
    public Runner Performance(string contract, Func<Action> factory)
    {
        _performance.Add((contract, factory));
        return this;
    }

    /// <summary>
    /// Bind the authorization matrix for a contract: <c>f(role, effects)</c> calls it as
    /// <c>role</c> with otherwise valid inputs (and throws if refused). Wire <c>effects</c>
    /// into your test doubles: a refused call must leave it empty.
    /// </summary>
    public Runner Authorization(string contract, Action<string, Effects> f)
    {
        _authorization.Add((contract, f));
        return this;
    }

    /// <summary>Register a test that verifies one spec item (e.g. "FR-001").</summary>
    public Runner Test(string id, string name, Action<SpecContext> f) => Test([id], name, f);

    /// <summary>Register a test named after its method.</summary>
    public Runner Test(string id, Action<SpecContext> f) => Test([id], f.Method.Name, f);

    /// <summary>Register a test that verifies several spec items.</summary>
    public Runner Test(string[] ids, string name, Action<SpecContext> f)
    {
        _tests.Add((ids, name, f));
        return this;
    }

    /// <summary>Load the specs and build the tests; throws <see cref="SddConfigurationException"/> on bad references.</summary>
    public Suite Build()
    {
        var (version, entries) = ParseIr(_irJson ?? LoadIr());
        if (version != IrDocument.Version)
        {
            throw new SddConfigurationException(
                $"spec document version {version} is not supported (expected {IrDocument.Version}); "
                + "use the sdd CLI that matches this runtime");
        }
        var index = new Index(entries);
        var problems = new List<string>();

        Dictionary<(int, string), T> Bind<T>(IEnumerable<(string Name, T F)> items, string section, string method)
        {
            var bound = new Dictionary<(int, string), T>();
            foreach (var (name, f) in items)
            {
                try
                {
                    bound[index.ResolveIn(name, section, null)] = f;
                }
                catch (SddFailure e)
                {
                    problems.Add($".{method}(\"{name}\"): {e.Message}");
                }
            }
            return bound;
        }

        var rules = Bind(_rules, "rules", "Rule");
        var states = Bind(_states, "states", "StateMachine");
        var perf = Bind(_performance, "performance", "Performance");
        var authz = Bind(_authorization, "contracts", "Authorization");
        var json = _json;
        var cases = new List<SpecCase>();

        for (var specIndex = 0; specIndex < index.Specs.Count; specIndex++)
        {
            var spec = index.Specs[specIndex].Spec;
            var feature = spec.Feature;
            foreach (var (ruleId, rule) in spec.Rules)
            {
                var binding = rules.GetValueOrDefault((specIndex, ruleId));
                for (var row = 1; row <= rule.DecisionTable.Count; row++)
                {
                    var number = row;
                    cases.Add(new SpecCase(
                        $"{feature}::{ruleId}[{row}]",
                        [new CoverageKey(feature, "rule", ruleId)],
                        binding is null ? null : () => Checks.RuleRow(spec, ruleId, number, binding, json),
                        Hints.Missing("Rule", ruleId)));
                }
            }
            foreach (var (machine, transitions) in spec.States)
            {
                var binding = states.GetValueOrDefault((specIndex, machine));
                foreach (var source in transitions.Transitions.Keys)
                {
                    cases.Add(new SpecCase(
                        $"{feature}::{machine}[{source}]",
                        [new CoverageKey(feature, "state", machine)],
                        binding is null ? null : () => Fail(binding(machine, transitions, source)),
                        Hints.Missing("StateMachine", machine)));
                }
            }
            foreach (var (contract, budget) in spec.Performance)
            {
                var latency = budget.P50Ms is not null || budget.P95Ms is not null || budget.P99Ms is not null;
                var binding = perf.GetValueOrDefault((specIndex, contract));
                var runs = _perfRuns;
                cases.Add(new SpecCase(
                    $"{feature}::{contract}[performance]",
                    [new CoverageKey(feature, "performance", contract)],
                    binding is null || !latency ? null : () => Checks.Performance(contract, budget, binding, runs),
                    latency
                        ? Hints.Missing("Performance", contract)
                        : "throughput budgets need a load test; only latency is checked here"));
            }
            if (spec.Security.Authz.Count > 0)
            {
                foreach (var contract in spec.Contracts.Keys)
                {
                    var binding = authz.GetValueOrDefault((specIndex, contract));
                    foreach (var role in spec.Security.Authz.Keys)
                    {
                        cases.Add(new SpecCase(
                            $"{feature}::{contract}[as-{role}]",
                            [new CoverageKey(feature, "authorization", contract)],
                            binding is null ? null : () => Checks.Authorization(spec, contract, role, binding),
                            Hints.Missing("Authorization", contract)));
                    }
                }
            }
        }

        foreach (var (ids, name, f) in _tests)
        {
            var keys = new List<CoverageKey>();
            var requirements = new List<string>();
            var declared = new List<(string Id, SideEffects? Expected)>();
            int? feature = null;
            foreach (var id in ids)
            {
                try
                {
                    var (specIndex, item) = index.Resolve(id);
                    var spec = index.Specs[specIndex].Spec;
                    feature = specIndex;
                    if (Index.CoverageKind(spec, item) is { } kind)
                    {
                        keys.Add(new CoverageKey(spec.Feature, kind, item));
                    }
                    if (spec.Requirements.ContainsKey(item))
                    {
                        requirements.Add($"{spec.Feature}:{item}");
                        declared.Add((item, spec.Requirements[item].SideEffects));
                    }
                }
                catch (SddFailure e)
                {
                    problems.Add($".Test(\"{id}\", \"{name}\"): {e.Message}");
                }
            }
            var defaultRequirement = requirements.Count == 1 ? requirements[0] : null;
            var testFeature = feature;
            cases.Add(new SpecCase(name, keys, () =>
            {
                var effects = new Effects(reference =>
                {
                    var (specIndex, id) = index.ResolveIn(reference, "requirements", null);
                    return (id, index.Specs[specIndex].Spec.Requirements[id].SideEffects);
                }, defaultRequirement);
                try
                {
                    f(new SpecContext(index, effects, testFeature, json));
                }
                catch (Exception e) when (e.GetType().FullName == "NUnit.Framework.SuccessException")
                {
                    // Assert.Pass(): the test passed, so its side effects are still checked.
                    effects.AutoVerify(declared);
                    throw;
                }
                effects.AutoVerify(declared);
            }, null));
        }

        if (problems.Count > 0)
        {
            throw new SddConfigurationException($"invalid spec references:\n  {string.Join("\n  ", problems)}");
        }
        return new Suite(index, cases, _strict);
    }

    /// <summary>
    /// Build and run every test (those matching <paramref name="filter"/>, if given) in
    /// this process, print the coverage report to <paramref name="output"/> (default:
    /// standard error) and return the report.
    /// </summary>
    public Report Execute(Func<string, bool>? filter = null, TextWriter? output = null)
    {
        var suite = Build();
        var selected = suite.Cases.Where(c => filter is null || filter(c.Name)).ToList();
        foreach (var test in selected)
        {
            suite.Run(test);
        }
        return suite.Finish(partial: selected.Count < suite.Cases.Count, output ?? Console.Error);
    }

    private static void Fail(string? problem)
    {
        if (problem is not null)
        {
            throw new SddFailure(problem);
        }
    }

    private static (int, List<SpecEntry>) ParseIr(string json)
    {
        try
        {
            return IrDocument.Parse(json);
        }
        catch (Exception e) when (e is JsonException or FormatException or InvalidOperationException or InvalidCastException)
        {
            throw new SddConfigurationException($"invalid spec document: {e.Message}");
        }
    }

    private string FindRoot()
    {
        if (_root is not null)
        {
            return Path.GetFullPath(_root);
        }
        var first = _specPaths.FirstOrDefault() ?? "spec";
        for (var dir = new DirectoryInfo(AppContext.BaseDirectory); dir is not null; dir = dir.Parent)
        {
            var candidate = Path.Combine(dir.FullName, first);
            if (Directory.Exists(candidate) || File.Exists(candidate))
            {
                return dir.FullName;
            }
        }
        return Directory.GetCurrentDirectory();
    }

    private string LoadIr()
    {
        var bin = Environment.GetEnvironmentVariable("SDD_BIN") is { Length: > 0 } b ? b : "sdd";
        var start = new ProcessStartInfo(bin)
        {
            WorkingDirectory = FindRoot(),
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
        };
        start.ArgumentList.Add("export");
        foreach (var path in _specPaths)
        {
            start.ArgumentList.Add(path);
        }
        Process process;
        try
        {
            process = Process.Start(start) ?? throw new InvalidOperationException("no process started");
        }
        catch (Exception e)
        {
            throw new SddConfigurationException(
                $"cannot run `{bin} export`: {e.Message}. Install the sdd CLI (pip install ./vendor/sdd) or set SDD_BIN.");
        }
        using (process)
        {
            var stderr = process.StandardError.ReadToEndAsync();
            var stdout = process.StandardOutput.ReadToEnd();
            process.WaitForExit();
            if (process.ExitCode != 0)
            {
                throw new SddConfigurationException(
                    $"`{bin} export {string.Join(" ", _specPaths)}` failed:\n{stderr.Result.Trim()}");
            }
            return stdout;
        }
    }
}

/// <summary>(feature, kind, name); kind is requirement | rule | state | performance | authorization.</summary>
public sealed record CoverageKey(string Feature, string Kind, string Name);

/// <summary>One test of a suite: generated from the spec, or registered.</summary>
public sealed class SpecCase
{
    internal SpecCase(string name, List<CoverageKey> covers, Action? body, string? skip)
    {
        Name = name;
        Covers = covers;
        Body = body;
        SkipReason = skip;
    }

    public string Name { get; }
    public IReadOnlyList<CoverageKey> Covers { get; }
    internal Action? Body { get; }

    /// <summary>Why the test is skipped when it has no body (a missing binding).</summary>
    public string? SkipReason { get; }

    public override string ToString() => Name;
}

/// <summary>The built tests of a run, their outcomes and the coverage report.</summary>
public sealed class Suite
{
    private readonly Index _index;
    private readonly bool _strict;
    private readonly object _lock = new();
    private readonly SortedDictionary<string, Outcome> _outcomes = new(StringComparer.Ordinal);

    internal Suite(Index index, List<SpecCase> cases, bool strict)
    {
        _index = index;
        Cases = cases;
        _strict = strict;
    }

    public IReadOnlyList<SpecCase> Cases { get; }

    /// <summary>How many tests have been run so far.</summary>
    public int Ran { get; private set; }

    /// <summary>Run one test and record its outcome. The exception is the failure, if any.</summary>
    public (Outcome Outcome, Exception? Error) Run(SpecCase test)
    {
        Outcome outcome;
        Exception? error = null;
        if (test.Body is null)
        {
            outcome = new Outcome(OutcomeKind.Skipped, test.SkipReason ?? "");
        }
        else
        {
            try
            {
                test.Body();
                outcome = Outcome.Passed;
            }
            catch (Exception e)
            {
                var name = e.GetType().FullName ?? "";
                if (name is "NUnit.Framework.IgnoreException" or "NUnit.Framework.InconclusiveException")
                {
                    outcome = new Outcome(OutcomeKind.Skipped, e.Message);
                }
                else if (name == "NUnit.Framework.SuccessException")
                {
                    outcome = Outcome.Passed;
                }
                else
                {
                    outcome = new Outcome(OutcomeKind.Failed, e is SddFailure ? e.Message : ErrorCodes.Describe(e));
                }
                error = e;
            }
        }
        lock (_lock)
        {
            _outcomes[test.Name] = outcome;
            Ran++;
        }
        return (outcome, error);
    }

    /// <summary>
    /// Compute coverage, print the report to <paramref name="output"/> and return it.
    /// <paramref name="partial"/>: tests were filtered, so strict mode is not enforced.
    /// </summary>
    public Report Finish(bool partial, TextWriter output)
    {
        SortedDictionary<string, Outcome> outcomes;
        lock (_lock)
        {
            outcomes = new SortedDictionary<string, Outcome>(_outcomes, StringComparer.Ordinal);
        }
        var testsFailed = outcomes.Values.Any(o => o.Kind == OutcomeKind.Failed);
        var coverage = Coverage(outcomes);
        var uncovered = coverage.Any(line => line.Status != "passed");
        var report = new Report
        {
            Outcomes = outcomes,
            Coverage = coverage,
            TestsFailed = testsFailed,
            StrictFailed = _strict && !partial && !testsFailed && uncovered,
        };
        Print(report, _strict && partial, output);
        return report;
    }

    private List<CoverageLine> Coverage(SortedDictionary<string, Outcome> outcomes)
    {
        var lines = new List<CoverageLine>();
        foreach (var key in _index.CoverageKeys())
        {
            var results = Cases.Where(c => c.Covers.Contains(key))
                .Select(c => outcomes.GetValueOrDefault(c.Name))
                .OfType<Outcome>()
                .ToList();
            var failed = results.Count(o => o.Kind == OutcomeKind.Failed);
            var passed = results.Count(o => o.Kind == OutcomeKind.Passed);
            var (status, detail) =
                failed > 0 ? ("failed", $"{failed} failing test(s)")
                : passed > 0 ? ("passed", $"{results.Count} test(s)")
                : results.FirstOrDefault() is { Kind: OutcomeKind.Skipped } skipped ? ("skipped", skipped.Message)
                : ("missing", Hints.For(key));
            lines.Add(new CoverageLine(key.Feature, _index.Label(key), status, detail));
        }
        return lines;
    }

    private void Print(Report report, bool notEnforced, TextWriter output)
    {
        output.WriteLine();
        output.WriteLine("----------------------------- sdd spec coverage -----------------------------");
        foreach (var (_, spec) in _index.Specs)
        {
            var lines = report.Coverage.Where(l => l.Feature == spec.Feature).ToList();
            var covered = lines.Count(l => l.Status == "passed");
            output.WriteLine($"{spec.Feature}: {covered}/{lines.Count} spec items covered");
            foreach (var line in lines.Where(l => l.Status != "passed"))
            {
                output.WriteLine($"  {line.Status,-8} {line.Item}  ({line.Detail})");
            }
        }
        if (report.StrictFailed)
        {
            output.WriteLine("strict: some spec items are not covered by a passing test");
        }
        else if (notEnforced)
        {
            output.WriteLine("strict not enforced: tests were filtered");
        }
        output.Flush();
    }
}

internal static class Hints
{
    public static string Missing(string method, string name) =>
        $"no binding: register one with .{method}(\"{name}\", ...)";

    public static string For(CoverageKey key) => key.Kind switch
    {
        "requirement" => $"no test registered with .Test(\"{key.Name}\", ...)",
        "rule" => Missing("Rule", key.Name),
        "state" => Missing("StateMachine", key.Name),
        "authorization" => Missing("Authorization", key.Name),
        _ => Missing("Performance", key.Name),
    };
}

/// <summary>The loaded specs, with ID lookup across them.</summary>
internal sealed class Index(List<SpecEntry> specs)
{
    public List<SpecEntry> Specs { get; } = specs;

    private static IEnumerable<string> Ids(Spec spec) =>
        spec.Requirements.Keys.Concat(spec.Contracts.Keys).Concat(spec.Rules.Keys)
            .Concat(spec.States.Keys).Concat(spec.Errors.Keys);

    /// <summary>"FR-001" (unique across specs) or "feature:FR-001" -> (spec index, id).</summary>
    public (int, string) Resolve(string reference)
    {
        var colon = reference.IndexOf(':');
        if (colon >= 0)
        {
            var (feature, id) = (reference[..colon], reference[(colon + 1)..]);
            var found = Specs.FindIndex(e => e.Spec.Feature == feature && Ids(e.Spec).Contains(id));
            return found >= 0 ? (found, id) : throw new SddFailure($"unknown spec item '{reference}'");
        }
        var matches = Enumerable.Range(0, Specs.Count).Where(i => Ids(Specs[i].Spec).Contains(reference)).ToList();
        return matches.Count switch
        {
            0 => throw new SddFailure($"unknown spec item '{reference}'"),
            1 => (matches[0], reference),
            _ => throw new SddFailure($"'{reference}' is ambiguous; write it as 'feature:{reference}'"),
        };
    }

    private static bool InSection(Spec spec, string id, string section) => section switch
    {
        "requirements" => spec.Requirements.ContainsKey(id),
        "contracts" => spec.Contracts.ContainsKey(id),
        "rules" => spec.Rules.ContainsKey(id),
        "states" => spec.States.ContainsKey(id),
        "performance" => spec.Performance.ContainsKey(id),
        _ => false,
    };

    /// <summary>Resolve and require the item to be in <paramref name="section"/>. <paramref name="prefer"/> breaks ties toward a spec.</summary>
    public (int, string) ResolveIn(string reference, string section, int? prefer)
    {
        if (prefer is { } p && !reference.Contains(':') && InSection(Specs[p].Spec, reference, section))
        {
            return (p, reference);
        }
        var (i, id) = Resolve(reference);
        return InSection(Specs[i].Spec, id, section)
            ? (i, id)
            : throw new SddFailure($"'{reference}' is not in {section}");
    }

    public static string? CoverageKind(Spec spec, string id) =>
        spec.Requirements.ContainsKey(id) ? "requirement"
        : spec.Rules.ContainsKey(id) ? "rule"
        : spec.States.ContainsKey(id) ? "state"
        : null;

    public IEnumerable<CoverageKey> CoverageKeys()
    {
        foreach (var (_, spec) in Specs)
        {
            var f = spec.Feature;
            foreach (var k in spec.Requirements.Keys)
            {
                yield return new CoverageKey(f, "requirement", k);
            }
            foreach (var k in spec.Rules.Keys)
            {
                yield return new CoverageKey(f, "rule", k);
            }
            foreach (var k in spec.States.Keys)
            {
                yield return new CoverageKey(f, "state", k);
            }
            foreach (var k in spec.Performance.Keys)
            {
                yield return new CoverageKey(f, "performance", k);
            }
            if (spec.Security.Authz.Count > 0)
            {
                foreach (var k in spec.Contracts.Keys)
                {
                    yield return new CoverageKey(f, "authorization", k);
                }
            }
        }
    }

    public string Label(CoverageKey key)
    {
        var spec = Specs.First(e => e.Spec.Feature == key.Feature).Spec;
        return key.Kind switch
        {
            "requirement" => $"{key.Name} {spec.Requirements[key.Name].Title}",
            "rule" => $"{key.Name} {spec.Rules[key.Name].Title}",
            "state" => $"state machine `{key.Name}`",
            "authorization" => $"authorization for `{key.Name}`",
            _ => $"performance budget `{key.Name}`",
        };
    }
}

/// <summary>The checks behind the generated tests.</summary>
internal static class Checks
{
    public static void RuleRow(Spec spec, string ruleId, int rowNumber, Func<Row, object?> f, JsonSerializerOptions json)
    {
        var rule = spec.Rules[ruleId];
        var row = rule.DecisionTable[rowNumber - 1];
        var inputs = new JsonObject();
        foreach (var name in rule.Inputs)
        {
            if (row.TryGetPropertyValue(name, out var value))
            {
                inputs[name] = value?.DeepClone();
            }
        }
        var shown = inputs.Select(p => $"{p.Key}={SddJson.Show(p.Value)}");
        var @case = $"{ruleId} row {rowNumber} ({string.Join(", ", shown)})";
        var expected = row["error"] is JsonValue e && e.TryGetValue<string>(out var id) ? id : null;

        object? result;
        try
        {
            result = f(new Row(@case, inputs, json));
        }
        catch (Exception error) when (error is not SddFailure && ErrorCodes.Of(error) is { } code)
        {
            if (expected is null)
            {
                throw new SddFailure($"{@case}: returned error {code}: {ErrorCodes.Describe(error)}");
            }
            if (!spec.ErrorMatches(expected, code))
            {
                throw new SddFailure($"{@case}: expected {expected} ({spec.Errors[expected].Code}), got error code \"{code}\"");
            }
            return;
        }

        var output = result is JsonNode node ? node : JsonSerializer.SerializeToNode(result, json);
        if (expected is not null)
        {
            throw new SddFailure($"{@case}: expected {expected}, but it returned {SddJson.Show(output)}");
        }
        if (output is not JsonObject outputs)
        {
            throw new SddFailure($"{@case}: the binding must return an object of outputs, got {SddJson.Show(output)}");
        }
        var mismatches = new List<string>();
        foreach (var name in rule.Outputs)
        {
            if (!row.TryGetPropertyValue(name, out var want))
            {
                continue;
            }
            if (!outputs.TryGetPropertyValue(name, out var got))
            {
                mismatches.Add($"{name}: expected {SddJson.Show(want)}, got nothing");
            }
            else if (!SddJson.Equal(want, got))
            {
                mismatches.Add($"{name}: expected {SddJson.Show(want)}, got {SddJson.Show(got)}");
            }
        }
        if (mismatches.Count > 0)
        {
            throw new SddFailure($"{@case}:\n  {string.Join("\n  ", mismatches)}");
        }
    }

    public static string? State<TEntity>(IStateMachine<TEntity> machine, string name, StateMachineSpec spec, string source)
    {
        var state = machine.StateOf(machine.Start(source));
        if (state != source)
        {
            return $"Start(\"{source}\") returned an entity in state \"{state}\"";
        }
        var allowed = spec.Transitions[source];
        var problems = new List<string>();
        foreach (var target in spec.Transitions.Keys)
        {
            var entity = machine.Start(source);
            var isAllowed = allowed.Contains(target);
            Exception? refused = null;
            try
            {
                machine.Apply(entity, target);
            }
            catch (Exception e)
            {
                refused = e;
            }
            var now = machine.StateOf(entity);
            if (refused is not null && isAllowed)
            {
                problems.Add($"{source} -> {target} is allowed but failed: {ErrorCodes.Describe(refused)}");
            }
            else if (refused is not null && now != source)
            {
                problems.Add($"{source} -> {target} was refused but the state became \"{now}\"");
            }
            else if (refused is null && !isAllowed)
            {
                problems.Add($"{source} -> {target} is forbidden but was accepted");
            }
            else if (refused is null && now != target)
            {
                problems.Add($"{source} -> {target} succeeded but the state is \"{now}\"");
            }
        }
        return problems.Count == 0
            ? null
            : $"state machine `{name}` from `{source}`:\n  - {string.Join("\n  - ", problems)}";
    }

    public static void Performance(string name, Budget budget, Func<Action> factory, int runs)
    {
        var f = factory();
        for (var i = 0; i < Math.Min(runs, 3); i++)
        {
            f();
        }
        var samples = new List<double>();
        for (var i = 0; i < runs; i++)
        {
            var start = Stopwatch.GetTimestamp();
            f();
            samples.Add(Stopwatch.GetElapsedTime(start).TotalMilliseconds);
        }
        samples.Sort();
        double Percentile(double p)
        {
            var rank = (int)Math.Ceiling(p / 100.0 * samples.Count);
            return samples[Math.Max(rank - 1, 0)];
        }
        var problems = new List<string>();
        foreach (var (label, p, limit) in new[] { ("p50", 50.0, budget.P50Ms), ("p95", 95.0, budget.P95Ms), ("p99", 99.0, budget.P99Ms) })
        {
            if (limit is not { } max)
            {
                continue;
            }
            var got = Percentile(p);
            if (got > max)
            {
                problems.Add(string.Create(CultureInfo.InvariantCulture,
                    $"{label} {got:0.00} ms exceeds the budget of {max} ms"));
            }
        }
        if (problems.Count > 0)
        {
            throw new SddFailure($"`{name}` over {runs} runs:\n  - {string.Join("\n  - ", problems)}");
        }
    }

    public static void Authorization(Spec spec, string contract, string role, Action<string, Effects> f)
    {
        var allowed = spec.Security.Authz[role].Contains(contract);
        var denied = spec.Security.DeniedError;
        var denial = denied is null ? "an error" : $"{denied} ({spec.Errors[denied].Code})";
        var effects = new Effects();
        try
        {
            f(role, effects);
        }
        catch (Exception error) when (error is not SddFailure)
        {
            var code = ErrorCodes.Of(error);
            var isDenial = denied is null || (code is not null && spec.ErrorMatches(denied, code));
            if (!isDenial)
            {
                throw new SddFailure(
                    $"calling `{contract}` as `{role}` returned error {code ?? "(no code)"} ({ErrorCodes.Describe(error)}), "
                    + $"which is not a denial (expected {denial} or success)");
            }
            if (allowed)
            {
                throw new SddFailure($"role `{role}` may call `{contract}`, but was denied");
            }
            var problems = Effects.Compare(new SideEffects(), effects.Recorded);
            if (problems.Count > 0)
            {
                throw new SddFailure(
                    $"role `{role}` was refused `{contract}`, but the refused call had side effects:\n  - {string.Join("\n  - ", problems)}");
            }
            return;
        }
        if (!allowed)
        {
            throw new SddFailure($"role `{role}` may not call `{contract}`, but the call succeeded (expected {denial})");
        }
    }
}
