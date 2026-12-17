// Tests of the interface guard on fixtures/interfaces: a command, an event and a file.

using System.Text.Json;
using System.Text.Json.Nodes;
using NUnit.Framework;

namespace Sdd.Tests;

public class InterfaceTests
{
    private static Runner Tool() => new Runner().Specs("tests/fixtures/interfaces").Strict()
        .Authorization("greet", (role, ctx) => ctx
            .Interface("greet", environment: new Dictionary<string, string?> { ["ROLE"] = role })
            .Use(new { name = "Ada" })
            .ThrowIfError());

    private static Runner WithGreetings(Runner runner) => runner.Rule("BR-001", row => new
    {
        printed = runner.Context.Interface("greet").Use(new { name = row.Get<string>("name") })
            .Expect("0").Text("stdout").Trim(),
    });

    private static Report Run(Runner runner) => runner.Execute(output: TextWriter.Null);

    private static Dictionary<string, object> Greeting(string name, string greeting) => new()
    {
        ["name"] = name,
        ["environment"] = new Dictionary<string, string> { ["GREETING"] = greeting },
    };

    private static void Greets(SpecContext ctx)
    {
        var greet = ctx.Interface("greet", directory: ".");
        var seen = greet.Use(Greeting("Ada", "Hi")).Expect("0");
        Calc.Check(seen.Text("stdout") == "Hi, Ada!\n", seen.Text("stdout"));
        greet.Use(new { name = "bad" }).Expect("ERR-001");
        greet.Use().Expect("2");
    }

    /// <summary>Keeps a log, in the new directory that sdd makes for the test.</summary>
    private static Action<SpecContext> Logs(string log) => ctx => ctx.Interface("greet")
        .Use(new Dictionary<string, object>
        {
            ["name"] = "Ada",
            ["environment"] = new Dictionary<string, string> { ["LOG"] = log },
        })
        .Expect("0");

    private static void TakesWords(SpecContext ctx)
    {
        var directory = Directory.CreateTempSubdirectory("sdd").FullName;
        try
        {
            var said = ctx.Interface("word_said", directory: directory).Receive(delivery =>
            {
                if (delivery.Payload?["word"] is not JsonValue value
                    || !value.TryGetValue<string>(out var word) || word == "bad")
                {
                    throw new SpecError("BAD_WORD");
                }
                File.WriteAllText(Path.Combine(directory, "words.json"), JsonSerializer.Serialize(new[] { word }));
            });
            said.Use(new { payload = new { word = "hi" } }).Expect("accepted");
            foreach (var refused in new object[] { "bad", 3 })
            {
                said.Use(new { payload = new { word = refused } }).Expect("ERR-001");
            }
            // Relative to this process, not to the project.
            var relative = Path.GetRelativePath(Directory.GetCurrentDirectory(), directory);
            ctx.Interface("word_list", directory: relative).Use().Expect("written");
        }
        finally
        {
            Directory.Delete(directory, recursive: true);
        }
    }

    private static void AssertFailed(Report report, string test, string told)
    {
        var outcome = report.Outcome(test);
        Assert.That(outcome?.Kind, Is.EqualTo(OutcomeKind.Failed));
        Assert.That(outcome!.Message, Does.Contain(told));
    }

    [Test]
    public void InterfacesAreUsedAndCovered()
    {
        var report = Run(WithGreetings(Tool()).Test("FR-001", Greets).Test("FR-002", TakesWords)
            .Test("FR-003", "logs", Logs("1")));
        Assert.That(report.Success, string.Join("\n", report.Outcomes) + "\n" + string.Join("\n", report.Coverage));
        Assert.That(report.Coverage, Has.Count.EqualTo(11));
    }

    [Test]
    public void OutcomesThatNoPassingTestSawAreMissing()
    {
        var report = Run(Tool()
            .Test("FR-001", "around", _ => { })
            .Test("FR-002", "fails", ctx => ctx.Interface("greet").Use().Expect("0")));
        AssertFailed(report, "fails", "`greet`: expected 0, got outcome 2");
        foreach (var wanted in new[]
                 {
                     new CoverageLine("tool", "FR-001 Greet someone", "unproven", "no passing test of it used `greet` through sdd"),
                     new CoverageLine("tool", "outcome 2 of `greet`", "missing", "no passing test saw it"),
                     new CoverageLine("tool", "outcome 0 of `greet`", "passed", "1 test(s)"),
                 })
        {
            Assert.That(report.Coverage, Does.Contain(wanted));
        }
    }

    private static readonly (Action<SpecContext> Test, string Told)[] Broken =
    [
        (ctx => ctx.Interface("greet").Use(new { name = "crash" }),
            "gave the outcome 3, which the contract does not declare"),
        (ctx => ctx.Interface("greet").Use(Greeting("Ada", "hi")), "stdout does not match"),
        (ctx => ctx.Contract("greet"), "is a cli interface"),
        (ctx => ctx.Interface("word_said").Use(), "with Receive"),
        (ctx => ctx.Interface("greet").Receive(_ => { }).Use(), "sdd uses the real one, not a function"),
        (ctx => ctx.Interface("word_said").Receive(_ => throw new InvalidOperationException("a bug"))
            .Use(new { payload = new { word = "hi" } }), "which is not in the spec's error catalog"),
    ];

    [Test]
    public void InterfacesThatBreakTheirContractFail()
    {
        foreach (var (test, told) in Broken)
        {
            AssertFailed(Run(Tool().Test("FR-001", "broken", test)), "broken", told);
        }
    }

    [Test]
    public void AProblemThatATestCatchesFailsItToo()
    {
        foreach (var (use, told) in new (Action<SpecContext>, string)[]
                 {
                     (ctx => ctx.Interface("greet").Use(new { name = "crash" }), "gave the outcome 3"),
                     (ctx => ctx.Service("printer").Address(), "printer"),
                 })
        {
            AssertFailed(Run(Tool().Test("FR-001", "caught", ctx =>
            {
                Greets(ctx);
                try
                {
                    use(ctx);
                }
                catch (SddFailure)
                {
                }
            })), "caught", told);
        }
    }

    [Test]
    public void AnAnswerThatNobodyCheckedFails()
    {
        AssertFailed(
            Run(Tool().Test("FR-003", "logs", ctx => ctx.Interface("greet").Use(new { name = "Ada" }))),
            "logs", "`greet` was used, but its outcome was never checked: add .Expect(...)");
    }

    [Test]
    public void WithoutASessionInterfacesWork()
    {
        var session = Environment.GetEnvironmentVariable("SDD_SESSION");
        Environment.SetEnvironmentVariable("SDD_SESSION", null);
        try
        {
            var report = Run(Tool().Test("FR-001", Greets).Test("FR-002", TakesWords).Test("FR-003", "logs", Logs("1")));
            Assert.That(report.TestsFailed, Is.False, string.Join("\n", report.Outcomes));
            Assert.That(report.Coverage.Single(l => l.Item.StartsWith("FR-001")).Status, Is.EqualTo("passed"));
            Assert.That(report.Coverage.Single(l => l.Item.StartsWith("FR-003")).Status, Is.EqualTo("unproven"));
        }
        finally
        {
            Environment.SetEnvironmentVariable("SDD_SESSION", session);
        }
    }

    [Test]
    public void ANullVariableIsRemoved()
    {
        Environment.SetEnvironmentVariable("ROLE", "guest");
        try
        {
            var report = Run(Tool().Test("FR-001", "roles", ctx =>
            {
                ctx.Interface("greet").Use(new { name = "Ada" }).Expect("ERR-002");
                ctx.Interface("greet", environment: new Dictionary<string, string?> { ["ROLE"] = null })
                    .Use(new { name = "Ada" }).Expect("0");
            }));
            Assert.That(report.Outcome("roles"), Is.EqualTo(Outcome.Passed));
        }
        finally
        {
            Environment.SetEnvironmentVariable("ROLE", null);
        }
    }

    [Test]
    public void AFunctionIsNotAnInterface()
    {
        var report = Run(Calc.Bound().Test("FR-001", "add", ctx => ctx.Interface("add")));
        AssertFailed(report, "add", "contract `add` is a function: use Contract(\"add\")");
        Assert.Throws<InvalidOperationException>(() => _ = new Runner().Context);
    }

    /// <summary>A spec with the contract `go`; it is a function or an interface.</summary>
    private static Runner Goes(string contract, string requirements, string authz) => new Runner().WithIrJson(
        $$"""
        {"sdd_ir": 4, "specs": [{"source": "x", "spec": {"feature": "x", "title": "X",
         "requirements": {{requirements}}, "rules": {}, "states": {}, "errors": {}, "performance": {},
         "contracts": {"go": {{contract}} }, "security": {"authz": {{authz}}, "denied_error": null} } } ]}
        """);

    [Test]
    public void AFailureOfTheGuardIsNotADenial()
    {
        var runner = Goes(
            """{"kind": "cli", "mode": "exchange", "outcomes": ["0"], "roles": true, "raises": []}""",
            "{}", """{"guest": []}""");
        runner.Authorization("go", (_, ctx) => ctx.Interface("go").Receive(_ => { }).Use());
        AssertFailed(Run(runner), "x::go[as-guest]", "sdd uses the real one");
    }

    [Test]
    public void ARefusedCallThatChangesAFileFails()
    {
        var runner = Tool().Authorization("greet", (role, ctx) =>
        {
            ctx.Interface("greet", environment: new Dictionary<string, string?> { ["LOG"] = role }).Use(new { name = role });
            throw new SpecError("NOT_ALLOWED");
        });
        AssertFailed(Run(runner), "tool::greet[as-guest]", "undeclared created file `log/guest.txt`");
    }

    [Test]
    public void ASideEffectThatDoesNotHappenFails() => AssertFailed(
        Run(Tool().Test("FR-003", "logs", Logs(""))), "logs", "expected created file `log/*.txt`, none");
}
