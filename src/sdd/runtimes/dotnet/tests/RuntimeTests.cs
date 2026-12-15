// End-to-end tests of the runner on fixtures/calc.spec.yaml (read through `sdd export`,
// so the sdd CLI must be installed).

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
    public static long Add(long a, long b, Effects? events, string role)
    {
        if (role != "user")
        {
            throw new SpecError("FORBIDDEN");
        }
        if (a >= 1000 || b >= 1000)
        {
            throw new SpecError("TOO_BIG");
        }
        events?.Event("Added");
        return a + b;
    }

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

    public static Runner Base() => new Runner().Specs("tests/fixtures").Strict().PerfRuns(5);

    public static Runner WithRule(this Runner r) =>
        r.Rule("BR-001", row => new { sign = Sign(row.Get<long>("n")) });

    public static Runner WithDoor(this Runner r) => r.StateMachine("door", new DoorMachine(allowSame: false));

    public static Runner WithPerf(this Runner r) => r.Performance("add", () => () => Add(1, 2, null, "user"));

    public static Runner WithAuthz(this Runner r) =>
        r.Authorization("add", (role, effects) => Add(1, 2, effects, role));

    public static Runner WithTest(this Runner r) => r.Test("FR-001", "add_numbers", ctx =>
    {
        var sum = ctx.Contract("add").Call(new AddInput(1, 2), i => Add(i.A, i.B, ctx.Effects, "user"));
        Check(sum == 3, $"expected 3, got {sum}");
        ctx.Effects.Verify();
    });

    public static Runner WithOthers(this Runner r) => r
        .Test("FR-002", "tick", ctx =>
        {
            ctx.Effects.Call("clock", "read");
            ctx.Effects.Call("clock", "read");
            ctx.Effects.Event("Ticked");
            ctx.Effects.Event("Ticked");
        })
        .Test("FR-003", "describe", _ => Check(Add(1, 2, null, "user") == 3, "expected 3"));

    /// <summary>Everything bound except FR-001's test.</summary>
    public static Runner Bound() => Base().WithRule().WithDoor().WithPerf().WithAuthz().WithOthers();

    public static Runner Complete() => Bound().WithTest();
}

/// <summary>The NUnit integration on the complete calc bindings: every case passes, strict holds.</summary>
public class CalcSpecs : SpecFixture<CalcSpecs>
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
        Assert.That(report.Coverage, Has.Count.EqualTo(7));
        Assert.That(report.Coverage.All(l => l.Status == "passed"), string.Join("\n", report.Coverage));
        // 3 tests + 4 rows + 2 states + 1 performance + 2 authorization cells
        Assert.That(report.Outcomes, Has.Count.EqualTo(12));
    }

    [Test]
    public void CoverageReportIsPrinted()
    {
        var output = new StringWriter();
        Calc.Complete().Execute(output: output);
        Assert.That(output.ToString(), Does.Contain("calc: 7/7 spec items covered"));
    }

    [Test]
    public void WrongRuleOutputIsReported()
    {
        var runner = Calc.Base().WithDoor().WithPerf().WithAuthz().WithOthers().WithTest().Rule("BR-001", row =>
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
        var runner = Calc.Base().WithDoor().WithPerf().WithAuthz().WithOthers().WithTest()
            .Rule("BR-001", _ => new { sign = "positive" });
        var message = Failure(Run(runner), "calc::BR-001[4]");
        Assert.That(message, Does.Contain("expected ERR-001, but it returned"));
    }

    [Test]
    public void ForbiddenTransitionAcceptedFails()
    {
        var runner = Calc.Base().WithRule().WithPerf().WithAuthz().WithOthers().WithTest()
            .StateMachine("door", new DoorMachine(allowSame: true));
        var message = Failure(Run(runner), "calc::door[closed]");
        Assert.That(message, Does.Contain("closed -> closed is forbidden but was accepted"));
    }

    [Test]
    public void UndeclaredSideEffectFails()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
        {
            ctx.Effects.Event("Added");
            ctx.Effects.Event("Oops");
            ctx.Effects.Verify();
        });
        Assert.That(Failure(Run(runner), "add"), Does.Contain("undeclared event `Oops`"));
    }

    private const string AutoNote = "(checked after the test, which did not call Verify() or AssertNone())";

    [Test]
    public void EventAndCallCountsAreChecked()
    {
        var runner = Calc.Bound().WithTest().Test("FR-002", "tick3", ctx =>
        {
            ctx.Effects.Event("Ticked");
            ctx.Effects.Event("Ticked");
            ctx.Effects.Event("Ticked");
            ctx.Effects.Call("clock", "read");
            ctx.Effects.Verify();
        });
        Assert.That(Failure(Run(runner), "tick3"), Is.EqualTo(
            "side effects do not match FR-002:\n  - event `Ticked`: expected 2, emitted 3"));
    }

    [Test]
    public void AnEventDeclaredByNameIsExpectedOnce()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
        {
            ctx.Effects.Event("Added");
            ctx.Effects.Event("Added");
            ctx.Effects.Verify();
        });
        Assert.That(Failure(Run(runner), "add"), Does.EndWith("event `Added`: expected 1, emitted 2"));
    }

    [Test]
    public void TestWithoutVerifyPassesWhenEffectsMatch()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx => ctx.Effects.Event("Added"));
        var report = Run(runner);
        Assert.That(report.Outcome("add"), Is.EqualTo(Outcome.Passed));
        Assert.That(report.Outcome("tick"), Is.EqualTo(Outcome.Passed));
    }

    [Test]
    public void TestWithoutVerifyFailsWhenEffectsDoNotMatch()
    {
        var runner = Calc.Bound().Test(["FR-003", "FR-001", "FR-002"], "add", ctx =>
        {
            ctx.Effects.Event("Oops");
            ctx.Effects.Event("Added");
            ctx.Effects.Event("Added");
        });
        Assert.That(Failure(Run(runner), "add"), Is.EqualTo(
            $"side effects do not match FR-001 {AutoNote}:\n"
            + "  - event `Added`: expected 1, emitted 2\n"
            + "  - undeclared event `Oops`"));
    }

    [Test]
    public void AssertNoneReplacesTheAutomaticCheck()
    {
        var runner = Calc.Bound().Test("FR-001", "add", ctx =>
        {
            ctx.Effects.Event("Added");
            ctx.Effects.Clear();
            ctx.Effects.AssertNone();
        });
        Assert.That(Run(runner).Outcome("add"), Is.EqualTo(Outcome.Passed));
    }

    [Test]
    public void AFailingTestKeepsItsOwnFailure()
    {
        var runner = Calc.Bound().Test("FR-001", "add", _ => Calc.Check(false, "my own failure"));
        Assert.That(Failure(Run(runner), "add"), Is.EqualTo("my own failure"));
    }

    [Test]
    public void RequirementWithoutSideEffectsIsNotChecked()
    {
        var runner = Calc.Bound().WithTest().Test("FR-003", "noisy", ctx => ctx.Effects.Event("Anything"));
        Assert.That(Run(runner).Outcome("noisy"), Is.EqualTo(Outcome.Passed));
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
        {
            ctx.Contract("add").ExpectError("ERR-001", new AddInput(1, 1), _ => throw new CalcException("TOO_BIG"));
            ctx.Effects.AssertNone();
        });
        Assert.That(Run(runner).Outcome("add"), Is.EqualTo(Outcome.Passed));
    }

    [Test]
    public void ForbiddenRoleThatGetsThroughFails()
    {
        var runner = Calc.Base().WithRule().WithDoor().WithPerf().WithOthers().WithTest()
            .Authorization("add", (_, effects) => Calc.Add(1, 2, effects, "user"));
        Assert.That(Failure(Run(runner), "calc::add[as-guest]"), Does.Contain(
            "role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))"));
    }

    [Test]
    public void RefusedCallWithSideEffectsFails()
    {
        var runner = Calc.Base().WithRule().WithDoor().WithPerf().WithOthers().WithTest().Authorization("add", (role, effects) =>
        {
            effects.Event("Audit");
            Calc.Add(1, 2, null, role);
        });
        var message = Failure(Run(runner), "calc::add[as-guest]");
        Assert.That(message, Does.Contain("refused call had side effects"));
        Assert.That(message, Does.Contain("undeclared event `Audit`"));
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
        var report = Run(Calc.Base().WithRule().WithPerf().WithAuthz().WithOthers().WithTest());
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

public class EffectsTests
{
    private static Ir.SideEffects Expected()
    {
        var expected = new Ir.SideEffects
        {
            Events = [new Ir.EventEffect("OrderPlaced")],
            ExternalCalls = [new Ir.ExternalCall("inventory", "reserve", null)],
            CacheInvalidated = ["cart:{customer_id}"],
        };
        expected.Db["orders"] = 1;
        expected.Db["carts"] = "emptied";
        return expected;
    }

    [Test]
    public void MatchingEffectsHaveNoProblems()
    {
        var effects = new Effects();
        effects.Db("orders", 1);
        effects.Db("carts", "emptied");
        effects.Event("OrderPlaced");
        effects.Call("inventory", "reserve");
        effects.Call("inventory", "reserve");
        effects.CacheInvalidated("cart:42");
        Assert.That(Effects.Compare(Expected(), effects.Recorded), Is.Empty);
    }

    [Test]
    public void MissingWrongAndUndeclaredEffectsAreReported()
    {
        var effects = new Effects();
        effects.Db("orders", 2);
        effects.Db("audit", 1);
        effects.Call("mailer", "send");
        effects.CacheInvalidated("cart:1");
        effects.CacheInvalidated("session:1");
        var problems = Effects.Compare(Expected(), effects.Recorded);
        foreach (var wanted in new[]
                 {
                     "`orders`: expected +1 rows, recorded +2",
                     "expected a change to `carts` (emptied), none recorded",
                     "undeclared change to `audit`: 1",
                     "expected event `OrderPlaced`, not emitted",
                     "expected external call `inventory.reserve`, not made",
                     "undeclared external call `mailer.send`",
                     "undeclared cache invalidation `session:1`",
                 })
        {
            Assert.That(problems, Does.Contain(wanted));
        }
    }

    [Test]
    public void CountMismatchesAreReported()
    {
        var expected = new Ir.SideEffects
        {
            Events = [new Ir.EventEffect("Shipped", 2), new Ir.EventEffect("Seen", null)],
            ExternalCalls = [new Ir.ExternalCall("mailer", "send", 1), new Ir.ExternalCall("audit", "log", 3)],
        };
        var effects = new Effects();
        foreach (var _ in Enumerable.Range(0, 3))
        {
            effects.Event("Shipped");
            effects.Event("Seen");
        }
        effects.Call("mailer", "send");
        effects.Call("mailer", "send");
        Assert.That(Effects.Compare(expected, effects.Recorded), Is.EqualTo(new[]
        {
            "event `Shipped`: expected 2, emitted 3",
            "expected external call `audit.log`, not made",
            "external call `mailer.send`: expected 1, made 2",
        }));
    }

    [Test]
    public void VerifyAndAssertNoneMarkTheRecorderVerified()
    {
        var effects = new Effects();
        Assert.That(effects.Verified, Is.False);
        effects.Event("Seen");
        Assert.Throws<SddFailure>(effects.AssertNone);
        Assert.That(effects.Verified, Is.True);
        effects.Clear();
        Assert.That(effects.Verified, Is.True);
        var other = new Effects();
        Assert.Throws<SddFailure>(() => other.Verify());
        Assert.That(other.Verified, Is.True);
    }

    [Test]
    public void ClearAndAssertNone()
    {
        var effects = new Effects();
        effects.Event("Seen");
        Assert.That(effects.IsEmpty, Is.False);
        Assert.Throws<SddFailure>(effects.AssertNone);
        effects.Clear();
        Assert.DoesNotThrow(effects.AssertNone);
    }

    [Test]
    public void VerifyNeedsASpec()
    {
        var error = Assert.Throws<SddFailure>(() => new Effects().Verify());
        Assert.That(error!.Message, Does.Contain("Verify() needs a requirement"));
    }
}
