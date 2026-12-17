package sdd

// Interface guard: uses a command, a server, a message or a file the way its user does.
// The sdd command does the work, so that every language uses interfaces in the same way.

import (
	"encoding/json"
	"errors"
	"path/filepath"
)

// At says where an interface is. Every field is optional.
type At struct {
	// BaseURL is a server that the test started: "http://host:port", or "host:port" for gRPC.
	// Without it, sdd starts the server as tests/wiring.yaml says.
	BaseURL string
	// Directory is where the program works (default: a new one for each test). For a file, it
	// stands for the project directory, "~" and "/".
	Directory string
	// Environment is added to the environment of a command. A nil value removes a variable.
	Environment map[string]*string
	// Timeout is in seconds (default 60).
	Timeout float64
}

// Input is what the user gives: the arguments and options of a command, or the "path",
// "query", "headers" and "body" of a request...
type Input map[string]any

// Delivery is what the code of the feature takes in: a consumed event or a file it reads.
type Delivery struct {
	Path    string         `json:"path"`
	Payload any            `json:"payload"`
	Headers map[string]any `json:"headers"`
}

// Answer is what an interface answered. Check it with Expect.
type Answer struct {
	// Outcome is an exit code, an HTTP or gRPC status, "data", "accepted"...
	Outcome string
	// Error is the catalog ID of the error, if any.
	Error string
	// Observation holds what came back: "stdout", "body", "response", "content"...
	Observation map[string]any

	name    string
	spec    *Spec
	talk    *talk
	problem error // the interface was not used, or it broke its contract
}

// Expect requires an outcome ("409", "NOT_FOUND") or an error of the catalog ("ERR-002").
func (a *Answer) Expect(wanted string) (*Answer, error) {
	a.talk.checked(a)
	if a.problem != nil {
		return nil, a.talk.keep(a.problem)
	}
	got := a.Outcome
	if a.spec.Errors.Has(wanted) {
		got = a.Error
	}
	if got == wanted {
		return a, nil
	}
	shown := "outcome " + a.Outcome
	if a.Error != "" {
		shown += " (" + a.Error + ")"
	}
	observation, _ := json.Marshal(a.Observation)
	return nil, a.talk.keep(failf("`%s`: expected %s, got %s: %s", a.name, wanted, shown, observation))
}

// Err is the error of the catalog that the interface answered with, or nil. Return it
// from an authorization binding.
func (a *Answer) Err() error {
	if a.problem != nil {
		a.talk.checked(a)
		return a.talk.keep(a.problem)
	}
	if a.Error == "" {
		return nil
	}
	return errors.New(a.spec.Errors.Values[a.Error].Code)
}

// Text returns a text of the observation, such as "stdout".
func (a *Answer) Text(name string) string {
	s, _ := a.Observation[name].(string)
	return s
}

// Interface uses an interface and enforces its contract. Get one with
// ctx.Interface("name", sdd.At{...}).
type Interface struct {
	name     string
	contract *ContractSpec
	spec     *Spec
	at       At
	receive  func(Delivery) error
	used     func(outcome string)
	talk     *talk
}

// Receive sets the code that takes in what the feature reads: a consumed event (its
// Payload and Headers) or a file (its Path). An error is the outcome "rejected".
func (i *Interface) Receive(f func(Delivery) error) *Interface {
	copied := *i
	copied.receive = f
	return &copied
}

// Use uses the interface once. An outcome that the contract does not declare, or one that
// is not as declared, fails the test. Check the answer:
//
//	answer, err := placeOrder.Use(sdd.Input{"body": body}).Expect("201")
func (i *Interface) Use(input Input) *Answer {
	if input == nil {
		input = Input{}
	}
	seen, err := i.use(input)
	answer := &Answer{name: i.name, spec: i.spec, talk: i.talk, problem: err}
	if err == nil {
		i.used(seen.Outcome)
		answer.Outcome, answer.Error, answer.Observation = seen.Outcome, seen.Error, seen.Observation
	}
	return i.talk.add(answer)
}

func (i *Interface) use(input Input) (*told, error) {
	if i.contract.Mode != "deliver" {
		if i.receive != nil {
			return nil, failf("`%s` is a %s interface: sdd uses the real one, not a function",
				i.name, i.contract.Kind)
		}
		return i.ask("exchange", map[string]any{"input": input})
	}
	if i.receive == nil {
		return nil, failf("`%s`: give the code that reads the %s with Receive", i.name, i.contract.Kind)
	}
	prepared, err := i.ask("prepare", map[string]any{"input": input})
	if err != nil {
		return nil, err
	}
	judged := map[string]any{"refused": prepared.Refused}
	if err := protect(func() error { return i.receive(prepared.Given) }); err != nil {
		judged["error"], judged["message"] = ErrorCode(err), err.Error()
	}
	return i.ask("judge", judged)
}

func (i *Interface) ask(step string, request map[string]any) (*told, error) {
	options := map[string]any{}
	if i.at.BaseURL != "" {
		options["base_url"] = i.at.BaseURL
	}
	if i.at.Directory != "" {
		directory, err := filepath.Abs(i.at.Directory)
		if err != nil {
			return nil, err
		}
		options["directory"] = directory
	}
	if i.at.Environment != nil {
		options["environment"] = i.at.Environment
	}
	if i.at.Timeout != 0 {
		options["timeout"] = i.at.Timeout
	}
	request["contract"] = i.spec.Feature + ":" + i.name
	request["options"] = options
	return i.talk.ask(step, request)
}
