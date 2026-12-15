package sdd

// Contract guard: validates inputs, outputs and errors against a spec contract.

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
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
}

func newContract(spec *Spec, name string) (*Contract, error) {
	c, ok := spec.Contracts.Get(name)
	if !ok {
		return nil, failf("unknown contract `%s` in %s", name, spec.Feature)
	}
	return &Contract{name: name, contract: c, spec: spec}, nil
}

// Name is the contract's name.
func (c *Contract) Name() string { return c.name }

// Call validates input, calls f(input) and validates its output. An error result fails
// the test (use ExpectError when an error is expected).
func Call[I, O any](c *Contract, input I, f func(I) (O, error)) (O, error) {
	var zero O
	if err := c.CheckInput(input); err != nil {
		return zero, err
	}
	value, err := f(input)
	if err != nil {
		id, problem := c.declared(err)
		if problem != nil {
			return zero, problem
		}
		return zero, failf("`%s` failed with %s (%s): %v", c.name, id, ErrorCode(err), err)
	}
	if err := c.CheckOutput(value); err != nil {
		return zero, err
	}
	return value, nil
}

// ExpectError validates input, calls f(input) and requires it to fail with errorID.
func ExpectError[I, O any](c *Contract, errorID string, input I, f func(I) (O, error)) error {
	expected, ok := c.spec.Errors.Get(errorID)
	if !ok {
		return failf("unknown error %s", errorID)
	}
	if err := c.CheckInput(input); err != nil {
		return err
	}
	_, err := f(input)
	if err == nil {
		return failf("expected %s (%s), but `%s` succeeded", errorID, expected.Code, c.name)
	}
	id, problem := c.declared(err)
	if problem != nil {
		return problem
	}
	if id != errorID {
		return failf("expected %s (%s), got %s (%s): %v", errorID, expected.Code, id, ErrorCode(err), err)
	}
	return nil
}

// CheckInput validates a value against the contract's input schema.
func (c *Contract) CheckInput(input any) error {
	return validateRaw(c.contract.Input, input, c.name+" input")
}

// CheckOutput validates a value against the contract's output schema (if it has one).
func (c *Contract) CheckOutput(output any) error {
	return validateRaw(c.contract.Output, output, c.name+" output")
}

// CheckError returns the catalog ID of err, or a failure if the error is not in the
// catalog or not declared in the contract's raises.
func (c *Contract) CheckError(err error) (string, error) {
	return c.declared(err)
}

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
