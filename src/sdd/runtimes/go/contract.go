package sdd

// Contract guard: validates inputs, outputs and errors against a spec contract.

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"path/filepath"
	"sort"
	"strings"
	"sync"

	"github.com/santhosh-tekuri/jsonschema/v6"
	"golang.org/x/text/language"
	"golang.org/x/text/message"
)

// Contract calls an implementation and enforces its contract. Get one with
// ctx.Contract("name"), then use Call and ExpectError.
type Contract struct {
	name     string
	contract *ContractSpec
	spec     *Spec
	used     func(outcome string)
	talk     *talk
	at       string
}

func newContract(spec *Spec, name string, used func(outcome string), talk *talk) (*Contract, error) {
	c, ok := spec.Contracts.Get(name)
	if !ok {
		return nil, failf("unknown contract `%s` in %s", name, spec.Feature)
	}
	if c.Mode != "call" {
		return nil, failf("contract `%s` is a %s interface, not a function: use Interface(%q, sdd.At{...})",
			name, c.Kind, name)
	}
	return &Contract{name: name, contract: c, spec: spec, used: used, talk: talk}, nil
}

// Name is the contract's name.
func (c *Contract) Name() string { return c.name }

// In sets the directory that the code works in: its files are compared with the spec by
// their names there. The default is a new directory of sdd.
func (c *Contract) In(directory string) *Contract {
	copied := *c
	copied.at = directory
	return &copied
}

// run calls f while sdd looks at what leaves the process.
func run[I, O any](c *Contract, input I, f func(I) (O, error)) (value O, err error, problem error) {
	if problem = validateRaw(c.contract.Input, input, c.name+" input"); problem != nil {
		return
	}
	c.used("")
	asked := func() map[string]any {
		found := map[string]any{"contract": c.spec.Feature + ":" + c.name, "options": map[string]any{}}
		if c.at != "" {
			directory, _ := filepath.Abs(c.at)
			found["options"] = map[string]any{"directory": directory}
		}
		return found
	}
	if _, problem = c.talk.ask("begin", asked()); problem != nil {
		return
	}
	failed := true
	defer func() { // also after a panic
		end := asked()
		end["failed"] = failed
		if _, wrong := c.talk.ask("end", end); wrong != nil && problem == nil {
			problem = wrong
		}
	}()
	value, err = f(input)
	failed = err != nil
	return
}

// Call validates input, calls f(input) and validates its output. An error result fails
// the test (use ExpectError when an error is expected).
func Call[I, O any](c *Contract, input I, f func(I) (O, error)) (O, error) {
	var zero O
	value, err, problem := run(c, input, f)
	if problem != nil {
		return zero, c.talk.keep(problem)
	}
	if err != nil {
		id, problem := c.declared(err)
		if problem != nil {
			return zero, c.talk.keep(problem)
		}
		return zero, &declaredError{fmt.Sprintf("`%s` failed with %s (%s): %v", c.name, id, ErrorCode(err), err), err}
	}
	if err := validateRaw(c.contract.Output, value, c.name+" output"); err != nil {
		return zero, c.talk.keep(err)
	}
	return value, nil
}

// declaredError is an error of the catalog: an authorization binding can return it.
type declaredError struct {
	message string
	err     error
}

func (e *declaredError) Error() string { return e.message }
func (e *declaredError) Code() string  { return ErrorCode(e.err) }
func (e *declaredError) Unwrap() error { return e.err }

// ExpectError validates input, calls f(input) and requires it to fail with errorID.
func ExpectError[I, O any](c *Contract, errorID string, input I, f func(I) (O, error)) error {
	expected, ok := c.spec.Errors.Get(errorID)
	if !ok {
		return c.talk.keep(failf("unknown error %s", errorID))
	}
	_, err, problem := run(c, input, f)
	if problem != nil {
		return c.talk.keep(problem)
	}
	if err == nil {
		return c.talk.keep(failf("expected %s (%s), but `%s` succeeded", errorID, expected.Code, c.name))
	}
	id, problem := c.declared(err)
	if problem != nil {
		return c.talk.keep(problem)
	}
	if id != errorID {
		return c.talk.keep(failf("expected %s (%s), got %s (%s): %v", errorID, expected.Code, id, ErrorCode(err), err))
	}
	return nil
}

// declared returns the catalog ID of err, or a failure if the error is not in the catalog or
// not declared in the contract's raises.
func (c *Contract) declared(err error) (string, error) {
	code := ErrorCode(err)
	id, ok := c.spec.ErrorIDFor(code)
	if !ok {
		return "", failf("`%s` returned error code %q (%v), which is not in the spec's error catalog",
			c.name, code, err)
	}
	if !contains(c.contract.Raises, id) {
		return "", failf("`%s` returned %s (%s), which the contract does not declare in raises",
			c.name, id, code)
	}
	return id, nil
}

var (
	schemaCache sync.Map // schema text -> *jsonschema.Schema or error
	printer     = message.NewPrinter(language.English)
)

func compile(schema []byte) (*jsonschema.Schema, error) {
	key := string(schema)
	if cached, ok := schemaCache.Load(key); ok {
		if s, ok := cached.(*jsonschema.Schema); ok {
			return s, nil
		}
		return nil, cached.(error)
	}
	s, err := func() (*jsonschema.Schema, error) {
		doc, err := jsonschema.UnmarshalJSON(bytes.NewReader(schema))
		if err != nil {
			return nil, err
		}
		compiler := jsonschema.NewCompiler()
		compiler.DefaultDraft(jsonschema.Draft2020)
		compiler.AssertFormat()
		if err := compiler.AddResource("sdd://contract.json", doc); err != nil {
			return nil, err
		}
		return compiler.Compile("sdd://contract.json")
	}()
	if err != nil {
		schemaCache.Store(key, err)
		return nil, err
	}
	schemaCache.Store(key, s)
	return s, nil
}

func validateRaw(schema json.RawMessage, value any, what string) error {
	trimmed := bytes.TrimSpace(schema)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		return nil
	}
	return Validate(trimmed, value, what)
}

// Validate checks value (converted to JSON) against a JSON Schema (draft 2020-12,
// formats included).
func Validate(schema []byte, value any, what string) error {
	compiled, err := compile(schema)
	if err != nil {
		return failf("%s: invalid schema: %v", what, err)
	}
	data, err := json.Marshal(value)
	if err != nil {
		return failf("cannot serialize %s: %v", what, err)
	}
	instance, err := jsonschema.UnmarshalJSON(bytes.NewReader(data))
	if err != nil {
		return failf("cannot serialize %s: %v", what, err)
	}
	err = compiled.Validate(instance)
	if err == nil {
		return nil
	}
	var verr *jsonschema.ValidationError
	if !errors.As(err, &verr) {
		return failf("%s: %v", what, err)
	}
	var problems []string
	var walk func(e *jsonschema.ValidationError)
	walk = func(e *jsonschema.ValidationError) {
		if len(e.Causes) == 0 {
			path := strings.Join(e.InstanceLocation, "/")
			if path == "" {
				path = "<root>"
			}
			problems = append(problems, fmt.Sprintf("%s: %s", path, e.ErrorKind.LocalizedString(printer)))
		}
		for _, cause := range e.Causes {
			walk(cause)
		}
	}
	walk(verr)
	sort.Strings(problems)
	return failf("%s violates its schema:\n  - %s", what, strings.Join(problems, "\n  - "))
}
