// The spec document produced by `sdd export` (the "IR"). The Python core validates
// specs; this side only reads what it needs.

#include "sdd/sdd.hpp"

namespace sdd::ir {

namespace {

template <class T>
const T* find_by(const std::vector<T>& items, const std::string& key, std::string T::*field) {
  for (const auto& item : items) {
    if (item.*field == key) return &item;
  }
  return nullptr;
}

std::vector<std::string> strings(const ordered& value) {
  std::vector<std::string> out;
  if (value.is_array()) {
    for (const auto& item : value) out.push_back(item.get<std::string>());
  } else if (value.is_string()) {
    out.push_back(value.get<std::string>());
  }
  return out;
}

std::string text(const ordered& object, const char* key) {
  auto it = object.find(key);
  return it != object.end() && it->is_string() ? it->get<std::string>() : std::string();
}

const ordered& member(const ordered& object, const char* key) {
  static const ordered empty = ordered::object();
  auto it = object.find(key);
  return it != object.end() && !it->is_null() ? *it : empty;
}

std::optional<double> number(const ordered& object, const char* key) {
  auto it = object.find(key);
  if (it == object.end() || !it->is_number()) return std::nullopt;
  return it->get<double>();
}

// A positive integer, or null for "at least once" (the spec's `any`).
Count count(const ordered& object) {
  auto it = object.find("count");
  if (it == object.end()) return 1;
  if (it->is_null()) return std::nullopt;
  return it->get<std::int64_t>();
}

SideEffects side_effects(const ordered& value) {
  SideEffects out;
  for (const auto& [table, change] : member(value, "db").items())
    out.db.emplace_back(table, json(change));
  for (const auto& event : member(value, "events")) {
    out.events.push_back({text(event, "name"), count(event)});
  }
  for (const auto& call : member(value, "external_calls")) {
    out.external_calls.push_back({text(call, "service"), text(call, "operation"), count(call)});
  }
  out.cache_set = strings(member(value, "cache_set"));
  out.cache_invalidated = strings(member(value, "cache_invalidated"));
  return out;
}

Spec spec(const std::string& source, const ordered& doc) {
  Spec s;
  s.source = source;
  s.feature = text(doc, "feature");
  s.title = text(doc, "title");
  for (const auto& [id, req] : member(doc, "requirements").items()) {
    Requirement r{id, text(req, "title"), std::nullopt};
    auto it = req.find("side_effects");
    if (it != req.end() && !it->is_null()) r.side_effects = side_effects(*it);
    s.requirements.push_back(std::move(r));
  }
  for (const auto& [name, c] : member(doc, "contracts").items()) {
    Contract contract{name, json(member(c, "input")), std::nullopt, strings(member(c, "raises"))};
    auto it = c.find("output");
    if (it != c.end() && !it->is_null()) contract.output = json(*it);
    s.contracts.push_back(std::move(contract));
  }
  for (const auto& [id, r] : member(doc, "rules").items()) {
    Rule rule{
        id, text(r, "title"), strings(member(r, "inputs")), strings(member(r, "outputs")), {}};
    for (const auto& row : member(r, "decision_table")) rule.decision_table.push_back(row);
    s.rules.push_back(std::move(rule));
  }
  for (const auto& [name, m] : member(doc, "states").items()) {
    StateMachine machine{name, strings(member(m, "initial")), {}};
    for (const auto& [from, to] : member(m, "transitions").items()) {
      machine.transitions.emplace_back(from, strings(to));
    }
    s.states.push_back(std::move(machine));
  }
  for (const auto& [id, e] : member(doc, "errors").items()) {
    s.errors.push_back({id, text(e, "title"), text(e, "code")});
  }
  const ordered& security = member(doc, "security");
  for (const auto& [role, contracts] : member(security, "authz").items()) {
    s.authz.emplace_back(role, strings(contracts));
  }
  auto denied = security.find("denied_error");
  if (denied != security.end() && denied->is_string()) s.denied_error = denied->get<std::string>();
  for (const auto& [contract, b] : member(doc, "performance").items()) {
    s.performance.push_back({contract, number(b, "p50_ms"), number(b, "p95_ms"),
                             number(b, "p99_ms"), number(b, "throughput_rps")});
  }
  return s;
}

}  // namespace

const std::vector<std::string>* StateMachine::allowed(const std::string& from) const {
  for (const auto& [source, targets] : transitions) {
    if (source == from) return &targets;
  }
  return nullptr;
}

const Requirement* Spec::requirement(const std::string& id) const {
  return find_by(requirements, id, &Requirement::id);
}
const Contract* Spec::contract(const std::string& name) const {
  return find_by(contracts, name, &Contract::name);
}
const Rule* Spec::rule(const std::string& id) const { return find_by(rules, id, &Rule::id); }
const StateMachine* Spec::state_machine(const std::string& name) const {
  return find_by(states, name, &StateMachine::name);
}
const ErrorDef* Spec::error(const std::string& id) const {
  return find_by(errors, id, &ErrorDef::id);
}
const Budget* Spec::budget(const std::string& contract) const {
  return find_by(performance, contract, &Budget::contract);
}

std::optional<std::string> Spec::error_id_for(const std::string& code) const {
  for (const auto& e : errors) {
    if (e.code == code || e.id == code) return e.id;
  }
  return std::nullopt;
}

bool Spec::error_matches(const std::string& error_id, const std::string& code) const {
  const ErrorDef* e = error(error_id);
  return e && (e->code == code || error_id == code);
}

std::vector<std::shared_ptr<const Spec>> parse(const std::string& document) {
  ordered doc;
  try {
    doc = ordered::parse(document);
  } catch (const std::exception& e) {
    throw ConfigError(std::string("invalid spec document: ") + e.what());
  }
  auto version = doc.find("sdd_ir");
  int found = version != doc.end() && version->is_number_integer() ? version->get<int>() : -1;
  if (found != IR_VERSION) {
    throw ConfigError("spec document version " + std::to_string(found) +
                      " is not supported (expected " + std::to_string(IR_VERSION) +
                      "); use the sdd CLI that matches this runtime");
  }
  std::vector<std::shared_ptr<const Spec>> specs;
  try {
    for (const auto& entry : member(doc, "specs")) {
      specs.push_back(
          std::make_shared<const Spec>(spec(text(entry, "source"), member(entry, "spec"))));
    }
  } catch (const nlohmann::json::exception& e) {
    throw ConfigError(std::string("invalid spec document: ") + e.what());
  }
  return specs;
}

}  // namespace sdd::ir
