// End-to-end tests of the runner on fixtures/calc.spec.yaml (read through `sdd export`,
// so the sdd CLI must be installed). Run them with `sdd test -- dotnet test tests`.

using NUnit.Framework;

namespace Sdd.Tests;

public record AddInput(long A, long B);

public class Door(string state)
{
    public string State { get; set; } = state;
}

public class DoorMachine(bool allowSame) : IStateMachine<Door>
{
    public Door Start(string state) => new(state);

    public void Apply(Door door, string target)
    {
        if (door.State == target && !allowSame)
        {
            throw new InvalidOperationException("already there");
        }
        door.State = target;
    }

    public string StateOf(Door door) => door.State;
}

public static class Calc
{
    /// <summary>Writes added.log in the directory, if there is one.</summary>
    public static long Add(long a, long b, string? directory, string role)
    {
        if (role != "user")
        {
            throw new SpecError("FORBIDDEN");
        }
        if (a >= 1000 || b >= 1000)
        {
            throw new SpecError("TOO_BIG");
        }
        if (directory is not null)
        {
            Write(directory, "added.log");
        }
        return a + b;
    }

    public static void Write(string directory, string name) => File.WriteAllText(Path.Combine(directory, name), "x");

    public static string Sign(long n) => n switch
    {
        >= 1000 => throw new SpecError("TOO_BIG"),
        < 0 => "negative",
        0 => "zero",
        _ => "positive",
    };

    /// <summary>Inner tests fail with exceptions, not NUnit assertions (those would fail the outer test).</summary>
    public static void Check(bool condition, string message)
    {
        if (!condition)
        {
            throw new SddFailure(message);
        }
    }

    public static Runner Base() => new Runner().Specs("tests/fixtures/calc.spec.yaml").Strict().PerfRuns(5);

    public static Runner WithRule(this Runner r) =>
        r.Rule("BR-001", row => new { sign = Sign(row.Get<long>("n")) });

    public static Runner WithDoor(this Runner r) => r.StateMachine("door", new DoorMachine(allowSame: false));

    public static Runner WithPerf(this Runner r) => r.Performance("add", () => () => Add(1, 2, null, "user"));

    /// <summary>Calls f through the contract `add`, in a new directory.</summary>
    public static long AddAs(SpecContext ctx, Func<string, long> f)
    {
        var directory = Directory.CreateTempSubdirectory("sdd").FullName;
        try
        {
            return ctx.Contract("add", directory).Call(new AddInput(1, 2), _ => f(directory));
        }
        finally
        {
            Directory.Delete(directory, recursive: true);
        }
    }

    public static Runner WithAuthz(this Runner r) =>
        r.Authorization("add", (role, ctx) => AddAs(ctx, directory => Add(1, 2, directory, role)));

    public static void Adds(SpecContext ctx)
    {
        var sum = AddAs(ctx, directory => Add(1, 2, directory, "user"));
        Check(sum == 3, $"expected 3, got {sum}");
    }

    public static Runner WithTest(this Runner r) => r.Test("FR-001", "add_numbers", Adds);

    /// <summary>Everything bound except FR-001's test.</summary>
    public static Runner Bound() => Base().WithRule().WithDoor().WithPerf().WithAuthz();

    public static Runner Complete() => Bound().WithTest();
}

/// <summary>The NUnit integration on the complete calc bindings: every case passes, strict holds.</summary>
public class CalcSpecs : SpecFixture<CalcSpecs>
{
    protected override Runner Configure(Runner runner) => Calc.Complete();
}

/// <summary>
/// The same with NUnit's parallel tests. sdd sees the functions apart, also from rules that write files
/// at the same time, and `sdd::coverage` comes last.
/// </summary>
[Parallelizable(ParallelScope.All)]
public class ParallelSpecs : SpecFixture<ParallelSpecs>
{
    private static volatile bool _slowEnded;

    [TearDown]
    public void CoverageComesLast()
    {
        if (TestContext.CurrentContext.Test.Name == "sdd::coverage")
        {
            Assert.That(_slowEnded, Is.True);
        }
    }

    protected override Runner Configure(Runner runner)
    {
        runner = Calc.Base().WithDoor().WithPerf().WithAuthz().WithTest().Rule("BR-001", row =>
        {
            var directory = Directory.CreateTempSubdirectory("sdd").FullName;
            Calc.Write(directory, "rule");
            Thread.Sleep(5);
            Directory.Delete(directory, recursive: true);
            return new { sign = Calc.Sign(row.Get<long>("n")) };
        });
        for (var n = 0; n < 40; n++)
        {
            runner.Test("FR-001", $"parallel_{n}", Calc.Adds);
        }
        return runner
            .Test("BR-001", "slow", _ =>
            {
                Thread.Sleep(500);
                _slowEnded = true;
            });
    }
}

/// <summary>
/// Tests that do not use functions run at the same time. These wait for each other, so no other fixture
/// runs beside them: its functions, which run alone, could keep every thread of NUnit.
/// </summary>
[Parallelizable(ParallelScope.Children)]
public class TestsThatMeet : SpecFixture<TestsThatMeet>
{
    private static readonly Barrier Together = new(2);

    protected override Runner Configure(Runner runner) => Calc.Base().Strict(false)
        .Test("BR-001", "together_1", Meet)
        .Test("BR-001", "together_2", Meet);

    private static void Meet(SpecContext ctx) =>
        Calc.Check(Together.SignalAndWait(TimeSpan.FromSeconds(30)), "the other test did not run at the same time");
}

/// <summary>Another fixture beside it, whose tests have the same names.</summary>
[Parallelizable(ParallelScope.All)]
public class OtherParallelSpecs : SpecFixture<OtherParallelSpecs>
{
    protected override Runner Configure(Runner runner) => Calc.Complete();
}

public class RuntimeTests
{
    private static Report Run(Runner runner) => runner.Execute(output: TextWriter.Null);

    private static string Failure(Report report, string test)
    {
        var outcome = report.Outcome(test);
        Assert.That(outcome?.Kind, Is.EqualTo(OutcomeKind.Failed), $"expected {test} to fail, got {outcome}");
        return outcome!.Message;
    }

    [Test]
    public void EverythingPassesAndIsCovered()
    {
        var report = Run(Calc.Complete());
        Assert.That(report.TestsFailed, Is.False, string.Join("\n", report.Outcomes));
        Assert.That(report.StrictFailed, Is.False);
        Assert.That(report.Coverage, Has.Count.EqualTo(5));
        Assert.That(report.Coverage.All(l => l.Status == "passed"), string.Join("\n", report.Coverage));
        // 1 test + 4 rows + 2 states + 1 performance + 2 authorization cells
        Assert.That(report.Outcomes, Has.Count.EqualTo(10));
    }

    [Test]
    public void CoverageReportIsPrinted()
    {
        var output = new StringWriter();
        Calc.Complete().Execute(output: output);
        Assert.That(output.ToString(), Does.Contain("calc: 5/5 spec items covered"));
    }

    [Test]
    public void WrongRuleOutputIsReported()
    {
        var runner = Calc.Base().WithDoor().WithPerf().WithAuthz().WithTest().Rule("BR-001", row =>
        {
            var n = row.Get<long>("n");
            return new { sign = n == 0 ? "positive" : Calc.Sign(n) };
        });
        var message = Failure(Run(runner), "calc::BR-001[2]");
        Assert.That(message, Does.Contain("BR-001 row 2 (n=0)"));
        Assert.That(message, Does.Contain("sign: expected \"zero\", got \"positive\""));
    }

    [Test]
    public void RuleRowExpectingAnError()
    {
        var runner = Calc.Base().WithDoor().WithPerf().WithAuthz().WithTest()
            .Rule("BR-001", _ => new { sign = "positive" });
        var message = Failure(Run(runner), "calc::BR-001[4]");
        Assert.That(message, Does.Contain("expected ERR-001, but it returned"));
    }

    [Test]
    public void ForbiddenTransitionAcceptedFails()
    {
        var runner = Calc.Base().WithRule().WithPerf().WithAuthz().WithTest()
            .StateMachine("door", new DoorMachine(allowSame: true));
        var message = Failure(Run(runner), "calc::door[closed]");
        Assert.That(message, Does.Contain("closed -> closed is forbidden but was accepted"));
    }

    [Test]
    public void UndeclaredSideEffectFails()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx => Calc.AddAs(ctx, directory =>
        {
            Calc.Write(directory, "oops");
            return Calc.Add(1, 2, directory, "user");
        }));
        Assert.That(Failure(Run(runner), "add"), Is.EqualTo(
            "side effects do not match FR-001:\n  - undeclared created file `oops`"));
    }

    [Test]
    public void ASideEffectThatDoesNotHappenFails()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx => Calc.AddAs(ctx, _ => 3));
        Assert.That(Failure(Run(runner), "add"), Does.Contain("expected created file `added.log`, none"));
    }

    [Test]
    public void ATestThatEndsWithAssertPassIsCheckedToo()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
        {
            Calc.AddAs(ctx, _ => 3);
            throw new SuccessException("passed");
        });
        Assert.That(Failure(Run(runner), "add"), Does.Contain("expected created file `added.log`, none"));
    }

    [Test]
    public void WithoutASessionSideEffectsAreUnproven()
    {
        var session = Environment.GetEnvironmentVariable("SDD_SESSION");
        Environment.SetEnvironmentVariable("SDD_SESSION", null);
        try
        {
            var report = Run(Calc.Complete());
            Assert.That(report.TestsFailed, Is.False);
            Assert.That(report.StrictFailed, Is.True);
            Assert.That(report.Coverage[0].Status, Is.EqualTo("unproven"));
            Assert.That(report.Coverage[0].Detail, Does.Contain("`sdd test`"));
        }
        finally
        {
            Environment.SetEnvironmentVariable("SDD_SESSION", session);
        }
    }

    [Test]
    public void AFailingTestKeepsItsOwnMessage()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
        {
            Calc.AddAs(ctx, _ => 3);
            Calc.Check(false, "my own failure");
        });
        Assert.That(Failure(Run(runner), "add"), Is.EqualTo("my own failure"));
    }

    [Test]
    public void AFunctionThatThrowsIsSeenToo()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
        {
            try
            {
                Calc.AddAs(ctx, directory =>
                {
                    Calc.Write(directory, "half");
                    throw new SpecError("TOO_BIG");
                });
            }
            catch (SpecError)
            {
            }
        });
        Assert.That(Failure(Run(runner), "add"), Does.Contain("created file `half`"));
    }

    [Test]
    public void ContractInputIsValidated()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
            ctx.Contract("add").Call(new { a = 1, b = "2" }, _ => 3));
        var message = Failure(Run(runner), "add");
        Assert.That(message, Does.Contain("add input violates its schema"));
        Assert.That(message, Does.Contain("b:"));
    }

    [Test]
    public void ContractOutputIsValidated()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
            ctx.Contract("add").Call(new AddInput(1, 2), _ => "3"));
        Assert.That(Failure(Run(runner), "add"), Does.Contain("add output violates its schema"));
    }

    [Test]
    public void UndeclaredErrorFails()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
            ctx.Contract("add").Call<AddInput, long>(new AddInput(1, 2), _ => throw new SpecError("UNUSED")));
        Assert.That(Failure(Run(runner), "add"), Does.Contain("which the contract does not declare in raises"));
    }

    [Test]
    public void ExpectedErrorHelper()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
        {
            var guard = ctx.Contract("add");
            guard.ExpectError("ERR-001", new AddInput(1000, 1), i => Calc.Add(i.A, i.B, null, "user"));
            guard.ExpectError("ERR-001", new AddInput(1, 1), i => Calc.Add(i.A, i.B, null, "user"));
        });
        Assert.That(Failure(Run(runner), "add"), Does.Contain("expected ERR-001 (TOO_BIG), but `add` succeeded"));
    }

    [Test]
    public void ErrorsAreMatchedByACodeProperty()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
            ctx.Contract("add").ExpectError("ERR-001", new AddInput(1, 1), _ => throw new CalcException("TOO_BIG")));
        Assert.That(Run(runner).Outcome("add"), Is.EqualTo(Outcome.Passed));
    }

    [Test]
    public void ForbiddenRoleThatGetsThroughFails()
    {
        var runner = Calc.Base().WithRule().WithDoor().WithPerf().WithTest()
            .Authorization("add", (_, ctx) => Calc.Adds(ctx));
        Assert.That(Failure(Run(runner), "calc::add[as-guest]"), Does.Contain(
            "role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))"));
    }

    [Test]
    public void RefusedCallWithSideEffectsFails()
    {
        var runner = Calc.Base().WithRule().WithDoor().WithPerf().WithTest().Authorization("add", (role, ctx) =>
            Calc.AddAs(ctx, directory =>
            {
                Calc.Write(directory, "audit");
                return Calc.Add(1, 2, directory, role);
            }));
        var message = Failure(Run(runner), "calc::add[as-guest]");
        Assert.That(message, Does.Contain("refused call had side effects"));
        Assert.That(message, Does.Contain("undeclared created file `audit`"));
    }

    [Test]
    public void RefusedCallThatNobodySawFails()
    {
        var runner = Calc.Base().WithRule().WithDoor().WithPerf().WithTest()
            .Authorization("add", (role, _) => Calc.Add(1, 2, null, role));
        Assert.That(Failure(Run(runner), "calc::add[as-guest]"), Does.Contain(
            "nobody saw what the refused call of `add` did"));
    }

    [Test]
    public void UnknownTestIdIsAConfigurationError()
    {
        var error = Assert.Throws<SddConfigurationException>(() => Run(Calc.Base().Test("FR-042", "nope", _ => { })));
        Assert.That(error!.Message, Does.Contain("unknown spec item 'FR-042'"));
    }

    [Test]
    public void BindingForUnknownRuleIsAConfigurationError()
    {
        var error = Assert.Throws<SddConfigurationException>(() => Run(Calc.Base().Rule("BR-009", _ => new { })));
        Assert.That(error!.Message, Does.Contain(".Rule(\"BR-009\")"));
    }

    [Test]
    public void UnsupportedIrVersionIsAConfigurationError()
    {
        var error = Assert.Throws<SddConfigurationException>(() =>
            Run(new Runner().WithIrJson("{\"sdd_ir\": 99, \"specs\": []}")));
        Assert.That(error!.Message, Does.Contain("version 99 is not supported"));
    }

    [Test]
    public void IrVersion1IsAConfigurationError()
    {
        var error = Assert.Throws<SddConfigurationException>(() =>
            Run(new Runner().WithIrJson("{\"sdd_ir\": 1, \"specs\": []}")));
        Assert.That(error!.Message, Does.Contain("version 1 is not supported"));
    }

    [Test]
    public void MissingRequirementTestFailsStrictMode()
    {
        var report = Run(Calc.Bound());
        Assert.That(report.TestsFailed, Is.False);
        Assert.That(report.StrictFailed, Is.True);
        var line = report.Coverage.Single(l => l.Item.StartsWith("FR-001"));
        Assert.That(line.Status, Is.EqualTo("missing"));
        Assert.That(line.Detail, Does.Contain(".Test(\"FR-001\", ...)"));
    }

    [Test]
    public void StrictModeIsNotEnforcedOnFilteredRuns()
    {
        var output = new StringWriter();
        var report = Calc.Bound()
            .Execute(name => name.Contains("BR-001"), output);
        Assert.That(report.StrictFailed, Is.False);
        Assert.That(output.ToString(), Does.Contain("strict not enforced: tests were filtered"));
    }

    [Test]
    public void MissingBindingIsSkippedAndReported()
    {
        var report = Run(Calc.Base().WithRule().WithPerf().WithAuthz().WithTest());
        Assert.That(report.Outcome("calc::door[open]")?.Kind, Is.EqualTo(OutcomeKind.Skipped));
        var line = report.Coverage.Single(l => l.Item == "state machine `door`");
        Assert.That(line.Status, Is.EqualTo("skipped"));
        Assert.That(line.Detail, Does.Contain(".StateMachine(\"door\", ...)"));
        Assert.That(report.StrictFailed, Is.True);
    }
}

public class CalcException(string code) : Exception($"calc failed: {code}")
{
    public string Code { get; } = code;
}
