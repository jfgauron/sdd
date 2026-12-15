// Side-effect recorder, checked against a requirement's `side_effects`.

#include <algorithm>
#include <map>
#include <mutex>
#include <regex>
#include <set>

#include "sdd/sdd.hpp"

namespace sdd {

struct Effects::State {
  std::mutex mutex;
  Recorded recorded;
  Resolver resolver;
  std::optional<std::string> default_requirement;
  bool verified = false;
};

Effects::Effects() : state_(std::make_shared<State>()) {}

Effects::Effects(Resolver resolver, std::optional<std::string> default_requirement)
    : state_(std::make_shared<State>()) {
  state_->resolver = std::move(resolver);
  state_->default_requirement = std::move(default_requirement);
}

#define SDD_LOCKED std::lock_guard<std::mutex> lock(state_->mutex)

void Effects::db(const std::string& table, std::int64_t rows) const {
  SDD_LOCKED;
  state_->recorded.db.emplace_back(table, rows);
}
void Effects::db(const std::string& table, const std::string& word) const {
  SDD_LOCKED;
  state_->recorded.db.emplace_back(table, word);
}
void Effects::event(const std::string& name) const {
  SDD_LOCKED;
  state_->recorded.events.push_back(name);
}
void Effects::call(const std::string& service, const std::string& operation) const {
  SDD_LOCKED;
  state_->recorded.calls.emplace_back(service, operation);
}
void Effects::cache_set(const std::string& key) const {
  SDD_LOCKED;
  state_->recorded.cache_writes.push_back(key);
}
void Effects::cache_invalidated(const std::string& key) const {
  SDD_LOCKED;
  state_->recorded.cache_invalidations.push_back(key);
}
void Effects::clear() const {
  SDD_LOCKED;
  state_->recorded = Recorded{};
}
Recorded Effects::recorded() const {
  SDD_LOCKED;
  return state_->recorded;
}

static std::string join(const std::vector<std::string>& parts, const std::string& sep) {
  std::string out;
  for (size_t i = 0; i < parts.size(); ++i) out += (i ? sep : "") + parts[i];
  return out;
}

bool Effects::is_empty() const { return compare(ir::SideEffects{}, recorded()).empty(); }

bool Effects::verified() const {
  SDD_LOCKED;
  return state_->verified;
}

void Effects::mark_verified() const {
  SDD_LOCKED;
  state_->verified = true;
}

void Effects::assert_none() const {
  mark_verified();
  auto problems = compare(ir::SideEffects{}, recorded());
  if (!problems.empty()) {
    throw Failure("expected no side effects:\n  - " + join(problems, "\n  - "));
  }
}

void Effects::verify() const {
  mark_verified();
  if (!state_->default_requirement) {
    throw Failure(
        "verify() needs a requirement: register the test for exactly one requirement, "
        "or call verify_for(\"FR-001\")");
  }
  verify_for(*state_->default_requirement);
}

void Effects::verify_for(const std::string& requirement) const {
  mark_verified();
  if (!state_->resolver) {
    throw Failure("this Effects is not attached to a spec; use ctx.effects() in spec tests");
  }
  std::pair<std::string, std::optional<ir::SideEffects>> resolved;
  try {
    resolved = state_->resolver(requirement);
  } catch (const ConfigError& e) {
    throw Failure(e.what());
  }
  auto& [id, expected] = resolved;
  if (!expected) {
    throw Failure(id +
                  " does not specify side effects. Add side_effects to the spec "
                  "(use {} if there must be none).");
  }
  auto problems = compare(*expected, recorded());
  if (!problems.empty()) {
    throw Failure("side effects do not match " + id + ":\n  - " + join(problems, "\n  - "));
  }
}

// "cart:{customer_id}" matches "cart:42".
static std::regex key_pattern(const std::string& key) {
  static const std::regex placeholder(R"(\{[^{}]+\})");
  static const std::regex special(R"([.^$|()\[\]{}*+?\\])");
  auto escape = [&](const std::string& text) {
    return std::regex_replace(text, special, R"(\$&)");
  };
  std::string pattern = "^";
  size_t last = 0;
  for (std::sregex_iterator it(key.begin(), key.end(), placeholder), end; it != end; ++it) {
    pattern += escape(key.substr(last, it->position() - last)) + ".+?";
    last = it->position() + it->length();
  }
  return std::regex(pattern + escape(key.substr(last)) + "$");
}

static std::string change_text(const DbChange& change) {
  if (auto n = std::get_if<std::int64_t>(&change)) return std::to_string(*n);
  return std::get<std::string>(change);
}

static std::string signed_text(std::int64_t n) { return (n >= 0 ? "+" : "") + std::to_string(n); }

static std::string json_text(const json& value) {
  return value.is_string() ? value.get<std::string>() : value.dump();
}

std::vector<std::string> compare(const ir::SideEffects& expected, const Recorded& recorded) {
  std::vector<std::string> problems;

  std::vector<std::pair<std::string, std::vector<DbChange>>> by_table;
  for (const auto& [table, change] : recorded.db) {
    auto it = std::find_if(by_table.begin(), by_table.end(),
                           [&](const auto& entry) { return entry.first == table; });
    if (it == by_table.end()) {
      by_table.push_back({table, {change}});
    } else {
      it->second.push_back(change);
    }
  }
  for (const auto& [table, want] : expected.db) {
    auto it = std::find_if(by_table.begin(), by_table.end(),
                           [&](const auto& entry) { return entry.first == table; });
    if (it == by_table.end()) {
      problems.push_back("expected a change to `" + table + "` (" + json_text(want) +
                         "), none recorded");
      continue;
    }
    auto got = std::move(it->second);
    by_table.erase(it);
    if (want.is_number_integer()) {
      std::int64_t delta = 0;
      for (const auto& change : got) {
        if (auto n = std::get_if<std::int64_t>(&change)) delta += *n;
      }
      auto wanted = want.get<std::int64_t>();
      if (delta != wanted) {
        problems.push_back("`" + table + "`: expected " + signed_text(wanted) + " rows, recorded " +
                           signed_text(delta));
      }
    }
  }
  for (const auto& [table, got] : by_table) {
    std::vector<std::string> shown;
    for (const auto& change : got) shown.push_back(change_text(change));
    problems.push_back("undeclared change to `" + table + "`: " + join(shown, ", "));
  }

  std::map<std::string, std::int64_t> emitted;
  for (const auto& name : recorded.events) ++emitted[name];
  std::set<std::string> declared_events;
  for (const auto& event : expected.events) {
    declared_events.insert(event.name);
    auto got = emitted[event.name];
    if (got == 0) {
      problems.push_back("expected event `" + event.name + "`, not emitted");
    } else if (event.count && got != *event.count) {
      problems.push_back("event `" + event.name + "`: expected " + std::to_string(*event.count) +
                         ", emitted " + std::to_string(got));
    }
  }
  for (const auto& [name, _] : emitted) {
    if (!declared_events.count(name)) problems.push_back("undeclared event `" + name + "`");
  }

  using Call = std::pair<std::string, std::string>;
  std::map<Call, std::int64_t> made;
  for (const auto& call : recorded.calls) ++made[call];
  std::map<Call, ir::Count> declared_calls;
  for (const auto& call : expected.external_calls) {
    declared_calls[{call.service, call.operation}] = call.count;
  }
  for (const auto& [call, count] : declared_calls) {
    std::string name = call.first + "." + call.second;
    auto it = made.find(call);
    auto got = it == made.end() ? 0 : it->second;
    if (got == 0) {
      problems.push_back("expected external call `" + name + "`, not made");
    } else if (count && got != *count) {
      problems.push_back("external call `" + name + "`: expected " + std::to_string(*count) +
                         ", made " + std::to_string(got));
    }
  }
  for (const auto& [call, _] : made) {
    if (!declared_calls.count(call)) {
      problems.push_back("undeclared external call `" + call.first + "." + call.second + "`");
    }
  }

  struct Cache {
    const char* label;
    const std::vector<std::string>& declared;
    const std::vector<std::string>& got;
  };
  for (const Cache& cache :
       {Cache{"cache write", expected.cache_set, recorded.cache_writes},
        Cache{"cache invalidation", expected.cache_invalidated, recorded.cache_invalidations}}) {
    std::vector<std::regex> patterns;
    for (const auto& key : cache.declared) patterns.push_back(key_pattern(key));
    for (size_t i = 0; i < patterns.size(); ++i) {
      bool seen = std::any_of(cache.got.begin(), cache.got.end(), [&](const std::string& g) {
        return std::regex_match(g, patterns[i]);
      });
      if (!seen) {
        problems.push_back(std::string("expected ") + cache.label + " `" + cache.declared[i] +
                           "`, none recorded");
      }
    }
    for (const auto& key : cache.got) {
      bool known = std::any_of(patterns.begin(), patterns.end(),
                               [&](const std::regex& p) { return std::regex_match(key, p); });
      if (!known) problems.push_back(std::string("undeclared ") + cache.label + " `" + key + "`");
    }
  }

  return problems;
}

}  // namespace sdd
