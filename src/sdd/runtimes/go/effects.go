package sdd

// Side-effect recorder, checked against a requirement's `side_effects`.

import (
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"sort"
	"strings"
	"sync"
)

// DBChange is a change to a table/collection: a row delta (+1) or a word ("updated").
type DBChange struct {
	Rows   int64
	Word   string
	IsWord bool
}

func (c DBChange) String() string {
	if c.IsWord {
		return c.Word
	}
	return fmt.Sprint(c.Rows)
}

// TableChange is one recorded database change.
type TableChange struct {
	Table  string
	Change DBChange
}

// ServiceCall is one recorded external call.
type ServiceCall struct {
	Service   string
	Operation string
}

// Recorded is everything recorded so far.
type Recorded struct {
	DB                 []TableChange
	Events             []string
	Calls              []ServiceCall
	CacheWrites        []string
	CacheInvalidations []string
}

type resolver func(requirement string) (string, *SideEffects, error)

// Effects records a test's side effects. Share the pointer with your test doubles:
// effects.DB("orders", 1), effects.Event("OrderPlaced"), ... It is safe for concurrent use.
// A requirement test that calls neither Verify() nor AssertNone() is verified
// automatically when it ends.
type Effects struct {
	mu       sync.Mutex
	recorded Recorded
	resolve  resolver
	def      string
	verified bool
}

// NewEffects returns an empty recorder that is not attached to a spec.
func NewEffects() *Effects { return &Effects{} }

func (e *Effects) with(f func(r *Recorded)) {
	e.mu.Lock()
	defer e.mu.Unlock()
	f(&e.recorded)
}

// DB records a change to table: a row delta (any integer) or a word (a string).
func (e *Effects) DB(table string, change any) {
	var c DBChange
	switch v := change.(type) {
	case int:
		c.Rows = int64(v)
	case int8:
		c.Rows = int64(v)
	case int16:
		c.Rows = int64(v)
	case int32:
		c.Rows = int64(v)
	case int64:
		c.Rows = v
	case uint:
		c.Rows = int64(v)
	case uint8:
		c.Rows = int64(v)
	case uint16:
		c.Rows = int64(v)
	case uint32:
		c.Rows = int64(v)
	case uint64:
		c.Rows = int64(v)
	case string:
		c = DBChange{Word: v, IsWord: true}
	default:
		panic(fmt.Sprintf("Effects.DB(%q, %v): the change must be an integer or a string", table, change))
	}
	e.with(func(r *Recorded) { r.DB = append(r.DB, TableChange{table, c}) })
}

// Event records an emitted event.
func (e *Effects) Event(name string) {
	e.with(func(r *Recorded) { r.Events = append(r.Events, name) })
}

// Call records a call to an external service.
func (e *Effects) Call(service, operation string) {
	e.with(func(r *Recorded) { r.Calls = append(r.Calls, ServiceCall{service, operation}) })
}

// CacheSet records a cache write.
func (e *Effects) CacheSet(key string) {
	e.with(func(r *Recorded) { r.CacheWrites = append(r.CacheWrites, key) })
}

// CacheInvalidated records a cache invalidation.
func (e *Effects) CacheInvalidated(key string) {
	e.with(func(r *Recorded) { r.CacheInvalidations = append(r.CacheInvalidations, key) })
}

// Clear forgets everything recorded so far (call it after a test's setup). It does not
// forget that Verify or AssertNone was called.
func (e *Effects) Clear() {
	e.with(func(r *Recorded) { *r = Recorded{} })
}

// Recorded returns a copy of everything recorded so far.
func (e *Effects) Recorded() Recorded {
	var out Recorded
	e.with(func(r *Recorded) {
		out = Recorded{
			DB:                 append([]TableChange(nil), r.DB...),
			Events:             append([]string(nil), r.Events...),
			Calls:              append([]ServiceCall(nil), r.Calls...),
			CacheWrites:        append([]string(nil), r.CacheWrites...),
			CacheInvalidations: append([]string(nil), r.CacheInvalidations...),
		}
	})
	return out
}

// IsEmpty reports whether nothing was recorded.
func (e *Effects) IsEmpty() bool {
	return len(Compare(&SideEffects{}, e.Recorded())) == 0
}

// Verified reports whether the test checked the recording (Verify, VerifyFor or AssertNone).
func (e *Effects) Verified() bool {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.verified
}

func (e *Effects) markVerified() {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.verified = true
}

// AssertNone fails if anything at all was recorded (e.g. at the end of a failure path).
func (e *Effects) AssertNone() error {
	e.markVerified()
	problems := Compare(&SideEffects{}, e.Recorded())
	if len(problems) == 0 {
		return nil
	}
	return failf("expected no side effects:\n  - %s", strings.Join(problems, "\n  - "))
}

// Verify checks the recording against the side effects of the requirement the test is
// registered for: everything declared happened, nothing undeclared happened.
func (e *Effects) Verify() error {
	e.markVerified()
	if e.def == "" {
		return failf("Verify() needs a requirement: register the test for exactly one " +
			"requirement, or call VerifyFor(\"FR-001\")")
	}
	return e.VerifyFor(e.def)
}

// VerifyFor checks the recording against the side effects of requirement.
func (e *Effects) VerifyFor(requirement string) error {
	e.markVerified()
	if e.resolve == nil {
		return failf("this Effects is not attached to a spec; use ctx.Effects() in spec tests")
	}
	id, expected, err := e.resolve(requirement)
	if err != nil {
		return &Failure{Message: err.Error()}
	}
	if expected == nil {
		return failf("%s does not specify side effects. Add side_effects to the spec "+
			"(use {} if there must be none).", id)
	}
	return e.check(id, expected, "")
}

// autoVerified is the note of the check run after a test that did not verify.
const autoVerified = "checked after the test, which did not call Verify() or AssertNone()"

// autoVerify checks the recording against each requirement (in order) that declares
// side effects, unless the test already checked it. The first mismatch is returned.
func (e *Effects) autoVerify(requirements []string) error {
	if e.Verified() || e.resolve == nil {
		return nil
	}
	for _, requirement := range requirements {
		id, expected, err := e.resolve(requirement)
		if err != nil {
			return &Failure{Message: err.Error()}
		}
		if expected == nil {
			continue
		}
		if err := e.check(id, expected, " ("+autoVerified+")"); err != nil {
			return err
		}
	}
	return nil
}

func (e *Effects) check(id string, expected *SideEffects, note string) error {
	problems := Compare(expected, e.Recorded())
	if len(problems) == 0 {
		return nil
	}
	return failf("side effects do not match %s%s:\n  - %s", id, note, strings.Join(problems, "\n  - "))
}

var placeholder = regexp.MustCompile(`\{[^{}]+\}`)

// keyPattern: "cart:{customer_id}" matches "cart:42".
func keyPattern(key string) *regexp.Regexp {
	parts := placeholder.Split(key, -1)
	for i, p := range parts {
		parts[i] = regexp.QuoteMeta(p)
	}
	return regexp.MustCompile("^" + strings.Join(parts, ".+?") + "$")
}

// asInt returns a JSON number that is a whole number as an int64.
func asInt(v any) (int64, bool) {
	switch n := v.(type) {
	case float64:
		if n == math.Trunc(n) && !math.IsInf(n, 0) {
			return int64(n), true
		}
	case json.Number:
		i, err := n.Int64()
		return i, err == nil
	case int:
		return int64(n), true
	case int64:
		return n, true
	}
	return 0, false
}

func jsonText(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	b, err := json.Marshal(v)
	if err != nil {
		return fmt.Sprint(v)
	}
	return string(b)
}

func contains[T comparable](list []T, v T) bool {
	for _, x := range list {
		if x == v {
			return true
		}
	}
	return false
}

func sortedUnique(list []string) []string {
	out := append([]string(nil), list...)
	sort.Strings(out)
	unique := out[:0]
	for i, v := range out {
		if i == 0 || v != out[i-1] {
			unique = append(unique, v)
		}
	}
	return unique
}

// Compare returns the problems found comparing a recording with declared side effects
// (empty if they match).
func Compare(expected *SideEffects, recorded Recorded) []string {
	problems := []string{}

	type tableChanges struct {
		table   string
		changes []DBChange
	}
	var byTable []tableChanges
	for _, tc := range recorded.DB {
		found := false
		for i := range byTable {
			if byTable[i].table == tc.Table {
				byTable[i].changes = append(byTable[i].changes, tc.Change)
				found = true
				break
			}
		}
		if !found {
			byTable = append(byTable, tableChanges{tc.Table, []DBChange{tc.Change}})
		}
	}
	for _, table := range expected.DB.Keys {
		want := expected.DB.Values[table]
		position := -1
		for i, t := range byTable {
			if t.table == table {
				position = i
				break
			}
		}
		if position < 0 {
			problems = append(problems, fmt.Sprintf(
				"expected a change to `%s` (%s), none recorded", table, jsonText(want)))
			continue
		}
		got := byTable[position].changes
		byTable = append(byTable[:position], byTable[position+1:]...)
		if wantRows, ok := asInt(want); ok {
			var delta int64
			for _, c := range got {
				if !c.IsWord {
					delta += c.Rows
				}
			}
			if delta != wantRows {
				problems = append(problems, fmt.Sprintf(
					"`%s`: expected %+d rows, recorded %+d", table, wantRows, delta))
			}
		}
	}
	for _, t := range byTable {
		shown := make([]string, len(t.changes))
		for i, c := range t.changes {
			shown[i] = c.String()
		}
		problems = append(problems, fmt.Sprintf(
			"undeclared change to `%s`: %s", t.table, strings.Join(shown, ", ")))
	}

	emitted := map[string]int{}
	for _, name := range recorded.Events {
		emitted[name]++
	}
	declaredEvents := map[string]bool{}
	for _, event := range expected.Events {
		declaredEvents[event.Name] = true
		got := emitted[event.Name]
		switch {
		case got == 0:
			problems = append(problems, fmt.Sprintf("expected event `%s`, not emitted", event.Name))
		case event.Count != nil && got != *event.Count:
			problems = append(problems, fmt.Sprintf(
				"event `%s`: expected %d, emitted %d", event.Name, *event.Count, got))
		}
	}
	var undeclared []string
	for _, name := range recorded.Events {
		if !declaredEvents[name] {
			undeclared = append(undeclared, name)
		}
	}
	for _, name := range sortedUnique(undeclared) {
		problems = append(problems, fmt.Sprintf("undeclared event `%s`", name))
	}

	made := map[ServiceCall]int{}
	for _, c := range recorded.Calls {
		made[c]++
	}
	declaredCalls := map[ServiceCall]*int{}
	var declared []ServiceCall
	for _, c := range expected.ExternalCalls {
		key := ServiceCall{c.Service, c.Operation}
		if _, seen := declaredCalls[key]; !seen {
			declared = append(declared, key)
		}
		declaredCalls[key] = c.Count
	}
	sort.Slice(declared, func(i, j int) bool {
		if declared[i].Service != declared[j].Service {
			return declared[i].Service < declared[j].Service
		}
		return declared[i].Operation < declared[j].Operation
	})
	for _, c := range declared {
		name := c.Service + "." + c.Operation
		got, count := made[c], declaredCalls[c]
		switch {
		case got == 0:
			problems = append(problems, fmt.Sprintf("expected external call `%s`, not made", name))
		case count != nil && got != *count:
			problems = append(problems, fmt.Sprintf(
				"external call `%s`: expected %d, made %d", name, *count, got))
		}
	}
	var extra []ServiceCall
	for _, c := range recorded.Calls {
		if _, ok := declaredCalls[c]; !ok && !contains(extra, c) {
			extra = append(extra, c)
		}
	}
	sort.Slice(extra, func(i, j int) bool {
		if extra[i].Service != extra[j].Service {
			return extra[i].Service < extra[j].Service
		}
		return extra[i].Operation < extra[j].Operation
	})
	for _, c := range extra {
		problems = append(problems, fmt.Sprintf("undeclared external call `%s.%s`", c.Service, c.Operation))
	}

	caches := []struct {
		label    string
		declared []string
		got      []string
	}{
		{"cache write", expected.CacheSet, recorded.CacheWrites},
		{"cache invalidation", expected.CacheInvalidated, recorded.CacheInvalidations},
	}
	for _, cache := range caches {
		patterns := make([]*regexp.Regexp, len(cache.declared))
		for i, key := range cache.declared {
			patterns[i] = keyPattern(key)
		}
		for i, pattern := range patterns {
			matched := false
			for _, g := range cache.got {
				if pattern.MatchString(g) {
					matched = true
					break
				}
			}
			if !matched {
				problems = append(problems, fmt.Sprintf(
					"expected %s `%s`, none recorded", cache.label, cache.declared[i]))
			}
		}
		for _, key := range cache.got {
			matched := false
			for _, pattern := range patterns {
				if pattern.MatchString(key) {
					matched = true
					break
				}
			}
			if !matched {
				problems = append(problems, fmt.Sprintf("undeclared %s `%s`", cache.label, key))
			}
		}
	}

	return problems
}
