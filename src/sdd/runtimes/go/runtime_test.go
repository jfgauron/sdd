package sdd_test

// End-to-end tests of the runner on testdata/calc.spec.yaml (read through `sdd export`,
// so the sdd CLI must be installed).

import (
	"errors"
	"io"
	"strconv"
	"strings"
	"testing"

	"sdd.local/sdd"
)

type addInput struct {
	A int `json:"a"`
	B int `json:"b"`
}

func add(a, b int, effects *sdd.Effects, role string) (int, error) {
	if role != "user" {
		return 0, errors.New("FORBIDDEN")
	}
	if a >= 1000 || b >= 1000 {
		return 0, errors.New("TOO_BIG")
	}
	if effects != nil {
		effects.Event("Added")
	}
	return a + b, nil
}

func sign(n int) (string, error) {
	switch {
	case n >= 1000:
		return "", errors.New("TOO_BIG")
	case n < 0:
		return "negative", nil
	case n == 0:
		return "zero", nil
	}
	return "positive", nil
}

type door struct{ state string }

func doorMachine(allowSame bool) sdd.StateMachine {
	return sdd.Machine[*door]{
		StartFn: func(state string) *door { return &door{state} },
		ApplyFn: func(d *door, target string) error {
			if d.state == target && !allowSame {
				return errors.New("already there")
			}
			d.state = target
			return nil
		},
		StateFn: func(d *door) string { return d.state },
	}
}

func base() *sdd.Runner { return sdd.New().Specs("testdata").Strict(true).PerfRuns(5) }

func withRule(r *sdd.Runner) *sdd.Runner {
	return r.Rule("BR-001", func(row *sdd.Row) (any, error) {
		s, err := sign(row.Int("n"))
		return map[string]any{"sign": s}, err
	})
}

func withDoor(r *sdd.Runner) *sdd.Runner { return r.StateMachine("door", doorMachine(false)) }

func withPerf(r *sdd.Runner) *sdd.Runner {
	return r.Performance("add", func() func() {
		return func() { _, _ = add(1, 2, nil, "user") }
	})
}

func withAuthz(r *sdd.Runner) *sdd.Runner {
	return r.Authorization("add", func(role string, effects *sdd.Effects) error {
		_, err := add(1, 2, effects, role)
		return err
	})
}

func withTest(r *sdd.Runner) *sdd.Runner {
	return r.Test("FR-001", "add_numbers", func(ctx *sdd.Context) error {
		sum, err := sdd.Call(ctx.Contract("add"), addInput{1, 2}, func(i addInput) (int, error) {
			return add(i.A, i.B, ctx.Effects(), "user")
		})
		if err != nil {
			return err
		}
		if sum != 3 {
			return errors.New("wrong sum")
		}
		return ctx.Effects().Verify()
	})
}

func complete() *sdd.Runner { return withTest(withAuthz(withPerf(withDoor(withRule(base()))))) }

func run(t *testing.T, r *sdd.Runner) *sdd.Report {
	t.Helper()
	report, err := r.Execute(sdd.Options{Output: io.Discard})
	if err != nil {
		t.Fatalf("runner configuration is invalid: %v", err)
	}
	return report
}

func failure(t *testing.T, report *sdd.Report, test string) string {
	t.Helper()
	outcome, ok := report.Outcome(test)
	if !ok || outcome.Status != sdd.Failed {
		t.Fatalf("expected %s to fail, got %+v (%v)", test, outcome, ok)
	}
	return outcome.Message
}

func mustContain(t *testing.T, message, wanted string) {
	t.Helper()
	if !strings.Contains(message, wanted) {
		t.Errorf("%q not in:\n%s", wanted, message)
	}
}

func TestEverythingPassesAndIsCovered(t *testing.T) {
	report := run(t, complete())
	if report.TestsFailed || report.StrictFailed {
		t.Fatalf("%+v", report.Outcomes)
	}
	if len(report.Coverage) != 5 {
		t.Fatalf("coverage: %+v", report.Coverage)
	}
	for _, line := range report.Coverage {
		if line.Status != sdd.Passed {
			t.Errorf("not covered: %+v", line)
		}
	}
	// 1 test + 4 rows + 2 states + 1 performance + 2 authorization cells
	if len(report.Outcomes) != 10 {
		t.Fatalf("outcomes: %+v", report.Outcomes)
	}
}

func TestRunWithTheTestingPackage(t *testing.T) {
	report := complete().Run(t)
	if report.TestsFailed || report.StrictFailed {
		t.Fatalf("%+v", report.Outcomes)
	}
	if _, ok := report.Outcome("calc::BR-001[1]"); !ok {
		t.Fatalf("outcomes: %+v", report.Outcomes)
	}
}

func TestWrongRuleOutputIsReported(t *testing.T) {
	r := withTest(withAuthz(withPerf(withDoor(base())))).Rule("BR-001", func(row *sdd.Row) (any, error) {
		n := row.Int("n")
		s, err := sign(n)
		if n == 0 {
			s = "positive"
		}
		return map[string]any{"sign": s}, err
	})
	message := failure(t, run(t, r), "calc::BR-001[2]")
	mustContain(t, message, "BR-001 row 2 (n=0)")
	mustContain(t, message, `sign: expected "zero", got "positive"`)
}

func TestRuleRowExpectingAnError(t *testing.T) {
	r := withTest(withAuthz(withPerf(withDoor(base())))).Rule("BR-001", func(*sdd.Row) (any, error) {
		return map[string]any{"sign": "positive"}, nil
	})
	mustContain(t, failure(t, run(t, r), "calc::BR-001[4]"), "expected ERR-001, but it returned")
}

func TestForbiddenTransitionAcceptedFails(t *testing.T) {
	r := withTest(withAuthz(withPerf(withRule(base())))).StateMachine("door", doorMachine(true))
	mustContain(t, failure(t, run(t, r), "calc::door[closed]"), "closed -> closed is forbidden but was accepted")
}

func TestUndeclaredSideEffectFails(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		ctx.Effects().Event("Added")
		ctx.Effects().Event("Oops")
		return ctx.Effects().Verify()
	})
	mustContain(t, failure(t, run(t, r), "add"), "undeclared event `Oops`")
}

func TestContractInputIsValidated(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		input := map[string]any{"a": 1, "b": "2"}
		_, err := sdd.Call(ctx.Contract("add"), input, func(map[string]any) (int, error) { return 3, nil })
		return err
	})
	message := failure(t, run(t, r), "add")
	mustContain(t, message, "add input violates its schema")
	mustContain(t, message, "b:")
}

func TestContractOutputIsValidated(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		_, err := sdd.Call(ctx.Contract("add"), addInput{1, 2}, func(addInput) (string, error) { return "3", nil })
		return err
	})
	mustContain(t, failure(t, run(t, r), "add"), "add output violates its schema")
}

func TestUndeclaredErrorFails(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		_, err := sdd.Call(ctx.Contract("add"), addInput{1, 2}, func(addInput) (int, error) {
			return 0, errors.New("UNUSED")
		})
		return err
	})
	mustContain(t, failure(t, run(t, r), "add"), "which the contract does not declare in raises")
}

func TestExpectedErrorHelper(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		guard := ctx.Contract("add")
		call := func(i addInput) (int, error) { return add(i.A, i.B, nil, "user") }
		if err := sdd.ExpectError(guard, "ERR-001", addInput{1000, 1}, call); err != nil {
			return err
		}
		return sdd.ExpectError(guard, "ERR-001", addInput{1, 1}, call)
	})
	mustContain(t, failure(t, run(t, r), "add"), "expected ERR-001 (TOO_BIG), but `add` succeeded")
}

func TestPanicsFailTheTest(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(*sdd.Context) error {
		panic("boom")
	})
	mustContain(t, failure(t, run(t, r), "add"), "panicked: boom")
}

func TestForbiddenRoleThatGetsThroughFails(t *testing.T) {
	r := withTest(withPerf(withDoor(withRule(base())))).Authorization("add", func(_ string, effects *sdd.Effects) error {
		_, err := add(1, 2, effects, "user")
		return err
	})
	mustContain(t, failure(t, run(t, r), "calc::add[as-guest]"),
		"role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))")
}

func TestRefusedCallWithSideEffectsFails(t *testing.T) {
	r := withTest(withPerf(withDoor(withRule(base())))).Authorization("add", func(role string, effects *sdd.Effects) error {
		effects.Event("Audit")
		_, err := add(1, 2, nil, role)
		return err
	})
	message := failure(t, run(t, r), "calc::add[as-guest]")
	mustContain(t, message, "refused call had side effects")
	mustContain(t, message, "undeclared event `Audit`")
}

func TestUnknownTestIDIsAConfigurationError(t *testing.T) {
	_, err := base().Test("FR-042", "nope", func(*sdd.Context) error { return nil }).Execute(sdd.Options{Output: io.Discard})
	if err == nil {
		t.Fatal("expected a configuration error")
	}
	mustContain(t, err.Error(), "unknown spec item 'FR-042'")
}

func TestBindingForUnknownRuleIsAConfigurationError(t *testing.T) {
	_, err := base().Rule("BR-009", func(*sdd.Row) (any, error) { return nil, nil }).Execute(sdd.Options{Output: io.Discard})
	if err == nil {
		t.Fatal("expected a configuration error")
	}
	mustContain(t, err.Error(), `.Rule("BR-009")`)
}

func TestMissingRequirementTestFailsStrictMode(t *testing.T) {
	report := run(t, withAuthz(withPerf(withDoor(withRule(base())))))
	if report.TestsFailed || !report.StrictFailed {
		t.Fatalf("tests failed %v, strict failed %v", report.TestsFailed, report.StrictFailed)
	}
	for _, line := range report.Coverage {
		if strings.HasPrefix(line.Item, "FR-001") && line.Status != sdd.Missing {
			t.Fatalf("%+v", line)
		}
	}
}

func TestStrictModeIsNotEnforcedOnFilteredRuns(t *testing.T) {
	var out strings.Builder
	report, err := withAuthz(withPerf(withDoor(withRule(base())))).Execute(sdd.Options{Filter: "BR-001", Output: &out})
	if err != nil {
		t.Fatal(err)
	}
	if report.StrictFailed {
		t.Fatal("strict mode was enforced on a filtered run")
	}
	mustContain(t, out.String(), "strict not enforced: tests were filtered")
}

func TestMissingBindingIsSkippedAndReported(t *testing.T) {
	var out strings.Builder
	report, err := withTest(withAuthz(withPerf(withRule(base())))).Execute(sdd.Options{Output: &out})
	if err != nil {
		t.Fatal(err)
	}
	if o, _ := report.Outcome("calc::door[open]"); o.Status != sdd.Skipped {
		t.Fatalf("got %+v", o)
	}
	var line sdd.CoverageLine
	for _, l := range report.Coverage {
		if l.Item == "state machine `door`" {
			line = l
		}
	}
	if line.Status != sdd.Skipped {
		t.Fatalf("%+v", line)
	}
	mustContain(t, line.Detail, `.StateMachine("door", ...)`)
	if !report.StrictFailed {
		t.Fatal("strict mode should fail")
	}
	mustContain(t, out.String(), "calc: 4/5 spec items covered")
}

func TestPlainEventEntryMeansExactlyOnce(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		ctx.Effects().Event("Added")
		ctx.Effects().Event("Added")
		return ctx.Effects().Verify()
	})
	message := failure(t, run(t, r), "add")
	mustContain(t, message, "side effects do not match FR-001:\n  - event `Added`: expected 1, emitted 2")
}

const autoNote = "(checked after the test, which did not call Verify() or AssertNone())"

func TestUnverifiedTestPassesWhenEffectsMatch(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		_, err := add(1, 2, ctx.Effects(), "user")
		return err
	})
	report := run(t, r)
	if o, _ := report.Outcome("add"); o.Status != sdd.Passed {
		t.Fatalf("got %+v", o)
	}
}

func TestUnverifiedTestFailsWhenEffectsDoNotMatch(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		ctx.Effects().Event("Oops")
		return nil
	})
	message := failure(t, run(t, r), "add")
	if want := "side effects do not match FR-001 " + autoNote + ":\n" +
		"  - expected event `Added`, not emitted\n" +
		"  - undeclared event `Oops`"; message != want {
		t.Fatalf("got:\n%s\nwant:\n%s", message, want)
	}
}

func TestAssertNoneReplacesTheAutomaticCheck(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		return ctx.Effects().AssertNone()
	})
	if o, _ := run(t, r).Outcome("add"); o.Status != sdd.Passed {
		t.Fatalf("got %+v", o)
	}
}

func TestFailingTestKeepsItsOwnMessage(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		ctx.Effects().Event("Oops")
		return errors.New("wrong sum")
	})
	if message := failure(t, run(t, r), "add"); message != "wrong sum" {
		t.Fatalf("got %q", message)
	}
}

// irDoc is an exported spec document with one requirement without side_effects, one
// counting an event "any" times, and a contract.
func irDoc(version int) []byte {
	return []byte(`{"sdd_ir": ` + strconv.Itoa(version) + `, "specs": [{"source": "x.spec.yaml", "spec": {
		"feature": "x", "title": "X",
		"requirements": {
			"FR-001": {"title": "Free", "side_effects": null},
			"FR-002": {"title": "Ticks", "side_effects": {"db": {}, "events": [{"name": "Tick", "count": null}],
				"external_calls": [], "cache_set": [], "cache_invalidated": []}}
		},
		"contracts": {"op": {"input": {}, "output": {}, "raises": []}},
		"rules": {}, "states": {}, "errors": {}, "security": {"authz": {}, "denied_error": null},
		"performance": {}
	}}]}`)
}

func fromIR(t *testing.T, version int) *sdd.Runner {
	t.Helper()
	r, err := sdd.New().WithIRJSON(irDoc(version))
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestRequirementWithoutSideEffectsIsNotCheckedAutomatically(t *testing.T) {
	r := fromIR(t, 2).
		Test("FR-001", "free", func(ctx *sdd.Context) error {
			ctx.Effects().Event("Anything")
			return nil
		}).
		TestFor([]string{"op", "FR-001", "FR-002"}, "ticks", func(ctx *sdd.Context) error {
			ctx.Effects().Event("Tick")
			ctx.Effects().Event("Tick")
			return nil
		}).
		Test("FR-002", "no ticks", func(ctx *sdd.Context) error { return nil })
	report := run(t, r)
	for _, name := range []string{"free", "ticks"} {
		if o, _ := report.Outcome(name); o.Status != sdd.Passed {
			t.Errorf("%s: got %+v", name, o)
		}
	}
	mustContain(t, failure(t, report, "no ticks"),
		"side effects do not match FR-002 "+autoNote+":\n  - expected event `Tick`, not emitted")
}

func TestIRVersion1IsRejected(t *testing.T) {
	_, err := fromIR(t, 1).Execute(sdd.Options{Output: io.Discard})
	if err == nil {
		t.Fatal("expected an error")
	}
	mustContain(t, err.Error(), "spec document version 1 is not supported (expected 2)")
}
