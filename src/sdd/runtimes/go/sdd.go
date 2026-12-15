// Package sdd is the Go runtime for sdd specs.
//
// Specs are written in YAML and validated by the `sdd` CLI; this package reads them
// (through `sdd export`) and turns them into tests. Use it from a test:
//
//	func TestSpec(t *testing.T) {
//		sdd.New().
//			Specs("spec").
//			Strict(true).
//			Rule("BR-001", func(row *sdd.Row) (any, error) {
//				status, err := approve(row.Int("total_cents"))
//				return map[string]any{"status": status}, err
//			}).
//			StateMachine("order", orderLifecycle{}).
//			Performance("place_order", func() func() { svc := setup(); return func() { svc.PlaceOrder(...) } }).
//			Authorization("place_order", func(role string, effects *sdd.Effects) error { return placeAs(role, effects) }).
//			Test("FR-001", "place_order_for_in_stock_items", placeOrderForInStockItems).
//			Run(t)
//	}
//
// Errors are matched to the spec's error catalog by code: return an error with a
// `Code() string` method giving the error's `code` (e.g. "CART_EMPTY"), or an error
// whose message is the code (errors.New("CART_EMPTY")).
package sdd

import (
	"errors"
	"fmt"
)

// Failure is a spec violation found by a guard, a generated test or the effects recorder.
type Failure struct{ Message string }

func (f *Failure) Error() string { return f.Message }

func failf(format string, args ...any) error {
	return &Failure{Message: fmt.Sprintf(format, args...)}
}

// ErrorCoder is an error that knows its spec error code (e.g. "CART_EMPTY") or ID ("ERR-001").
type ErrorCoder interface {
	Code() string
}

// ErrorCode is the code of err used to match the spec's error catalog: the Code() of the
// first error in its chain that has one, otherwise its message.
func ErrorCode(err error) string {
	var coder ErrorCoder
	if errors.As(err, &coder) {
		return coder.Code()
	}
	return err.Error()
}

// StateMachine binds a spec state machine to your code. Every (from, to) pair is tried:
// allowed transitions must succeed, all others must fail without changing the state.
type StateMachine interface {
	// Start returns an entity in state (a pointer, so that Apply can change it).
	Start(state string) any
	// Apply attempts the transition; it returns an error if it is refused.
	Apply(entity any, target string) error
	// State is the entity's current state.
	State(entity any) string
}

// Machine implements StateMachine with functions over a typed entity E (usually a pointer).
type Machine[E any] struct {
	StartFn func(state string) E
	ApplyFn func(entity E, target string) error
	StateFn func(entity E) string
}

func (m Machine[E]) Start(state string) any                { return m.StartFn(state) }
func (m Machine[E]) Apply(entity any, target string) error { return m.ApplyFn(entity.(E), target) }
func (m Machine[E]) State(entity any) string               { return m.StateFn(entity.(E)) }
