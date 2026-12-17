// The test runner: generated tests, registered tests, coverage and strict mode.

using System.Collections.Concurrent;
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

/// <summary>What a test gets: guards of contracts, and the services of tests/wiring.yaml.</summary>
public sealed class SpecContext
{
    private readonly Index _index;
    private readonly ConcurrentDictionary<ContractUse, bool> _uses;
    private readonly JsonSerializerOptions _json;
    private readonly SpecCase _test;

    internal SpecContext(
        Index index, ConcurrentDictionary<ContractUse, bool> uses, JsonSerializerOptions json, SpecCase test, Talk talk)
    {
        _index = index;
        _uses = uses;
        _json = json;
        _test = test;
        Talk = talk;
    }

    internal Talk Talk { get; }

    /// <summary>A guard enforcing contract <paramref name="name"/> ("place_order" or "feature:place_order").</summary>
    /// <param name="name">The contract.</param>
    /// <param name="directory">
    /// The directory that the code works in: its files are compared with the spec by their names there
    /// (default: a new directory of sdd).
    /// </param>
    public ContractGuard Contract(string name, string? directory = null)
    {
        var (spec, id) = Find(name);
        return new ContractGuard(spec, id, directory, _json, Recorder(spec, id), Talk);
    }

    /// <summary>A guard that uses a command, a server, an event or a file as its user does.</summary>
    /// <param name="name">The contract.</param>
    /// <param name="baseUrl">
    /// A server that the test started: "http://host:port", or "host:port" for gRPC. Without it, sdd starts the
    /// server as tests/wiring.yaml says.
    /// </param>
    /// <param name="directory">
    /// Where the program works (default: a new directory for each test). For a file, it stands for the project
    /// directory, "~" and "/".
    /// </param>
    /// <param name="environment">Added to the environment of a command; null removes a variable.</param>
    /// <param name="timeout">The time limit of one use (default: 60 seconds).</param>
    public InterfaceGuard Interface(
        string name, string? baseUrl = null, string? directory = null,
        IReadOnlyDictionary<string, string?>? environment = null, TimeSpan? timeout = null)
    {
        var (spec, id) = Find(name);
        if (spec.Contracts[id].Mode == "call")
        {
            throw new SddFailure($"contract `{id}` is a function: use Contract(\"{id}\")");
        }
        var options = InterfaceGuard.Options(baseUrl, directory, environment, timeout);
        return new InterfaceGuard(spec, id, options, _json, Recorder(spec, id), Talk);
    }

    /// <summary>A service of tests/wiring.yaml: its address, what it answers and what it got.</summary>
    public Service Service(string name) => new(name, Talk, _json);

    private (Spec, string) Find(string name)
    {
        var (index, id) = _index.ResolveIn(name, "contracts", _test.Feature);
        return (_index.Specs[index].Spec, id);
    }

    private Action<string?> Recorder(Spec spec, string contract) =>
        outcome => _uses.TryAdd(new ContractUse(_test.Name, spec.Feature, contract, outcome), true);
}

/// <summary>One use of a contract by a test (the outcome is null for a function).</summary>
internal sealed record ContractUse(string Test, string Feature, string Contract, string? Outcome);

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

/// <summary>Coverage status of one spec item (status: passed | failed | skipped | missing | unproven).</summary>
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
    private readonly List<(string Name, Action<string, SpecContext> F)> _authorization = [];
    private readonly List<(string[] Ids, string Name, Action<SpecContext> F)> _tests = [];

    private readonly AsyncLocal<SpecContext?> _context = new(); // each running test has its own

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
    /// Bind the authorization matrix for a contract: <c>f(role, ctx)</c> uses it as <c>role</c>
    /// with otherwise valid inputs (and throws if refused). Use the contract through <c>ctx</c>: a
    /// refused call must have no side effects.
    /// </summary>
    public Runner Authorization(string contract, Action<string, SpecContext> f)
    {
        _authorization.Add((contract, f));
        return this;
    }

    /// <summary>What a test gets, for the bindings of a rule, which get none.</summary>
    public SpecContext Context => _context.Value
        ?? throw new InvalidOperationException("Context: use it inside a binding, when the runner runs");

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
                        binding is null ? null : _ => Checks.RuleRow(spec, ruleId, number, binding, json),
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
                        binding is null ? null : _ => Fail(binding(machine, transitions, source)),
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
                    binding is null || !latency ? null : _ => Checks.Performance(contract, budget, binding, runs),
                    latency
                        ? Hints.Missing("Performance", contract)
                        : "throughput budgets need a load test; only latency is checked here")
                { Alone = true });
            }
            if (spec.Security.Authz.Count > 0)
            {
                foreach (var contract in spec.RoleContracts)
                {
                    var binding = authz.GetValueOrDefault((specIndex, contract));
                    foreach (var role in spec.Security.Authz.Keys)
                    {
                        cases.Add(new SpecCase(
                            $"{feature}::{contract}[as-{role}]",
                            [new CoverageKey(feature, "authorization", contract)],
                            binding is null ? null : ctx => Checks.Authorization(
                                spec, contract, role, binding, ctx),
                            Hints.Missing("Authorization", contract)));
                    }
                }
            }
        }

        foreach (var (ids, name, f) in _tests)
        {
            var keys = new List<CoverageKey>();
            var requirements = new List<string>();
            var alone = false;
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
                        var contract = spec.Requirements[item].Contract;
                        // The program of these does the work, not the test process.
                        alone |= contract is null
                            || spec.Contracts[contract].Kind is not ("cli" or "http" or "graphql" or "grpc");
                    }
                }
                catch (SddFailure e)
                {
                    problems.Add($".Test(\"{id}\", \"{name}\"): {e.Message}");
                }
            }
            cases.Add(new SpecCase(name, keys, f, null)
            {
                Feature = feature,
                Requirements = requirements,
                Alone = alone,
            });
        }

        if (problems.Count > 0)
        {
            throw new SddConfigurationException($"invalid spec references:\n  {string.Join("\n  ", problems)}");
        }
        var root = FindRoot();
        var specs = _specPaths.Select(p => Path.GetFullPath(p, root)).ToArray();
        return new Suite(index, cases, _strict, json, context => _context.Value = context,
            test => new Talk(test.Name, root, specs, test.Requirements, test.Alone));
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
        var (status, stdout, stderr) = SddCli.Run(FindRoot(), "export", _specPaths, "", problem => new SddConfigurationException(
            $"{problem}. Install the sdd CLI (pip install ./vendor/sdd) or set SDD_BIN."));
        return status == 0
            ? stdout
            : throw new SddConfigurationException($"`sdd export {string.Join(" ", _specPaths)}` failed:\n{stderr.Trim()}");
    }
}

/// <summary>(feature, kind, name); kind is requirement | outcome | rule | state | performance | authorization.</summary>
public sealed record CoverageKey(string Feature, string Kind, string Name);

/// <summary>One test of a suite: generated from the spec, or registered.</summary>
public sealed class SpecCase
{
    internal SpecCase(string name, List<CoverageKey> covers, Action<SpecContext>? body, string? skip)
    {
        Name = name;
        Covers = covers;
        Body = body;
        SkipReason = skip;
    }

    public string Name { get; }
    public IReadOnlyList<CoverageKey> Covers { get; }
    internal Action<SpecContext>? Body { get; }

    /// <summary>The spec of a registered test: its names are looked up there first.</summary>
    internal int? Feature { get; init; }

    /// <summary>What a registered test shows, as "feature:FR-001".</summary>
    internal IReadOnlyList<string> Requirements { get; init; } = [];

    /// <summary>If no other test may run beside it: it calls functions, or it measures time.</summary>
    internal bool Alone { get; init; }

    /// <summary>Why the test is skipped when it has no body (a missing binding).</summary>
    public string? SkipReason { get; }

    public override string ToString() => Name;
}

/// <summary>The built tests of a run, their outcomes and the coverage report.</summary>
public sealed class Suite
{
    private readonly Index _index;
    private readonly bool _strict;
    private readonly JsonSerializerOptions _json;
    private readonly Action<SpecContext?> _running;
    private readonly Func<SpecCase, Talk> _talk;
    private readonly ConcurrentDictionary<ContractUse, bool> _uses = new();
    private readonly ConcurrentDictionary<(string Test, string Requirement), string?> _shown = new(); // why not, or null
    private readonly object _lock = new();
    private readonly SortedDictionary<string, Outcome> _outcomes = new(StringComparer.Ordinal);

    internal Suite(
        Index index, List<SpecCase> cases, bool strict, JsonSerializerOptions json,
        Action<SpecContext?> running, Func<SpecCase, Talk> talk)
    {
        _index = index;
        Cases = cases;
        _strict = strict;
        _json = json;
        _running = running;
        _talk = talk;
    }

    public IReadOnlyList<SpecCase> Cases { get; }

    /// <summary>How many tests have been run so far.</summary>
    public int Ran { get; private set; }

    /// <summary>Run one test and record its outcome. The exception is the failure, if any.</summary>
    public (Outcome Outcome, Exception? Error) Run(SpecCase test)
    {
        var (outcome, error) = test.Body is null
            ? (new Outcome(OutcomeKind.Skipped, test.SkipReason ?? ""), null)
            : Try(test, test.Body);
        lock (_lock)
        {
            _outcomes[test.Name] = outcome;
            Ran++;
        }
        return (outcome, error);
    }

    /// <summary>Run the body, then ask sdd what it saw.</summary>
    private (Outcome, Exception?) Try(SpecCase test, Action<SpecContext> body)
    {
        var talk = _talk(test);
        talk.Enter();
        var context = new SpecContext(_index, _uses, _json, test, talk);
        _running(context);
        try
        {
            Exception? error = null;
            try
            {
                body(context);
            }
            catch (Exception e)
            {
                error = e;
            }
            var (outcome, problem) = (OutcomeOf(error), Finish(test, talk));
            // A test that failed keeps its own message.
            return outcome.Kind == OutcomeKind.Passed && problem is not null
                ? (new Outcome(OutcomeKind.Failed, problem.Message), problem)
                : (outcome, error);
        }
        finally
        {
            _running(null);
            talk.Leave();
        }
    }

    private static Outcome OutcomeOf(Exception? error) => error?.GetType().FullName switch
    {
        null or "NUnit.Framework.SuccessException" => Outcome.Passed,
        "NUnit.Framework.IgnoreException" or "NUnit.Framework.InconclusiveException" =>
            new Outcome(OutcomeKind.Skipped, error.Message),
        _ => new Outcome(OutcomeKind.Failed, error is SddFailure ? error.Message : ErrorCodes.Describe(error)),
    };

    /// <summary>Keep what the test proved, and give the problems that sdd found.</summary>
    private SddFailure? Finish(SpecCase test, Talk talk)
    {
        JsonObject? found;
        try
        {
            found = talk.Finish();
        }
        catch (SddFailure problem)
        {
            return problem;
        }
        foreach (var requirement in IrDocument.Strings(found?["proven"]))
        {
            _shown[(test.Name, requirement)] = null;
        }
        foreach (var (requirement, why) in IrDocument.Map(found?["unproven"], IrDocument.Str))
        {
            _shown[(test.Name, requirement)] = why;
        }
        var problems = IrDocument.Strings(found?["problems"]).Concat(talk.Unseen()).ToList();
        return problems.Count == 0 ? null : new SddFailure(string.Join("\n", problems));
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

    /// <summary>The contract of a requirement when none of its passing tests used it, else null.</summary>
    private string? UnusedContract(SortedDictionary<string, Outcome> outcomes, CoverageKey key)
    {
        if (key.Kind != "requirement")
        {
            return null;
        }
        var contract = _index.Specs.First(e => e.Spec.Feature == key.Feature).Spec.Requirements[key.Name].Contract;
        var used = Cases
            .Where(c => c.Covers.Contains(key) && outcomes.GetValueOrDefault(c.Name)?.Kind == OutcomeKind.Passed)
            .Any(c => _uses.Keys.Any(u =>
                u.Test == c.Name && u.Feature == key.Feature && u.Contract == contract));
        return used ? null : contract;
    }

    /// <summary>Why nobody knows that the declared side effects are the real ones, else null.</summary>
    private string? WhyUnproven(SortedDictionary<string, Outcome> outcomes, CoverageKey key)
    {
        if (key.Kind != "requirement"
            || !_index.Specs.First(e => e.Spec.Feature == key.Feature).Spec.Requirements[key.Name].DeclaresSideEffects)
        {
            return null;
        }
        var why = "no passing test of it used a contract";
        foreach (var test in Cases.Where(c =>
                     c.Covers.Contains(key) && outcomes.GetValueOrDefault(c.Name)?.Kind == OutcomeKind.Passed))
        {
            if (_shown.TryGetValue((test.Name, $"{key.Feature}:{key.Name}"), out var told))
            {
                if (told is null)
                {
                    return null;
                }
                why = told;
            }
        }
        return $"its side effects are not proven: {Talk.NotSeen() ?? why}";
    }

    private List<CoverageLine> Coverage(SortedDictionary<string, Outcome> outcomes)
    {
        var lines = new List<CoverageLine>();
        foreach (var key in _index.CoverageKeys())
        {
            var results = Cases.Where(c => c.Covers.Contains(key))
                .Select(c => outcomes.GetValueOrDefault(c.Name))
                .Concat(_uses.Keys
                    .Where(u => key == new CoverageKey(u.Feature, "outcome", $"{u.Contract}.{u.Outcome}"))
                    .Select(u => outcomes.GetValueOrDefault(u.Test))
                    .Where(o => o?.Kind == OutcomeKind.Passed))
                .OfType<Outcome>()
                .ToList();
            var unused = UnusedContract(outcomes, key);
            var unproven = WhyUnproven(outcomes, key);
            var failed = results.Count(o => o.Kind == OutcomeKind.Failed);
            var passed = results.Count(o => o.Kind == OutcomeKind.Passed);
            var (status, detail) =
                failed > 0 ? ("failed", $"{failed} failing test(s)")
                : passed > 0 && unused is not null
                    ? ("unproven", $"no passing test of it used `{unused}` through sdd")
                : passed > 0 && unproven is not null ? ("unproven", unproven)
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
        "outcome" => "no passing test saw it",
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
            foreach (var (k, contract) in spec.Contracts)
            {
                foreach (var outcome in contract.Outcomes)
                {
                    yield return new CoverageKey(f, "outcome", $"{k}.{outcome}");
                }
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
                foreach (var k in spec.RoleContracts)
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
            "outcome" when key.Name.Split('.', 2) is [var contract, var outcome] => $"outcome {outcome} of `{contract}`",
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

    public static void Authorization(Spec spec, string contract, string role, Action<string, SpecContext> f, SpecContext ctx)
    {
        var allowed = spec.Security.Authz[role].Contains(contract);
        var denied = spec.Security.DeniedError;
        var denial = denied is null ? "an error" : $"{denied} ({spec.Errors[denied].Code})";
        try
        {
            f(role, ctx);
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
            ctx.Talk.Denied = true;
            if (Talk.NotSeen() is null && !ctx.Talk.Looked)
            {
                throw new SddFailure(
                    $"nobody saw what the refused call of `{contract}` did: the binding must use the contract through its ctx");
            }
            return;
        }
        if (!allowed)
        {
            throw new SddFailure($"role `{role}` may not call `{contract}`, but the call succeeded (expected {denial})");
        }
    }
}
