package sdd

// The test runner: generated tests, registered tests, coverage and strict mode.

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"
)

// TestFunc is a registered requirement test. Return an error (or call ctx.T().Fatal)
// to fail it. When it passes, sdd compares what left the program with the side_effects of its
// requirements, and requires that each answer of an interface was checked with Expect.
// ctx.Parallel() lets it run beside other tests.
type TestFunc func(ctx *Context) error

// Row is one decision-table row's inputs.
type Row struct {
	// Case describes the row, e.g. `BR-001 row 2 (n=0)`.
	Case   string
	values map[string]any
}

// Value is the raw JSON value of input name.
func (r *Row) Value(name string) (any, bool) {
	v, ok := r.values[name]
	return v, ok
}

// Get converts input name into target (a pointer). It panics, failing the test, if
// there is no such input or it does not fit.
func (r *Row) Get(name string, target any) {
	value, ok := r.values[name]
	if !ok {
		panic(fmt.Sprintf("%s: no input named `%s`", r.Case, name))
	}
	data, _ := json.Marshal(value)
	if err := json.Unmarshal(data, target); err != nil {
		panic(fmt.Sprintf("%s: input `%s` = %s has the wrong type: %v", r.Case, name, data, err))
	}
}

// String is input name as a string (see Get).
func (r *Row) String(name string) string {
	var v string
	r.Get(name, &v)
	return v
}

// Int is input name as an int (see Get).
func (r *Row) Int(name string) int {
	var v int
	r.Get(name, &v)
	return v
}

// Float is input name as a float64 (see Get).
func (r *Row) Float(name string) float64 {
	var v float64
	r.Get(name, &v)
	return v
}

// Bool is input name as a bool (see Get).
func (r *Row) Bool(name string) bool {
	var v bool
	r.Get(name, &v)
	return v
}

// Context is what a test gets: guards of contracts, and the services of tests/wiring.yaml.
type Context struct {
	feature int
	t       *testing.T
	runner  *Runner
	talk    *talk
}

// Service is a service of tests/wiring.yaml: its address, what it answers and what it got.
func (c *Context) Service(name string) *Service { return &Service{name, c.talk} }

// T is the test's *testing.T (nil when the runner is used through Execute).
func (c *Context) T() *testing.T { return c.t }

// Parallel lets the test run beside other tests that call it, if it is of a command or a server.
// A test of a function runs alone: from outside, nobody can tell two tests of one process apart.
func (c *Context) Parallel() {
	if c.t == nil || len(c.talk.requirements) == 0 {
		return
	}
	for _, requirement := range c.talk.requirements {
		feature, name, _ := strings.Cut(requirement, ":")
		for _, entry := range c.runner.index.specs {
			if entry.Spec.Feature != feature {
				continue
			}
			contract := entry.Spec.Requirements.Values[name].Contract
			switch entry.Spec.Contracts.Values[contract].Kind {
			case "cli", "http", "graphql", "grpc":
			default:
				return
			}
		}
	}
	c.t.Parallel()
}

// Contract is a guard enforcing contract name ("place_order" or "feature:place_order").
// It panics (failing the test) if there is no such contract.
func (c *Context) Contract(name string) *Contract {
	idx := c.runner.index
	spec, id, err := idx.resolveIn(name, "contracts", c.feature)
	if err != nil {
		panic(err.Error())
	}
	s := idx.specs[spec].Spec
	guard, err := newContract(s, id, c.recorder(s.Feature, id), c.talk)
	if err != nil {
		panic(err.Error())
	}
	return guard
}

// Interface is a guard that uses a command, a server, an event or a file as its user does.
// It panics (failing the test) if there is no such contract.
func (c *Context) Interface(name string, at At) *Interface {
	idx := c.runner.index
	si, id, err := idx.resolveIn(name, "contracts", c.feature)
	if err != nil {
		panic(err.Error())
	}
	spec := idx.specs[si].Spec
	contract := spec.Contracts.Values[id]
	if contract.Mode == "call" {
		panic(fmt.Sprintf("contract `%s` is a function: use Contract(%q)", id, id))
	}
	return &Interface{name: id, contract: contract, spec: spec, at: at,
		used: c.recorder(spec.Feature, id), talk: c.talk}
}

func (c *Context) recorder(feature, contract string) func(string) {
	return func(outcome string) {
		c.runner.lock.Lock()
		defer c.runner.lock.Unlock()
		c.runner.uses[use{c.talk.test, feature, contract, outcome}] = true
	}
}

// Outcome statuses.
const (
	Passed  = "passed"
	Failed  = "failed"
	Skipped = "skipped"
	Missing = "missing"
	// Unproven: the tests of a requirement pass, but none used its contract through sdd, or
	// nobody saw its side effects.
	Unproven = "unproven"
)

// Outcome is the result of one test: Passed, Failed or Skipped, with a message.
type Outcome struct {
	Status  string
	Message string
}

// CoverageLine is the coverage status of one spec item.
type CoverageLine struct {
	Feature string
	Item    string
	Status  string // passed, failed, skipped, missing or unproven
	Detail  string
}

// Report is the result of a run.
type Report struct {
	Outcomes     map[string]Outcome
	Coverage     []CoverageLine
	TestsFailed  bool
	StrictFailed bool
}

// Outcome returns the outcome of the test called name.
func (r *Report) Outcome(name string) (Outcome, bool) {
	o, ok := r.Outcomes[name]
	return o, ok
}

// Options for Execute.
type Options struct {
	// Filter runs only the tests whose name contains it.
	Filter string
	// Skip leaves out the tests whose name contains any of these.
	Skip []string
	// Output receives the coverage report (default os.Stdout; io.Discard to hide it).
	Output io.Writer
}

type named[F any] struct {
	name string
	f    F
}

type registered struct {
	ids  []string
	name string
	f    TestFunc
}

// Runner builds and runs the spec tests.
type Runner struct {
	specPaths     []string
	strict        bool
	perfRuns      int
	ir            *IR
	rules         []named[func(*Row) (any, error)]
	states        []named[StateMachine]
	performance   []named[func() func()]
	authorization []named[func(string, *Context) error]
	tests         []registered
	index         *index
	current       *Context // that of the running binding

	lock     sync.Mutex // tests can run at the same time
	uses     map[use]bool
	proven   map[proof]bool
	unproven map[proof]string // why
}

// proof is a requirement (feature:FR-001) that the test called test shows.
type proof struct {
	test, requirement string
}

// use is one use of a contract by the test called test (outcome is "" for a function).
type use struct {
	test, feature, contract, outcome string
}

// New returns a runner reading the specs in "spec".
func New() *Runner {
	return &Runner{specPaths: []string{"spec"}, perfRuns: 30}
}

// Specs sets the spec files or directories, relative to the module root (default "spec").
func (r *Runner) Specs(paths ...string) *Runner {
	r.specPaths = paths
	return r
}

// WithIRJSON uses an already exported spec document instead of running `sdd export`.
func (r *Runner) WithIRJSON(data []byte) (*Runner, error) {
	var ir IR
	if err := json.Unmarshal(data, &ir); err != nil {
		return r, fmt.Errorf("invalid spec document: %w", err)
	}
	r.ir = &ir
	return r, nil
}

// Strict fails the run when a spec item has no passing test (not enforced on filtered runs).
func (r *Runner) Strict(strict bool) *Runner {
	r.strict = strict
	return r
}

// PerfRuns sets the timed runs per performance budget (default 30).
func (r *Runner) PerfRuns(runs int) *Runner {
	r.perfRuns = max(runs, 1)
	return r
}

// Rule binds a business rule: f is called once per decision-table row with that row's
// inputs. Return the outputs (a map or a struct encoding to a JSON object), or the
// error the row expects.
func (r *Runner) Rule(id string, f func(row *Row) (any, error)) *Runner {
	r.rules = append(r.rules, named[func(*Row) (any, error)]{id, f})
	return r
}

// StateMachine binds a state machine: every (from, to) pair is tried.
func (r *Runner) StateMachine(name string, machine StateMachine) *Runner {
	r.states = append(r.states, named[StateMachine]{name, machine})
	return r
}

// Performance binds a performance budget: factory does the setup and returns the code to time.
func (r *Runner) Performance(contract string, factory func() func()) *Runner {
	r.performance = append(r.performance, named[func() func()]{contract, factory})
	return r
}

// Context is what a test gets, for the bindings of a rule, which get none.
func (r *Runner) Context() *Context {
	if r.current == nil {
		panic("Context: use it inside a binding, when the runner runs")
	}
	return r.current
}

// Authorization binds the authorization matrix for a contract: f(role, ctx) uses
// it as role, with otherwise valid inputs. Use the contract through ctx: a refused call must
// have no side effects.
func (r *Runner) Authorization(contract string, f func(role string, ctx *Context) error) *Runner {
	r.authorization = append(r.authorization, named[func(string, *Context) error]{contract, f})
	return r
}

// Test registers a test that verifies one spec item (e.g. "FR-001").
func (r *Runner) Test(id, name string, f TestFunc) *Runner {
	return r.TestFor([]string{id}, name, f)
}

// TestFor registers a test that verifies several spec items.
func (r *Runner) TestFor(ids []string, name string, f TestFunc) *Runner {
	r.tests = append(r.tests, registered{append([]string(nil), ids...), name, f})
	return r
}

// coverageKey is (feature, kind, name); kind is requirement | outcome | rule | state | performance | authorization.
type coverageKey struct {
	feature, kind, name string
}

type trial struct {
	name string
	keys []coverageKey
	body func(ctx *Context) error // nil: skipped with `skip`
	skip string

	feature      int // a spec index, or -1
	requirements []string
}

type plan struct {
	index  *index
	trials []trial
}

// Run runs every spec test as a subtest of t, prints the coverage report and, in
// strict mode, fails t when a spec item has no passing test.
func (r *Runner) Run(t *testing.T) *Report {
	t.Helper()
	p, err := r.build()
	if err != nil {
		t.Fatalf("sdd: %v", err)
		return nil
	}
	outcomes := map[string]Outcome{}
	done := func(name string, o Outcome) {
		r.lock.Lock()
		defer r.lock.Unlock()
		outcomes[name] = o
	}
	// The group ends when all its tests ended, also those that run in parallel.
	t.Run("sdd", func(t *testing.T) {
		for _, tr := range p.trials {
			tr := tr
			t.Run(tr.name, func(st *testing.T) {
				if tr.body == nil {
					done(tr.name, Outcome{Skipped, tr.skip})
					st.Skip(tr.skip)
					return
				}
				var err error
				defer func() {
					switch {
					case err != nil:
						done(tr.name, Outcome{Failed, err.Error()})
						st.Error(err.Error())
					case st.Skipped():
						done(tr.name, Outcome{Skipped, "skipped"})
					case st.Failed():
						done(tr.name, Outcome{Failed, "failed"})
					default:
						done(tr.name, Outcome{Passed, ""})
					}
				}()
				err = r.try(tr, st)
			})
		}
	})
	report := r.finish(p, outcomes, os.Stdout)
	if report.StrictFailed {
		t.Error("sdd strict: some spec items are not covered by a passing test (see the coverage report)")
	}
	return report
}

// try runs one test, then asks sdd what it saw.
func (r *Runner) try(tr trial, t *testing.T) (err error) {
	ctx := &Context{feature: tr.feature, t: t, runner: r, talk: &talk{
		test: tr.name, specs: r.absoluteSpecs(), requirements: tr.requirements,
	}}
	r.current = ctx
	defer func() { // also after t.FailNow
		found, problem := ctx.talk.finish()
		if err != nil || t != nil && (t.Failed() || t.Skipped()) {
			return // the test keeps its own outcome
		}
		if problem != nil {
			err = problem
			return
		}
		r.lock.Lock()
		defer r.lock.Unlock()
		for _, requirement := range found.Proven {
			r.proven[proof{tr.name, requirement}] = true
		}
		for requirement, why := range found.Unproven {
			r.unproven[proof{tr.name, requirement}] = why
		}
		if problems := append(found.Problems, ctx.talk.unseen()...); len(problems) > 0 {
			err = failf("%s", strings.Join(problems, "\n"))
		}
	}()
	return protect(func() error { return tr.body(ctx) })
}

func (r *Runner) absoluteSpecs() []string {
	var paths []string
	for _, path := range r.specPaths {
		if !filepath.IsAbs(path) {
			path = filepath.Join(moduleRoot(), path)
		}
		paths = append(paths, path)
	}
	return paths
}

// Execute runs the spec tests without the testing package and returns the report (an
// error for configuration problems such as unknown IDs). Registered tests get a nil T.
func (r *Runner) Execute(opts Options) (*Report, error) {
	p, err := r.build()
	if err != nil {
		return nil, err
	}
	outcomes := map[string]Outcome{}
	for _, tr := range p.trials {
		if tr.body == nil {
			outcomes[tr.name] = Outcome{Skipped, tr.skip}
			continue
		}
		if opts.Filter != "" && !strings.Contains(tr.name, opts.Filter) {
			continue
		}
		skipped := false
		for _, s := range opts.Skip {
			skipped = skipped || strings.Contains(tr.name, s)
		}
		if skipped {
			continue
		}
		if err := r.try(tr, nil); err != nil {
			outcomes[tr.name] = Outcome{Failed, err.Error()}
		} else {
			outcomes[tr.name] = Outcome{Passed, ""}
		}
	}
	out := opts.Output
	if out == nil {
		out = os.Stdout
	}
	return r.finish(p, outcomes, out), nil
}

// protect runs f, turning a panic into an error.
func protect(f func() error) (err error) {
	defer func() {
		if p := recover(); p != nil {
			err = fmt.Errorf("panicked: %v", p)
		}
	}()
	return f()
}

func (r *Runner) finish(p *plan, outcomes map[string]Outcome, out io.Writer) *Report {
	report := &Report{Outcomes: outcomes}
	partial := false
	for _, tr := range p.trials {
		o, ran := outcomes[tr.name]
		if !ran {
			partial = true
		} else if o.Status == Failed {
			report.TestsFailed = true
		}
	}
	report.Coverage = r.coverage(p, outcomes)
	uncovered := false
	for _, line := range report.Coverage {
		uncovered = uncovered || line.Status != Passed
	}
	report.StrictFailed = r.strict && !partial && !report.TestsFailed && uncovered
	printCoverage(out, p.index, report, r.strict && partial)
	return report
}

func (r *Runner) build() (*plan, error) {
	ir := r.ir
	if ir == nil {
		loaded, err := loadIR(r.specPaths)
		if err != nil {
			return nil, err
		}
		ir = loaded
	}
	if ir.SddIR != IRVersion {
		return nil, fmt.Errorf("spec document version %d is not supported (expected %d); "+
			"use the sdd CLI that matches this runtime", ir.SddIR, IRVersion)
	}
	idx := &index{specs: ir.Specs}
	r.index, r.uses = idx, map[use]bool{}
	r.proven, r.unproven = map[proof]bool{}, map[proof]string{}
	var problems []string

	type at struct {
		spec int
		id   string
	}
	rules := map[at]func(*Row) (any, error){}
	for _, b := range r.rules {
		if i, id, err := idx.resolveIn(b.name, "rules", -1); err != nil {
			problems = append(problems, fmt.Sprintf(".Rule(%q): %v", b.name, err))
		} else {
			rules[at{i, id}] = b.f
		}
	}
	states := map[at]StateMachine{}
	for _, b := range r.states {
		if i, id, err := idx.resolveIn(b.name, "states", -1); err != nil {
			problems = append(problems, fmt.Sprintf(".StateMachine(%q): %v", b.name, err))
		} else {
			states[at{i, id}] = b.f
		}
	}
	perf := map[at]func() func(){}
	for _, b := range r.performance {
		if i, id, err := idx.resolveIn(b.name, "performance", -1); err != nil {
			problems = append(problems, fmt.Sprintf(".Performance(%q): %v", b.name, err))
		} else {
			perf[at{i, id}] = b.f
		}
	}
	authz := map[at]func(string, *Context) error{}
	for _, b := range r.authorization {
		if i, id, err := idx.resolveIn(b.name, "contracts", -1); err != nil {
			problems = append(problems, fmt.Sprintf(".Authorization(%q): %v", b.name, err))
		} else {
			authz[at{i, id}] = b.f
		}
	}

	var trials []trial
	for si, entry := range idx.specs {
		spec := entry.Spec
		feature := spec.Feature
		for _, ruleID := range spec.Rules.Keys {
			binding := rules[at{si, ruleID}]
			for row := 1; row <= len(spec.Rules.Values[ruleID].DecisionTable); row++ {
				tr := trial{
					feature: si, name: fmt.Sprintf("%s::%s[%d]", feature, ruleID, row),
					keys: []coverageKey{{feature, "rule", ruleID}},
					skip: missingBinding("Rule", ruleID),
				}
				if binding != nil {
					ruleID, row := ruleID, row
					tr.body = func(ctx *Context) error { return checkRuleRow(spec, ruleID, row, binding) }
				}
				trials = append(trials, tr)
			}
		}
		for _, machine := range spec.States.Keys {
			binding := states[at{si, machine}]
			sm := spec.States.Values[machine]
			for _, source := range sm.Transitions.Keys {
				tr := trial{
					feature: si, name: fmt.Sprintf("%s::%s[%s]", feature, machine, source),
					keys: []coverageKey{{feature, "state", machine}},
					skip: missingBinding("StateMachine", machine),
				}
				if binding != nil {
					machine, source := machine, source
					tr.body = func(ctx *Context) error { return checkState(binding, machine, sm, source) }
				}
				trials = append(trials, tr)
			}
		}
		for _, contract := range spec.Performance.Keys {
			budget := spec.Performance.Values[contract]
			latency := budget.P50Ms != nil || budget.P95Ms != nil || budget.P99Ms != nil
			tr := trial{
				feature: si, name: fmt.Sprintf("%s::%s[performance]", feature, contract),
				keys: []coverageKey{{feature, "performance", contract}},
				skip: missingBinding("Performance", contract),
			}
			if !latency {
				tr.skip = "throughput budgets need a load test; only latency is checked here"
			}
			if f := perf[at{si, contract}]; f != nil && latency {
				contract, runs := contract, r.perfRuns
				tr.body = func(ctx *Context) error { return checkPerformance(contract, budget, f, runs) }
			}
			trials = append(trials, tr)
		}
		if spec.Security.Authz.Len() > 0 {
			for _, contract := range spec.Contracts.Keys {
				if !spec.Contracts.Values[contract].Roles {
					continue
				}
				binding := authz[at{si, contract}]
				for _, role := range spec.Security.Authz.Keys {
					tr := trial{
						feature: si, name: fmt.Sprintf("%s::%s[as-%s]", feature, contract, role),
						keys: []coverageKey{{feature, "authorization", contract}},
						skip: missingBinding("Authorization", contract),
					}
					if binding != nil {
						contract, role := contract, role
						tr.body = func(ctx *Context) error {
							return checkAuthorization(spec, contract, role, binding, ctx)
						}
					}
					trials = append(trials, tr)
				}
			}
		}
	}

	for _, reg := range r.tests {
		var keys []coverageKey
		var requirements []string
		feature := -1
		for _, id := range reg.ids {
			si, item, err := idx.resolve(id)
			if err != nil {
				problems = append(problems, fmt.Sprintf(".Test(%q, %q): %v", id, reg.name, err))
				continue
			}
			spec := idx.specs[si].Spec
			feature = si
			if kind := coverageKind(spec, item); kind != "" {
				keys = append(keys, coverageKey{spec.Feature, kind, item})
			}
			if spec.Requirements.Has(item) {
				requirements = append(requirements, spec.Feature+":"+item)
			}
		}
		trials = append(trials, trial{
			name: reg.name, keys: keys, body: reg.f, feature: feature, requirements: requirements,
		})
	}

	if len(problems) > 0 {
		return nil, fmt.Errorf("invalid spec references:\n  %s", strings.Join(problems, "\n  "))
	}
	return &plan{index: idx, trials: trials}, nil
}

func missingBinding(method, name string) string {
	return fmt.Sprintf("no binding: register one with .%s(%q, ...)", method, name)
}

func coverageKind(spec *Spec, id string) string {
	switch {
	case spec.Requirements.Has(id):
		return "requirement"
	case spec.Rules.Has(id):
		return "rule"
	case spec.States.Has(id):
		return "state"
	}
	return ""
}

func coverageKeys(idx *index) []coverageKey {
	var keys []coverageKey
	for _, entry := range idx.specs {
		s := entry.Spec
		for _, k := range s.Requirements.Keys {
			keys = append(keys, coverageKey{s.Feature, "requirement", k})
		}
		for _, k := range s.Contracts.Keys {
			for _, outcome := range s.Contracts.Values[k].Outcomes {
				keys = append(keys, coverageKey{s.Feature, "outcome", k + "." + outcome})
			}
		}
		for _, k := range s.Rules.Keys {
			keys = append(keys, coverageKey{s.Feature, "rule", k})
		}
		for _, k := range s.States.Keys {
			keys = append(keys, coverageKey{s.Feature, "state", k})
		}
		for _, k := range s.Performance.Keys {
			keys = append(keys, coverageKey{s.Feature, "performance", k})
		}
		if s.Security.Authz.Len() > 0 {
			for _, k := range s.Contracts.Keys {
				if s.Contracts.Values[k].Roles {
					keys = append(keys, coverageKey{s.Feature, "authorization", k})
				}
			}
		}
	}
	return keys
}

func label(idx *index, key coverageKey) string {
	var spec *Spec
	for _, e := range idx.specs {
		if e.Spec.Feature == key.feature {
			spec = e.Spec
			break
		}
	}
	switch key.kind {
	case "requirement":
		return key.name + " " + spec.Requirements.Values[key.name].Title
	case "outcome":
		contract, outcome, _ := strings.Cut(key.name, ".")
		return fmt.Sprintf("outcome %s of `%s`", outcome, contract)
	case "rule":
		return key.name + " " + spec.Rules.Values[key.name].Title
	case "state":
		return fmt.Sprintf("state machine `%s`", key.name)
	case "authorization":
		return fmt.Sprintf("authorization for `%s`", key.name)
	}
	return fmt.Sprintf("performance budget `%s`", key.name)
}

func hint(key coverageKey) string {
	switch key.kind {
	case "requirement":
		return fmt.Sprintf("no test registered with .Test(%q, ...)", key.name)
	case "outcome":
		return "no passing test saw it"
	case "rule":
		return missingBinding("Rule", key.name)
	case "state":
		return missingBinding("StateMachine", key.name)
	case "authorization":
		return missingBinding("Authorization", key.name)
	}
	return missingBinding("Performance", key.name)
}

// unusedContract is the contract of a requirement when none of its passing tests used it.
func unusedContract(p *plan, outcomes map[string]Outcome, uses map[use]bool, key coverageKey) string {
	if key.kind != "requirement" {
		return ""
	}
	contract := ""
	for _, e := range p.index.specs {
		if e.Spec.Feature == key.feature {
			contract = e.Spec.Requirements.Values[key.name].Contract
		}
	}
	for _, tr := range p.trials {
		if outcomes[tr.name].Status != Passed || !contains(tr.keys, key) {
			continue
		}
		for u := range uses {
			if u.test == tr.name && u.feature == key.feature && u.contract == contract {
				return ""
			}
		}
	}
	return contract
}

// whyUnproven is why nobody knows that the declared side effects are the real ones, or "".
func (r *Runner) whyUnproven(p *plan, outcomes map[string]Outcome, key coverageKey) string {
	if key.kind != "requirement" {
		return ""
	}
	for _, e := range p.index.specs {
		if e.Spec.Feature == key.feature && e.Spec.Requirements.Values[key.name].SideEffects == nil {
			return ""
		}
	}
	why := "no passing test of it used a contract"
	for _, tr := range p.trials {
		if outcomes[tr.name].Status != Passed || !contains(tr.keys, key) {
			continue
		}
		shown := proof{tr.name, key.feature + ":" + key.name}
		if r.proven[shown] {
			return ""
		}
		if told := r.unproven[shown]; told != "" {
			why = told
		}
	}
	if unseen := notSeen(); unseen != "" {
		why = unseen
	}
	return "its side effects are not proven: " + why
}

func (r *Runner) coverage(p *plan, outcomes map[string]Outcome) []CoverageLine {
	uses := r.uses
	seen := map[coverageKey]int{}
	for u := range uses {
		if u.outcome != "" && outcomes[u.test].Status == Passed {
			seen[coverageKey{u.feature, "outcome", u.contract + "." + u.outcome}]++
		}
	}
	var lines []CoverageLine
	for _, key := range coverageKeys(p.index) {
		var results []Outcome
		for n := 0; n < seen[key]; n++ {
			results = append(results, Outcome{Passed, ""})
		}
		for _, tr := range p.trials {
			if !contains(tr.keys, key) {
				continue
			}
			if o, ok := outcomes[tr.name]; ok {
				results = append(results, o)
			}
		}
		failed, passed := 0, 0
		for _, o := range results {
			switch o.Status {
			case Failed:
				failed++
			case Passed:
				passed++
			}
		}
		line := CoverageLine{Feature: key.feature, Item: label(p.index, key)}
		switch {
		case failed > 0:
			line.Status, line.Detail = Failed, fmt.Sprintf("%d failing test(s)", failed)
		case passed > 0 && unusedContract(p, outcomes, uses, key) != "":
			line.Status = Unproven
			line.Detail = fmt.Sprintf("no passing test of it used `%s` through sdd",
				unusedContract(p, outcomes, uses, key))
		case passed > 0 && r.whyUnproven(p, outcomes, key) != "":
			line.Status, line.Detail = Unproven, r.whyUnproven(p, outcomes, key)
		case passed > 0:
			line.Status, line.Detail = Passed, fmt.Sprintf("%d test(s)", len(results))
		case len(results) > 0 && results[0].Status == Skipped:
			line.Status, line.Detail = Skipped, results[0].Message
		default:
			line.Status, line.Detail = Missing, hint(key)
		}
		lines = append(lines, line)
	}
	return lines
}

func printCoverage(out io.Writer, idx *index, report *Report, notEnforced bool) {
	fmt.Fprintln(out, "\n----------------------------- sdd spec coverage -----------------------------")
	for _, entry := range idx.specs {
		var lines []CoverageLine
		covered := 0
		for _, l := range report.Coverage {
			if l.Feature == entry.Spec.Feature {
				lines = append(lines, l)
				if l.Status == Passed {
					covered++
				}
			}
		}
		fmt.Fprintf(out, "%s: %d/%d spec items covered\n", entry.Spec.Feature, covered, len(lines))
		for _, l := range lines {
			if l.Status != Passed {
				fmt.Fprintf(out, "  %-8s %s  (%s)\n", l.Status, l.Item, l.Detail)
			}
		}
	}
	if report.StrictFailed {
		fmt.Fprintln(out, "strict: some spec items are not covered by a passing test")
	} else if notEnforced {
		fmt.Fprintln(out, "strict not enforced: tests were filtered")
	}
}

// index holds the loaded specs, with ID lookup across them.
type index struct {
	specs []SpecEntry
}

func hasID(s *Spec, id string) bool {
	return s.Requirements.Has(id) || s.Contracts.Has(id) || s.Rules.Has(id) ||
		s.States.Has(id) || s.Errors.Has(id)
}

// resolve turns "FR-001" (unique across specs) or "feature:FR-001" into (spec index, id).
func (x *index) resolve(reference string) (int, string, error) {
	if feature, id, ok := strings.Cut(reference, ":"); ok {
		for i, e := range x.specs {
			if e.Spec.Feature == feature && hasID(e.Spec, id) {
				return i, id, nil
			}
		}
		return 0, "", fmt.Errorf("unknown spec item '%s'", reference)
	}
	var matches []int
	for i, e := range x.specs {
		if hasID(e.Spec, reference) {
			matches = append(matches, i)
		}
	}
	switch len(matches) {
	case 0:
		return 0, "", fmt.Errorf("unknown spec item '%s'", reference)
	case 1:
		return matches[0], reference, nil
	}
	return 0, "", fmt.Errorf("'%s' is ambiguous; write it as 'feature:%s'", reference, reference)
}

// resolveIn resolves and requires the item to be in section. prefer (a spec index, or
// -1) breaks ties toward a spec.
func (x *index) resolveIn(reference, section string, prefer int) (int, string, error) {
	inSection := func(s *Spec, id string) bool {
		switch section {
		case "requirements":
			return s.Requirements.Has(id)
		case "contracts":
			return s.Contracts.Has(id)
		case "rules":
			return s.Rules.Has(id)
		case "states":
			return s.States.Has(id)
		case "performance":
			return s.Performance.Has(id)
		}
		return false
	}
	if prefer >= 0 && !strings.Contains(reference, ":") && inSection(x.specs[prefer].Spec, reference) {
		return prefer, reference, nil
	}
	i, id, err := x.resolve(reference)
	if err != nil {
		return 0, "", err
	}
	if !inSection(x.specs[i].Spec, id) {
		return 0, "", fmt.Errorf("'%s' is not in %s", reference, section)
	}
	return i, id, nil
}

// moduleRoot is the closest directory holding go.mod (the working directory if none).
func moduleRoot() string {
	dir, err := os.Getwd()
	if err != nil {
		return "."
	}
	for d := dir; ; {
		if _, err := os.Stat(filepath.Join(d, "go.mod")); err == nil {
			return d
		}
		parent := filepath.Dir(d)
		if parent == d {
			return dir
		}
		d = parent
	}
}

func sddBin() string {
	if bin := os.Getenv("SDD_BIN"); bin != "" {
		return bin
	}
	return "sdd"
}

func loadIR(paths []string) (*IR, error) {
	bin := sddBin()
	cmd := exec.Command(bin, append([]string{"export"}, paths...)...)
	cmd.Dir = moduleRoot()
	var stderr strings.Builder
	cmd.Stderr = &stderr
	stdout, err := cmd.Output()
	if err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			return nil, fmt.Errorf("`%s export %s` failed:\n%s", bin, strings.Join(paths, " "),
				strings.TrimSpace(stderr.String()))
		}
		return nil, fmt.Errorf("cannot run `%s export`: %v. Install the sdd CLI "+
			"(pip install ./third_party/sdd) or set SDD_BIN.", bin, err)
	}
	var ir IR
	if err := json.Unmarshal(stdout, &ir); err != nil {
		return nil, fmt.Errorf("cannot read `%s export` output: %v", bin, err)
	}
	return &ir, nil
}

// --- checks ----------------------------------------------------------------------

// normalize converts a Go value to its JSON form (maps, slices, float64, ...).
func normalize(v any) (any, error) {
	data, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	var out any
	err = json.Unmarshal(data, &out)
	return out, err
}

func checkRuleRow(spec *Spec, ruleID string, rowNumber int, f func(*Row) (any, error)) error {
	rule := spec.Rules.Values[ruleID]
	row := rule.DecisionTable[rowNumber-1]
	inputs := map[string]any{}
	var shown []string
	for _, name := range rule.Inputs {
		if v, ok := row[name]; ok {
			inputs[name] = v
			shown = append(shown, name+"="+jsonValue(v))
		}
	}
	c := fmt.Sprintf("%s row %d (%s)", ruleID, rowNumber, strings.Join(shown, ", "))
	expected, _ := row["error"].(string)
	value, err := f(&Row{Case: c, values: inputs})
	switch {
	case err != nil && expected != "":
		code := ErrorCode(err)
		if spec.ErrorMatches(expected, code) {
			return nil
		}
		return failf("%s: expected %s (%s), got error code %q", c, expected, spec.Errors.Values[expected].Code, code)
	case err != nil:
		return failf("%s: returned error %s: %v", c, ErrorCode(err), err)
	}
	got, nerr := normalize(value)
	if nerr != nil {
		return failf("%s: cannot serialize the outputs: %v", c, nerr)
	}
	if expected != "" {
		return failf("%s: expected %s, but it returned %s", c, expected, jsonValue(got))
	}
	outputs, ok := got.(map[string]any)
	if !ok {
		return failf("%s: the binding must return a JSON object of outputs, got %s", c, jsonValue(got))
	}
	var mismatches []string
	for _, name := range rule.Outputs {
		want, ok := row[name]
		if !ok {
			continue
		}
		have, ok := outputs[name]
		switch {
		case !ok:
			mismatches = append(mismatches, fmt.Sprintf("%s: expected %s, got nothing", name, jsonValue(want)))
		case !reflect.DeepEqual(have, want):
			mismatches = append(mismatches, fmt.Sprintf("%s: expected %s, got %s", name, jsonValue(want), jsonValue(have)))
		}
	}
	if len(mismatches) == 0 {
		return nil
	}
	return failf("%s:\n  %s", c, strings.Join(mismatches, "\n  "))
}

func jsonValue(v any) string {
	data, err := json.Marshal(v)
	if err != nil {
		return fmt.Sprint(v)
	}
	return string(data)
}

func checkState(machine StateMachine, name string, spec StateMachineSpec, source string) error {
	if state := machine.State(machine.Start(source)); state != source {
		return failf("Start(%q) returned an entity in state %q", source, state)
	}
	allowed := spec.Transitions.Values[source]
	var problems []string
	for _, target := range spec.Transitions.Keys {
		entity := machine.Start(source)
		isAllowed := contains(allowed, target)
		err := machine.Apply(entity, target)
		switch {
		case err != nil && isAllowed:
			problems = append(problems, fmt.Sprintf("%s -> %s is allowed but failed: %v", source, target, err))
		case err != nil:
			if state := machine.State(entity); state != source {
				problems = append(problems, fmt.Sprintf("%s -> %s was refused but the state became %q", source, target, state))
			}
		case !isAllowed:
			problems = append(problems, fmt.Sprintf("%s -> %s is forbidden but was accepted", source, target))
		default:
			if state := machine.State(entity); state != target {
				problems = append(problems, fmt.Sprintf("%s -> %s succeeded but the state is %q", source, target, state))
			}
		}
	}
	if len(problems) == 0 {
		return nil
	}
	return failf("state machine `%s` from `%s`:\n  - %s", name, source, strings.Join(problems, "\n  - "))
}

func checkPerformance(name string, budget Budget, factory func() func(), runs int) error {
	f := factory()
	for i := 0; i < min(runs, 3); i++ {
		f()
	}
	samples := make([]float64, runs)
	for i := range samples {
		start := time.Now()
		f()
		samples[i] = float64(time.Since(start).Nanoseconds()) / 1e6
	}
	sort.Float64s(samples)
	percentile := func(p float64) float64 {
		rank := int(math.Ceil(p / 100 * float64(len(samples))))
		return samples[max(rank-1, 0)]
	}
	var problems []string
	for _, limit := range []struct {
		label string
		p     float64
		ms    *float64
	}{{"p50", 50, budget.P50Ms}, {"p95", 95, budget.P95Ms}, {"p99", 99, budget.P99Ms}} {
		if limit.ms == nil {
			continue
		}
		if got := percentile(limit.p); got > *limit.ms {
			problems = append(problems, fmt.Sprintf("%s %.2f ms exceeds the budget of %v ms", limit.label, got, *limit.ms))
		}
	}
	if len(problems) == 0 {
		return nil
	}
	return failf("`%s` over %d runs:\n  - %s", name, runs, strings.Join(problems, "\n  - "))
}

func checkAuthorization(spec *Spec, contract, role string, f func(string, *Context) error, ctx *Context) error {
	allowed := contains(spec.Security.Authz.Values[role], contract)
	denied := spec.Security.DeniedError
	denial := "an error"
	if denied != "" {
		denial = fmt.Sprintf("%s (%s)", denied, spec.Errors.Values[denied].Code)
	}
	err := f(role, ctx)
	if err == nil {
		if !allowed {
			return failf("role `%s` may not call `%s`, but the call succeeded (expected %s)", role, contract, denial)
		}
		return nil
	}
	var failure *Failure
	if errors.As(err, &failure) {
		return err // a guard found a problem: that is not a denial
	}
	code := ErrorCode(err)
	if denied != "" && !spec.ErrorMatches(denied, code) {
		return failf("calling `%s` as `%s` returned error %s (%v), which is not a denial "+
			"(expected %s or success)", contract, role, code, err, denial)
	}
	if allowed {
		return failf("role `%s` may call `%s`, but was denied", role, contract)
	}
	ctx.talk.denied = true
	if notSeen() == "" && !ctx.talk.contracts[spec.Feature+":"+contract] {
		return failf("nobody saw what the refused call of `%s` did: the binding must use the contract "+
			"through its ctx", contract)
	}
	return nil
}

func contains[T comparable](list []T, v T) bool {
	for _, x := range list {
		if x == v {
			return true
		}
	}
	return false
}
