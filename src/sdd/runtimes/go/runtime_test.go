package sdd_test

// End-to-end tests of the runner on testdata/calc.spec.yaml (read through `sdd export`,
// so the sdd CLI must be installed). Run them with `sdd test -- go test ./...`.

import (
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"sdd.local/sdd"
)

type addInput struct {
	A int `json:"a"`
	B int `json:"b"`
}

// add writes added.log in directory, if there is one.
func add(a, b int, directory, role string) (int, error) {
	if role != "user" {
		return 0, errors.New("FORBIDDEN")
	}
	if a >= 1000 || b >= 1000 {
		return 0, errors.New("TOO_BIG")
	}
	if directory != "" {
		write(directory, "added.log")
	}
	return a + b, nil
}

func write(directory, name string) {
	if err := os.WriteFile(filepath.Join(directory, name), []byte("x"), 0o600); err != nil {
		panic(err)
	}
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

func base() *sdd.Runner { return sdd.New().Specs("testdata/calc.spec.yaml").Strict(true).PerfRuns(5) }

func withRule(r *sdd.Runner) *sdd.Runner {
	return r.Rule("BR-001", func(row *sdd.Row) (any, error) {
		s, err := sign(row.Int("n"))
		return map[string]any{"sign": s}, err
	})
}

func withDoor(r *sdd.Runner) *sdd.Runner { return r.StateMachine("door", doorMachine(false)) }

func withPerf(r *sdd.Runner) *sdd.Runner {
	return r.Performance("add", func() func() {
		return func() { _, _ = add(1, 2, "", "user") }
	})
}

// addAs calls add through its contract, in a new directory.
func addAs(ctx *sdd.Context, input any, f func(directory string) (int, error)) (int, error) {
	directory, err := os.MkdirTemp("", "sdd")
	if err != nil {
		return 0, err
	}
	defer os.RemoveAll(directory)
	return sdd.Call(ctx.Contract("add").In(directory), input, func(any) (int, error) { return f(directory) })
}

func withAuthz(r *sdd.Runner) *sdd.Runner {
	return r.Authorization("add", func(role string, ctx *sdd.Context) error {
		_, err := addAs(ctx, addInput{1, 2}, func(directory string) (int, error) {
			return add(1, 2, directory, role)
		})
		return err
	})
}

func adds(ctx *sdd.Context) error {
	sum, err := addAs(ctx, addInput{1, 2}, func(directory string) (int, error) {
		return add(1, 2, directory, "user")
	})
	if err == nil && sum != 3 {
		return errors.New("wrong sum")
	}
	return err
}

func withTest(r *sdd.Runner) *sdd.Runner { return r.Test("FR-001", "add_numbers", adds) }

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
		_, err := addAs(ctx, addInput{1, 2}, func(directory string) (int, error) {
			write(directory, "oops")
			return add(1, 2, directory, "user")
		})
		return err
	})
	if message := failure(t, run(t, r), "add"); message !=
		"side effects do not match FR-001:\n  - undeclared created file `oops`" {
		t.Error(message)
	}
}

func TestASideEffectThatDoesNotHappenFails(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		_, err := addAs(ctx, addInput{1, 2}, func(string) (int, error) { return 3, nil })
		return err
	})
	mustContain(t, failure(t, run(t, r), "add"), "expected created file `added.log`, none")
}

func TestWithoutASessionSideEffectsAreUnproven(t *testing.T) {
	t.Setenv("SDD_SESSION", "")
	report := run(t, complete())
	if report.TestsFailed || !report.StrictFailed {
		t.Fatalf("%+v", report)
	}
	if line := report.Coverage[0]; line.Status != sdd.Unproven || !strings.Contains(line.Detail, "`sdd test`") {
		t.Errorf("%+v", line)
	}
}

func TestParallelTestsAreSeenApart(t *testing.T) {
	r := complete()
	for n := 0; n < 8; n++ {
		r.Test("FR-001", "parallel_"+strconv.Itoa(n), func(ctx *sdd.Context) error {
			ctx.Parallel() // a test of a function runs alone
			return adds(ctx)
		})
	}
	if report := r.Run(t); report.TestsFailed || report.StrictFailed || len(report.Outcomes) != 18 {
		t.Fatalf("%+v", report)
	}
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
		call := func(i addInput) (int, error) { return add(i.A, i.B, "", "user") }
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
	r := withTest(withPerf(withDoor(withRule(base())))).Authorization("add", func(_ string, ctx *sdd.Context) error {
		return adds(ctx)
	})
	mustContain(t, failure(t, run(t, r), "calc::add[as-guest]"),
		"role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))")
}

func TestRefusedCallWithSideEffectsFails(t *testing.T) {
	r := withTest(withPerf(withDoor(withRule(base())))).Authorization("add", func(role string, ctx *sdd.Context) error {
		_, err := addAs(ctx, addInput{1, 2}, func(directory string) (int, error) {
			write(directory, "audit")
			return add(1, 2, directory, role)
		})
		return err
	})
	message := failure(t, run(t, r), "calc::add[as-guest]")
	mustContain(t, message, "refused call had side effects")
	mustContain(t, message, "undeclared created file `audit`")
}

func TestRefusedCallThatNobodySawFails(t *testing.T) {
	r := withTest(withPerf(withDoor(withRule(base())))).Authorization("add", func(role string, _ *sdd.Context) error {
		_, err := add(1, 2, "", role)
		return err
	})
	mustContain(t, failure(t, run(t, r), "calc::add[as-guest]"), "nobody saw what the refused call of `add` did")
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

func TestFailingTestKeepsItsOwnMessage(t *testing.T) {
	r := withAuthz(withPerf(withDoor(withRule(base())))).Test("FR-001", "add", func(ctx *sdd.Context) error {
		_, _ = addAs(ctx, addInput{1, 2}, func(string) (int, error) { return 3, nil })
		return errors.New("wrong sum")
	})
	if message := failure(t, run(t, r), "add"); message != "wrong sum" {
		t.Fatalf("got %q", message)
	}
}

func TestAnotherIRVersionIsRejected(t *testing.T) {
	r, err := sdd.New().WithIRJSON([]byte(`{"sdd_ir": 1, "specs": []}`))
	if err != nil {
		t.Fatal(err)
	}
	if _, err = r.Execute(sdd.Options{Output: io.Discard}); err == nil {
		t.Fatal("expected an error")
	}
	mustContain(t, err.Error(), "spec document version 1 is not supported (expected 4)")
}

func TestMapKeepsKeyOrder(t *testing.T) {
	var m sdd.Map[int]
	if err := json.Unmarshal([]byte(`{"z": 1, "a": 2, "m": 3}`), &m); err != nil {
		t.Fatal(err)
	}
	if strings.Join(m.Keys, "") != "zam" || m.Len() != 3 {
		t.Fatalf("got %v", m.Keys)
	}
}
