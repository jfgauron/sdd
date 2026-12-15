package sdd

// The spec document produced by `sdd export` (the "IR"). The Python core validates
// specs; this side only reads what it needs.

import (
	"bytes"
	"encoding/json"
	"fmt"
)

// IRVersion is the version of the `sdd export` document this runtime reads.
const IRVersion = 2

// Map is a JSON object that keeps the order of its keys.
type Map[V any] struct {
	Keys   []string
	Values map[string]V
}

// Get returns the value for key and whether it is present.
func (m Map[V]) Get(key string) (V, bool) {
	v, ok := m.Values[key]
	return v, ok
}

// Has reports whether key is present.
func (m Map[V]) Has(key string) bool {
	_, ok := m.Values[key]
	return ok
}

// Len is the number of keys.
func (m Map[V]) Len() int { return len(m.Keys) }

// UnmarshalJSON reads a JSON object, keeping the key order.
func (m *Map[V]) UnmarshalJSON(data []byte) error {
	m.Keys = nil
	m.Values = map[string]V{}
	if bytes.Equal(bytes.TrimSpace(data), []byte("null")) {
		return nil
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	tok, err := dec.Token()
	if err != nil {
		return err
	}
	if delim, ok := tok.(json.Delim); !ok || delim != '{' {
		return fmt.Errorf("expected a JSON object, got %v", tok)
	}
	for dec.More() {
		tok, err := dec.Token()
		if err != nil {
			return err
		}
		key := tok.(string)
		var value V
		if err := dec.Decode(&value); err != nil {
			return fmt.Errorf("%s: %w", key, err)
		}
		if _, seen := m.Values[key]; !seen {
			m.Keys = append(m.Keys, key)
		}
		m.Values[key] = value
	}
	_, err = dec.Token()
	return err
}

// IR is the whole exported document.
type IR struct {
	SddIR int         `json:"sdd_ir"`
	Specs []SpecEntry `json:"specs"`
}

// SpecEntry is one spec file.
type SpecEntry struct {
	Source string `json:"source"`
	Spec   *Spec  `json:"spec"`
}

// Spec is one feature's spec.
type Spec struct {
	Feature      string                `json:"feature"`
	Title        string                `json:"title"`
	Requirements Map[Requirement]      `json:"requirements"`
	Contracts    Map[*ContractSpec]    `json:"contracts"`
	Rules        Map[Rule]             `json:"rules"`
	States       Map[StateMachineSpec] `json:"states"`
	Errors       Map[ErrorDef]         `json:"errors"`
	Security     Security              `json:"security"`
	Performance  Map[Budget]           `json:"performance"`
}

// Requirement is a functional requirement.
type Requirement struct {
	Title       string       `json:"title"`
	SideEffects *SideEffects `json:"side_effects"`
}

// SideEffects is what a requirement declares it changes.
type SideEffects struct {
	DB               Map[any]       `json:"db"`
	Events           []EventEffect  `json:"events"`
	ExternalCalls    []ExternalCall `json:"external_calls"`
	CacheSet         []string       `json:"cache_set"`
	CacheInvalidated []string       `json:"cache_invalidated"`
}

// EventEffect is an event that must be emitted Count times (nil Count: at least once).
type EventEffect struct {
	Name  string `json:"name"`
	Count *int   `json:"count"`
}

// ExternalCall is a call to another service, made Count times (nil Count: at least once).
type ExternalCall struct {
	Service   string `json:"service"`
	Operation string `json:"operation"`
	Count     *int   `json:"count"`
}

// ContractSpec is a contract's schemas and declared errors.
type ContractSpec struct {
	Input  json.RawMessage `json:"input"`
	Output json.RawMessage `json:"output"`
	Raises []string        `json:"raises"`
}

// Rule is a business rule with its decision table.
type Rule struct {
	Title         string           `json:"title"`
	Inputs        []string         `json:"inputs"`
	Outputs       []string         `json:"outputs"`
	DecisionTable []map[string]any `json:"decision_table"`
}

// StateMachineSpec is a state machine: allowed targets per source state.
type StateMachineSpec struct {
	Transitions Map[[]string] `json:"transitions"`
}

// ErrorDef is an entry of the error catalog.
type ErrorDef struct {
	Title string `json:"title"`
	Code  string `json:"code"`
}

// Security holds the authorization matrix (role -> contracts).
type Security struct {
	Authz       Map[[]string] `json:"authz"`
	DeniedError string        `json:"denied_error"`
}

// Budget is a performance budget.
type Budget struct {
	P50Ms         *float64 `json:"p50_ms"`
	P95Ms         *float64 `json:"p95_ms"`
	P99Ms         *float64 `json:"p99_ms"`
	ThroughputRps *float64 `json:"throughput_rps"`
}

// ErrorIDFor returns the catalog ID for an error code ("CART_EMPTY") or an ID ("ERR-001").
func (s *Spec) ErrorIDFor(code string) (string, bool) {
	for _, id := range s.Errors.Keys {
		if s.Errors.Values[id].Code == code || id == code {
			return id, true
		}
	}
	return "", false
}

// ErrorMatches reports whether code is the code (or the ID) of error errorID.
func (s *Spec) ErrorMatches(errorID, code string) bool {
	e, ok := s.Errors.Get(errorID)
	return ok && (e.Code == code || errorID == code)
}
