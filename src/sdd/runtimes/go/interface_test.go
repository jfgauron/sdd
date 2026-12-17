package sdd_test

// Tests of the interface guard on testdata/interfaces: a command, an event and a file.

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"sdd.local/sdd"
)

func tool() *sdd.Runner { return sdd.New().Specs("testdata/interfaces").Strict(true) }

var here = sdd.At{Directory: "testdata/interfaces"}

func withGreetings(r *sdd.Runner) *sdd.Runner {
	return r.Rule("BR-001", func(row *sdd.Row) (any, error) {
		name, _ := row.Value("name")
		seen, err := r.Context().Interface("greet", here).Use(sdd.Input{"name": name}).Expect("0")
		if err != nil {
			return nil, err
		}
		return map[string]any{"printed": strings.TrimSpace(seen.Text("stdout"))}, nil
	})
}

func withRoles(r *sdd.Runner) *sdd.Runner {
	return r.Authorization("greet", func(role string, ctx *sdd.Context) error {
		at := here
		at.Environment = map[string]*string{"ROLE": &role}
		return ctx.Interface("greet", at).Use(sdd.Input{"name": "Ada"}).Err()
	})
}

func greets(ctx *sdd.Context) error {
	greet := ctx.Interface("greet", here)
	input := sdd.Input{"name": "Ada", "environment": map[string]string{"GREETING": "Hi"}}
	seen, err := greet.Use(input).Expect("0")
	if err != nil {
		return err
	}
	if seen.Text("stdout") != "Hi, Ada!\n" {
		return errors.New(seen.Text("stdout"))
	}
	if _, err := greet.Use(sdd.Input{"name": "bad"}).Expect("ERR-001"); err != nil {
		return err
	}
	_, err = greet.Use(nil).Expect("2")
	return err
}

func TestIgnoredProblemsFail(t *testing.T) {
	ignore := map[string]sdd.TestFunc{
		"wrong outcome": func(ctx *sdd.Context) error {
			_, _ = ctx.Interface("greet", here).Use(sdd.Input{"name": "Ada"}).Expect("2")
			return nil
		},
		"undeclared outcome": func(ctx *sdd.Context) error {
			_, _ = ctx.Interface("greet", here).Use(sdd.Input{"name": "crash"}).Expect("0")
			return nil
		},
	}
	for name, test := range ignore {
		failure(t, run(t, tool().Test("FR-001", "ignored", test)), "ignored")
		t.Log(name)
	}
}

// logs keeps a log, in the new directory that sdd makes for the test.
func logs(log string) sdd.TestFunc {
	return func(ctx *sdd.Context) error {
		environment := map[string]string{"LOG": log}
		_, err := ctx.Interface("greet", sdd.At{}).
			Use(sdd.Input{"name": "Ada", "environment": environment}).Expect("0")
		return err
	}
}

func takesWords(ctx *sdd.Context) error {
	dir, err := os.MkdirTemp("", "sdd")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	said := ctx.Interface("word_said", sdd.At{Directory: dir}).Receive(func(d sdd.Delivery) error {
		word, ok := d.Payload.(map[string]any)["word"].(string)
		if !ok || word == "bad" {
			return errors.New("BAD_WORD")
		}
		data, _ := json.Marshal([]string{word})
		return os.WriteFile(filepath.Join(dir, "words.json"), data, 0o600)
	})
	if _, err := said.Use(sdd.Input{"payload": map[string]any{"word": "hi"}}).Expect("accepted"); err != nil {
		return err
	}
	for _, refused := range []any{"bad", 3} {
		if _, err := said.Use(sdd.Input{"payload": map[string]any{"word": refused}}).Expect("ERR-001"); err != nil {
			return err
		}
	}
	_, err = ctx.Interface("word_list", sdd.At{Directory: dir}).Use(nil).Expect("written")
	return err
}

func TestInterfacesAreUsedAndCovered(t *testing.T) {
	report := run(t, withGreetings(withRoles(tool())).Test("FR-001", "greets", greets).Test("FR-002", "takes_words", takesWords).
		Test("FR-003", "logs", logs("1")))
	for name, outcome := range report.Outcomes {
		if outcome.Status != sdd.Passed {
			t.Errorf("%s: %s", name, outcome.Message)
		}
	}
	if len(report.Coverage) != 11 || report.StrictFailed {
		t.Errorf("coverage: %+v", report.Coverage)
	}
}

func TestOutcomesThatNoPassingTestSawAreMissing(t *testing.T) {
	report := run(t, withRoles(tool()).
		Test("FR-001", "around", func(*sdd.Context) error { return nil }).
		Test("FR-002", "fails", func(ctx *sdd.Context) error {
			_, err := ctx.Interface("greet", here).Use(nil).Expect("0")
			return err
		}))
	if got := report.Outcomes["fails"].Message; !strings.Contains(got, "`greet`: expected 0, got outcome 2") {
		t.Error(got)
	}
	want := map[string][2]string{
		"FR-001 Greet someone": {sdd.Unproven, "no passing test of it used `greet` through sdd"},
		"outcome 2 of `greet`": {sdd.Missing, "no passing test saw it"},
		"outcome 0 of `greet`": {sdd.Passed, "1 test(s)"},
	}
	for _, line := range report.Coverage {
		if w, ok := want[line.Item]; ok && w != [2]string{line.Status, line.Detail} {
			t.Errorf("%s: %s (%s)", line.Item, line.Status, line.Detail)
		}
	}
}

func TestInterfacesThatBreakTheirContract(t *testing.T) {
	for name, c := range map[string]struct {
		test func(*sdd.Context) error
		told string
	}{
		"undeclared outcome": {func(ctx *sdd.Context) error {
			_, err := ctx.Interface("greet", here).Use(sdd.Input{"name": "crash"}).Expect("0")
			return err
		}, "gave the outcome 3, which the contract does not declare"},
		"not as declared": {func(ctx *sdd.Context) error {
			ctx.Interface("greet", here).Use(sdd.Input{"name": "Ada", "environment": map[string]string{"GREETING": "hi"}})
			return nil // a problem that the test does not look at fails it too
		}, "stdout does not match"},
		"as a function": {func(ctx *sdd.Context) error {
			ctx.Contract("greet")
			return nil
		}, "is a cli interface"},
		"no receiver": {func(ctx *sdd.Context) error {
			return ctx.Interface("word_said", sdd.At{}).Use(nil).Err()
		}, "Receive"},
	} {
		report := run(t, tool().Test("FR-001", "broken", c.test))
		if got := report.Outcomes["broken"].Message; !strings.Contains(got, c.told) {
			t.Errorf("%s: %s", name, got)
		}
	}
}

func TestAFailureOfTheGuardIsNotADenial(t *testing.T) {
	ir := []byte(`{"sdd_ir": 4, "specs": [{"source": "x", "spec": {"feature": "x", "title": "X",
		"requirements": {}, "rules": {}, "states": {}, "errors": {}, "performance": {},
		"contracts": {"go": {"kind": "cli", "mode": "exchange", "outcomes": ["0"], "roles": true, "raises": []}},
		"security": {"authz": {"guest": []}, "denied_error": null}}}]}`)
	r, err := sdd.New().WithIRJSON(ir)
	if err != nil {
		t.Fatal(err)
	}
	r.Authorization("go", func(_ string, ctx *sdd.Context) error {
		return ctx.Interface("go", sdd.At{}).Receive(func(sdd.Delivery) error { return nil }).Use(nil).Err()
	})
	if o := run(t, r).Outcomes["x::go[as-guest]"]; o.Status != sdd.Failed {
		t.Errorf("got %+v", o)
	}
}

func TestSideEffectsOfAnInterface(t *testing.T) {
	for told, c := range map[string]struct {
		requirement string
		test        sdd.TestFunc
	}{
		"expected created file `log/*.txt`, none": {"FR-003", logs("")},
		"never checked: add .Expect(...)": {"FR-003", func(ctx *sdd.Context) error {
			ctx.Interface("greet", sdd.At{}).Use(sdd.Input{"name": "Ada"})
			return nil
		}},
	} {
		report := run(t, withRoles(tool()).Test(c.requirement, "logs", c.test))
		if got := report.Outcomes["logs"].Message; !strings.Contains(got, told) {
			t.Errorf("%q not in %q", told, got)
		}
	}
}

func TestAServiceThatTheWiringDoesNotHave(t *testing.T) {
	report := run(t, tool().Test("FR-001", "service", func(ctx *sdd.Context) error {
		_, err := ctx.Service("printer").Address()
		return err
	}))
	if got := report.Outcomes["service"].Message; !strings.Contains(got, "printer") {
		t.Error(got)
	}
}
