package sdd

import (
	"encoding/json"
	"reflect"
	"testing"
)

func expectedEffects(t *testing.T) *SideEffects {
	t.Helper()
	var se SideEffects
	err := json.Unmarshal([]byte(`{
		"db": {"orders": 1, "carts": "emptied"},
		"events": [{"name": "OrderPlaced", "count": 1}],
		"external_calls": [{"service": "inventory", "operation": "reserve", "count": null}],
		"cache_invalidated": ["cart:{customer_id}"]
	}`), &se)
	if err != nil {
		t.Fatal(err)
	}
	return &se
}

func TestMatchingEffectsHaveNoProblems(t *testing.T) {
	effects := NewEffects()
	effects.DB("orders", 1)
	effects.DB("carts", "emptied")
	effects.Event("OrderPlaced")
	effects.Call("inventory", "reserve")
	effects.Call("inventory", "reserve")
	effects.CacheInvalidated("cart:42")
	if problems := Compare(expectedEffects(t), effects.Recorded()); len(problems) != 0 {
		t.Fatalf("unexpected problems: %q", problems)
	}
}

func TestMissingWrongAndUndeclaredEffectsAreReported(t *testing.T) {
	effects := NewEffects()
	effects.DB("orders", 2)
	effects.DB("audit", 1)
	effects.Call("mailer", "send")
	effects.CacheInvalidated("cart:1")
	effects.CacheInvalidated("session:1")
	problems := Compare(expectedEffects(t), effects.Recorded())
	for _, wanted := range []string{
		"`orders`: expected +1 rows, recorded +2",
		"expected a change to `carts` (emptied), none recorded",
		"undeclared change to `audit`: 1",
		"expected event `OrderPlaced`, not emitted",
		"expected external call `inventory.reserve`, not made",
		"undeclared external call `mailer.send`",
		"undeclared cache invalidation `session:1`",
	} {
		if !contains(problems, wanted) {
			t.Errorf("missing %q in %q", wanted, problems)
		}
	}
}

func countedEffects(t *testing.T) *SideEffects {
	t.Helper()
	var se SideEffects
	err := json.Unmarshal([]byte(`{
		"events": [
			{"name": "Placed", "count": 2},
			{"name": "Seen", "count": null},
			{"name": "Once", "count": 1}
		],
		"external_calls": [
			{"service": "payments", "operation": "charge", "count": 1},
			{"service": "mailer", "operation": "send", "count": null},
			{"service": "audit", "operation": "log", "count": 3}
		]
	}`), &se)
	if err != nil {
		t.Fatal(err)
	}
	return &se
}

func TestEventAndCallCounts(t *testing.T) {
	effects := NewEffects()
	for _, name := range []string{"Placed", "Placed", "Placed", "Seen", "Seen", "Seen", "Once", "Once", "Zed", "Zed", "Extra"} {
		effects.Event(name)
	}
	effects.Call("payments", "charge")
	effects.Call("payments", "charge")
	effects.Call("mailer", "send")
	effects.Call("mailer", "send")
	effects.Call("zeta", "go")
	effects.Call("alpha", "go")
	effects.Call("alpha", "go")
	got := Compare(countedEffects(t), effects.Recorded())
	want := []string{
		"event `Placed`: expected 2, emitted 3",
		"event `Once`: expected 1, emitted 2",
		"undeclared event `Extra`",
		"undeclared event `Zed`",
		"expected external call `audit.log`, not made",
		"external call `payments.charge`: expected 1, made 2",
		"undeclared external call `alpha.go`",
		"undeclared external call `zeta.go`",
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got  %q\nwant %q", got, want)
	}

	exact := NewEffects()
	exact.Event("Placed")
	exact.Event("Placed")
	exact.Event("Seen")
	exact.Event("Once")
	exact.Call("payments", "charge")
	exact.Call("mailer", "send")
	for i := 0; i < 3; i++ {
		exact.Call("audit", "log")
	}
	if problems := Compare(countedEffects(t), exact.Recorded()); len(problems) != 0 {
		t.Fatalf("unexpected problems: %q", problems)
	}
}

func TestVerifyAndAssertNoneMarkTheRecorder(t *testing.T) {
	effects := NewEffects()
	if effects.Verified() {
		t.Fatal("a new recorder is not verified")
	}
	_ = effects.Verify() // fails (no requirement), still counts
	effects.Clear()
	if !effects.Verified() {
		t.Fatal("Verify() should mark the recorder, and Clear() keep the mark")
	}
	other := NewEffects()
	other.Event("X")
	if err := other.AssertNone(); err == nil || !other.Verified() {
		t.Fatalf("AssertNone: err %v, verified %v", err, other.Verified())
	}
}

func TestSharedRecorderAndClear(t *testing.T) {
	effects := NewEffects()
	double := effects // test doubles share the pointer
	double.Event("Seen")
	if effects.IsEmpty() {
		t.Fatal("expected the event to be recorded")
	}
	if err := effects.AssertNone(); err == nil {
		t.Fatal("AssertNone should fail")
	}
	effects.Clear()
	if err := effects.AssertNone(); err != nil {
		t.Fatal(err)
	}
}

func TestVerifyNeedsASpec(t *testing.T) {
	if err := NewEffects().Verify(); err == nil {
		t.Fatal("Verify without a requirement should fail")
	}
}

func TestMapKeepsKeyOrder(t *testing.T) {
	var m Map[int]
	if err := json.Unmarshal([]byte(`{"b": 1, "a": 2, "c": 3}`), &m); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(m.Keys, []string{"b", "a", "c"}) || m.Values["a"] != 2 {
		t.Fatalf("got %v", m)
	}
}
