// The test runner: generated tests, registered tests, coverage and strict mode.

#include <gtest/gtest.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>

#include "sdd/sdd.hpp"

#ifndef GTEST_FLAG_GET
#define GTEST_FLAG_GET(name) ::testing::GTEST_FLAG(name)
#define GTEST_FLAG_SET(name, value) (void)(::testing::GTEST_FLAG(name) = value)
#endif

namespace sdd {

namespace {

std::string join(const std::vector<std::string>& parts, const std::string& sep) {
  std::string out;
  for (size_t i = 0; i < parts.size(); ++i) out += (i ? sep : "") + parts[i];
  return out;
}

std::string quote_json(const std::string& text) { return json(text).dump(); }

bool contains(const std::vector<std::string>& list, const std::string& value) {
  return std::find(list.begin(), list.end(), value) != list.end();
}

/// 1000 -> "1000", 2.5 -> "2.5"
std::string number_text(double value) {
  std::ostringstream out;
  out << value;
  return out.str();
}

std::string missing_binding(const std::string& method, const std::string& name) {
  return "no binding: register one with ." + method + "(" + quote_json(name) + ", ...)";
}

}  // namespace

// --- index ------------------------------------------------------------------------------

/// The loaded specs, with ID lookup across them.
class Index {
 public:
  explicit Index(std::vector<std::shared_ptr<const ir::Spec>> specs) : specs(std::move(specs)) {}

  std::vector<std::shared_ptr<const ir::Spec>> specs;

  static bool has_id(const ir::Spec& spec, const std::string& id) {
    return spec.requirement(id) || spec.contract(id) || spec.rule(id) || spec.state_machine(id) ||
           spec.error(id);
  }

  static bool in_section(const ir::Spec& spec, const std::string& id, const std::string& section) {
    if (section == "requirements") return spec.requirement(id) != nullptr;
    if (section == "contracts") return spec.contract(id) != nullptr;
    if (section == "rules") return spec.rule(id) != nullptr;
    if (section == "states") return spec.state_machine(id) != nullptr;
    if (section == "performance") return spec.budget(id) != nullptr;
    return false;
  }

  /// "FR-001" (unique across specs) or "feature:FR-001" -> (spec index, id).
  std::pair<size_t, std::string> resolve(const std::string& reference) const {
    auto colon = reference.find(':');
    if (colon != std::string::npos) {
      std::string feature = reference.substr(0, colon), id = reference.substr(colon + 1);
      for (size_t i = 0; i < specs.size(); ++i) {
        if (specs[i]->feature == feature && has_id(*specs[i], id)) return {i, id};
      }
      throw ConfigError("unknown spec item '" + reference + "'");
    }
    std::vector<size_t> matches;
    for (size_t i = 0; i < specs.size(); ++i) {
      if (has_id(*specs[i], reference)) matches.push_back(i);
    }
    if (matches.empty()) throw ConfigError("unknown spec item '" + reference + "'");
    if (matches.size() > 1) {
      throw ConfigError("'" + reference + "' is ambiguous; write it as 'feature:" + reference +
                        "'");
    }
    return {matches[0], reference};
  }

  /// Resolve and require the item to be in `section`. `prefer` breaks ties toward a spec.
  std::pair<size_t, std::string> resolve_in(const std::string& reference,
                                            const std::string& section,
                                            std::optional<size_t> prefer = std::nullopt) const {
    if (prefer && reference.find(':') == std::string::npos &&
        in_section(*specs[*prefer], reference, section)) {
      return {*prefer, reference};
    }
    auto [i, id] = resolve(reference);
    if (!in_section(*specs[i], id, section)) {
      throw ConfigError("'" + reference + "' is not in " + section);
    }
    return {i, id};
  }
};

// --- small public types -----------------------------------------------------------------

const json& Row::at(const std::string& name) const {
  auto it = values_.find(name);
  if (it == values_.end()) throw Failure(case_ + ": no input named `" + name + "`");
  return *it;
}

const json* Row::value(const std::string& name) const {
  auto it = values_.find(name);
  return it == values_.end() ? nullptr : &*it;
}

TestContext::TestContext(std::shared_ptr<const Index> index, Effects effects,
                         std::optional<size_t> feature)
    : index_(std::move(index)), effects_(std::move(effects)), feature_(feature) {}

ContractGuard TestContext::contract(const std::string& name) const {
  try {
    auto [spec, id] = index_->resolve_in(name, "contracts", feature_);
    return ContractGuard(index_->specs[spec], id);
  } catch (const ConfigError& e) {
    throw Failure(e.what());
  }
}

namespace detail {
std::vector<std::tuple<std::vector<std::string>, std::string, TestFn>>& registry() {
  static std::vector<std::tuple<std::vector<std::string>, std::string, TestFn>> tests;
  return tests;
}

Registration::Registration(std::vector<std::string> ids, const char* name,
                           void (*fn)(TestContext&)) {
  registry().emplace_back(std::move(ids), name, fn);
}
}  // namespace detail

// --- runner configuration -----------------------------------------------------------------

Runner::Runner() : spec_paths_{"spec"}, root_(".") {}

Runner& Runner::specs(std::vector<std::string> paths) {
  spec_paths_ = std::move(paths);
  return *this;
}
Runner& Runner::root(std::string dir) {
  root_ = std::move(dir);
  return *this;
}
Runner& Runner::ir_json(std::string text) {
  ir_text_ = std::move(text);
  return *this;
}
Runner& Runner::strict(bool on) {
  strict_ = on;
  return *this;
}
Runner& Runner::perf_runs(int runs) {
  perf_runs_ = std::max(1, runs);
  return *this;
}
Runner& Runner::performance(const std::string& contract, PerfFactory factory) {
  performance_.emplace_back(contract, std::move(factory));
  return *this;
}
Runner& Runner::test(const std::string& id, const std::string& name, TestFn fn) {
  return test_for({id}, name, std::move(fn));
}
Runner& Runner::test_for(std::vector<std::string> ids, const std::string& name, TestFn fn) {
  tests_.emplace_back(std::move(ids), name, std::move(fn));
  return *this;
}

int Runner::run(int argc, char** argv) {
  try {
    return execute(argc, argv).exit_code();
  } catch (const ConfigError& e) {
    std::cout.flush();
    std::cerr << "sdd: " << e.what() << std::endl;
    return 2;
  }
}

// --- loading ------------------------------------------------------------------------------

namespace {

std::string shell_quote(const std::string& text) {
  std::string out = "'";
  for (char c : text) out += c == '\'' ? std::string("'\\''") : std::string(1, c);
  return out + "'";
}

std::string load_ir(const std::string& root, const std::vector<std::string>& paths) {
  const char* env = std::getenv("SDD_BIN");
  std::string bin = env && *env ? env : "sdd";
  char errors_path[] = "/tmp/sdd-export-XXXXXX";
  int fd = mkstemp(errors_path);
  if (fd < 0) throw ConfigError("cannot create a temporary file for `" + bin + " export`");
  close(fd);
  std::string command = "cd " + shell_quote(root) + " && " + shell_quote(bin) + " export";
  for (const auto& p : paths) command += " " + shell_quote(p);
  command += " 2>" + shell_quote(errors_path);
  std::string output;
  int status = -1;
  if (FILE* pipe = popen(command.c_str(), "r")) {
    char buffer[65536];
    size_t n;
    while ((n = fread(buffer, 1, sizeof buffer, pipe)) > 0) output.append(buffer, n);
    status = pclose(pipe);
  }
  std::ifstream errors_file(errors_path);
  std::string errors((std::istreambuf_iterator<char>(errors_file)),
                     std::istreambuf_iterator<char>());
  std::remove(errors_path);
  while (!errors.empty() && std::isspace(static_cast<unsigned char>(errors.back())))
    errors.pop_back();
  int code = status != -1 && WIFEXITED(status) ? WEXITSTATUS(status) : -1;
  if (code == 127 || status == -1) {
    throw ConfigError("cannot run `" + bin +
                      " export`: " + (errors.empty() ? "not found" : errors) +
                      ". Install the sdd CLI (pip install ./vendor/sdd) or set SDD_BIN.");
  }
  if (code != 0) {
    throw ConfigError("`" + bin + " export " + join(paths, " ") + "` failed:\n" + errors);
  }
  return output;
}

// --- checks -------------------------------------------------------------------------------

using Check = std::function<std::optional<std::string>()>;

std::optional<std::string> check_rule_row(const ir::Spec& spec, const ir::Rule& rule, size_t number,
                                          const RuleFn& f) {
  const ir::ordered& row = rule.decision_table[number - 1];
  json inputs = json::object();
  std::vector<std::string> shown;
  for (const auto& name : rule.inputs) {
    auto it = row.find(name);
    if (it == row.end()) continue;
    inputs[name] = json(*it);
    shown.push_back(name + "=" + it->dump());
  }
  std::string case_name =
      rule.id + " row " + std::to_string(number) + " (" + join(shown, ", ") + ")";
  std::optional<std::string> expected;
  auto error_it = row.find("error");
  if (error_it != row.end() && error_it->is_string()) expected = error_it->get<std::string>();

  Result<json> result = f(Row(case_name, inputs));
  if (!result.ok()) {
    const Error& error = result.error();
    if (expected && spec.error_matches(*expected, error.code)) return std::nullopt;
    if (expected) {
      const ir::ErrorDef* def = spec.error(*expected);
      return case_name + ": expected " + *expected + " (" + (def ? def->code : "?") +
             "), got error code " + quote_json(error.code);
    }
    return case_name + ": returned error " + error.code + ": " + detail::describe(error);
  }
  const json& value = result.value();
  if (expected) return case_name + ": expected " + *expected + ", but it returned " + value.dump();
  if (!value.is_object()) {
    return case_name + ": the binding must return a JSON object of outputs, got " + value.dump();
  }
  std::vector<std::string> mismatches;
  for (const auto& name : rule.outputs) {
    auto want_it = row.find(name);
    if (want_it == row.end()) continue;
    json want(*want_it);
    auto got = value.find(name);
    if (got == value.end()) {
      mismatches.push_back(name + ": expected " + want.dump() + ", got nothing");
    } else if (*got != want) {
      mismatches.push_back(name + ": expected " + want.dump() + ", got " + got->dump());
    }
  }
  if (mismatches.empty()) return std::nullopt;
  return case_name + ":\n  " + join(mismatches, "\n  ");
}

std::optional<std::string> check_state(const StateDriver& machine, const ir::StateMachine& spec,
                                       const std::string& source) {
  std::any entity = machine.start(source);
  std::string state = machine.state_of(entity);
  if (state != source) {
    return "start(" + quote_json(source) + ") returned an entity in state " + quote_json(state);
  }
  const std::vector<std::string>& allowed = *spec.allowed(source);
  std::vector<std::string> problems;
  for (const auto& [target, _] : spec.transitions) {
    std::any e = machine.start(source);
    bool is_allowed = contains(allowed, target);
    Result<void> result = machine.apply(e, target);
    if (!result.ok() && is_allowed) {
      problems.push_back(source + " -> " + target +
                         " is allowed but failed: " + detail::describe(result.error()));
    } else if (!result.ok()) {
      std::string now = machine.state_of(e);
      if (now != source) {
        problems.push_back(source + " -> " + target + " was refused but the state became " +
                           quote_json(now));
      }
    } else if (!is_allowed) {
      problems.push_back(source + " -> " + target + " is forbidden but was accepted");
    } else {
      std::string now = machine.state_of(e);
      if (now != target) {
        problems.push_back(source + " -> " + target + " succeeded but the state is " +
                           quote_json(now));
      }
    }
  }
  if (problems.empty()) return std::nullopt;
  return "state machine `" + spec.name + "` from `" + source + "`:\n  - " +
         join(problems, "\n  - ");
}

std::optional<std::string> check_performance(const ir::Budget& budget, const PerfFactory& factory,
                                             int runs) {
  std::function<void()> f = factory();
  for (int i = 0; i < std::min(runs, 3); ++i) f();
  std::vector<double> samples;
  for (int i = 0; i < runs; ++i) {
    auto start = std::chrono::steady_clock::now();
    f();
    std::chrono::duration<double, std::milli> elapsed = std::chrono::steady_clock::now() - start;
    samples.push_back(elapsed.count());
  }
  std::sort(samples.begin(), samples.end());
  auto percentile = [&](double p) {
    auto rank = static_cast<size_t>(std::ceil(p / 100.0 * samples.size()));
    return samples[rank == 0 ? 0 : rank - 1];
  };
  std::vector<std::string> problems;
  for (auto [label, p, limit] :
       {std::tuple{"p50", 50.0, budget.p50_ms}, std::tuple{"p95", 95.0, budget.p95_ms},
        std::tuple{"p99", 99.0, budget.p99_ms}}) {
    if (!limit) continue;
    double got = percentile(p);
    if (got > *limit) {
      std::ostringstream line;
      line << label << " " << std::fixed << std::setprecision(2) << got
           << " ms exceeds the budget of " << number_text(*limit) << " ms";
      problems.push_back(line.str());
    }
  }
  if (problems.empty()) return std::nullopt;
  return "`" + budget.contract + "` over " + std::to_string(runs) + " runs:\n  - " +
         join(problems, "\n  - ");
}

std::optional<std::string> check_authorization(const ir::Spec& spec, const std::string& contract,
                                               const std::string& role, const AuthzFn& f) {
  bool allowed = false;
  for (const auto& [r, contracts] : spec.authz) {
    if (r == role) allowed = contains(contracts, contract);
  }
  const std::optional<std::string>& denied = spec.denied_error;
  std::string denial = "an error";
  if (denied) {
    const ir::ErrorDef* def = spec.error(*denied);
    denial = *denied + " (" + (def ? def->code : "?") + ")";
  }
  Effects effects;
  Result<void> result = f(role, effects);
  if (result.ok()) {
    if (!allowed) {
      return "role `" + role + "` may not call `" + contract +
             "`, but the call succeeded (expected " + denial + ")";
    }
    return std::nullopt;
  }
  const Error& error = result.error();
  bool is_denial = !denied || spec.error_matches(*denied, error.code);
  if (!is_denial) {
    return "calling `" + contract + "` as `" + role + "` returned error " + error.code + " (" +
           detail::describe(error) + "), which is not a denial (expected " + denial +
           " or success)";
  }
  if (allowed) return "role `" + role + "` may call `" + contract + "`, but was denied";
  auto problems = compare(ir::SideEffects{}, effects.recorded());
  if (problems.empty()) return std::nullopt;
  return "role `" + role + "` was refused `" + contract +
         "`, but the refused call had side effects:\n  - " + join(problems, "\n  - ");
}

/// After a registered test that passed without calling verify() or assert_none(): the
/// recording checked against each of its requirements that declares side_effects.
std::optional<std::string> auto_verify(const Index& index,
                                       const std::vector<std::pair<size_t, std::string>>& checked,
                                       const Effects& effects) {
  if (::testing::Test::HasFailure() || ::testing::Test::IsSkipped() || effects.verified()) {
    return std::nullopt;
  }
  for (const auto& [spec_i, id] : checked) {
    const auto& expected = index.specs[spec_i]->requirement(id)->side_effects;
    if (!expected) continue;
    auto problems = compare(*expected, effects.recorded());
    if (!problems.empty()) {
      return "side effects do not match " + id +
             " (checked after the test, which did not call verify() or assert_none()):\n  - " +
             join(problems, "\n  - ");
    }
  }
  return std::nullopt;
}

// --- GoogleTest glue ----------------------------------------------------------------------

/// One generated or registered test. All share this fixture class (GoogleTest requires
/// one fixture class per suite).
class SpecTest : public ::testing::Test {
 public:
  SpecTest(Check check, std::optional<std::string> skip, std::string source)
      : check_(std::move(check)), skip_(std::move(skip)), source_(std::move(source)) {}

  void TestBody() override {
    if (skip_) GTEST_SKIP() << *skip_;
    std::optional<std::string> problem;
    try {
      problem = check_();
    } catch (const Failure& e) {
      problem = e.what();
    } catch (const std::exception& e) {
      problem = std::string("uncaught exception: ") + e.what();
    } catch (...) {
      problem = "uncaught exception";
    }
    if (problem) ADD_FAILURE_AT(source_.c_str(), -1) << *problem;
  }

 private:
  Check check_;
  std::optional<std::string> skip_;
  std::string source_;
};

using Outcomes = std::map<std::string, Outcome>;

class OutcomeListener : public ::testing::EmptyTestEventListener {
 public:
  explicit OutcomeListener(std::shared_ptr<Outcomes> outcomes) : outcomes_(std::move(outcomes)) {}

  void OnTestEnd(const ::testing::TestInfo& info) override {
    const ::testing::TestResult& result = *info.result();
    std::vector<std::string> messages;
    for (int i = 0; i < result.total_part_count(); ++i) {
      const char* message = result.GetTestPartResult(i).message();
      if (message && *message) messages.push_back(message);
    }
    Outcome outcome{Outcome::Passed, join(messages, "\n")};
    if (result.Failed()) {
      outcome.kind = Outcome::Failed;
    } else if (result.Skipped()) {
      outcome.kind = Outcome::Skipped;
    }
    (*outcomes_)[std::string(info.test_suite_name()) + "." + info.name()] = outcome;
  }

 private:
  std::shared_ptr<Outcomes> outcomes_;
};

// (feature, kind, name); kind is requirement | rule | state | performance | authorization
using CoverageKey = std::tuple<std::string, std::string, std::string>;

struct Planned {
  std::string suite;
  std::string name;
  std::vector<CoverageKey> keys;
  Check check;
  std::optional<std::string> skip;
  std::string source;
  std::string full() const { return suite + "." + name; }
};

std::vector<CoverageKey> coverage_keys(const Index& index) {
  std::vector<CoverageKey> keys;
  for (const auto& spec : index.specs) {
    const std::string& f = spec->feature;
    for (const auto& r : spec->requirements) keys.emplace_back(f, "requirement", r.id);
    for (const auto& r : spec->rules) keys.emplace_back(f, "rule", r.id);
    for (const auto& s : spec->states) keys.emplace_back(f, "state", s.name);
    for (const auto& b : spec->performance) keys.emplace_back(f, "performance", b.contract);
    if (!spec->authz.empty()) {
      for (const auto& c : spec->contracts) keys.emplace_back(f, "authorization", c.name);
    }
  }
  return keys;
}

std::string label(const Index& index, const CoverageKey& key) {
  const auto& [feature, kind, name] = key;
  const ir::Spec* spec = nullptr;
  for (const auto& s : index.specs) {
    if (s->feature == feature) spec = s.get();
  }
  if (kind == "requirement") return name + " " + spec->requirement(name)->title;
  if (kind == "rule") return name + " " + spec->rule(name)->title;
  if (kind == "state") return "state machine `" + name + "`";
  if (kind == "authorization") return "authorization for `" + name + "`";
  return "performance budget `" + name + "`";
}

std::string hint(const CoverageKey& key) {
  const auto& [feature, kind, name] = key;
  if (kind == "requirement") {
    return "no test registered with SDD_TEST(" + quote_json(name) + ", ...) or .test(" +
           quote_json(name) + ", ...)";
  }
  if (kind == "rule") return missing_binding("rule", name);
  if (kind == "state") return missing_binding("state_machine", name);
  if (kind == "authorization") return missing_binding("authorization", name);
  return missing_binding("performance", name);
}

std::vector<CoverageLine> coverage(const Index& index, const std::vector<Planned>& planned,
                                   const Outcomes& outcomes) {
  std::vector<CoverageLine> lines;
  for (const auto& key : coverage_keys(index)) {
    std::vector<const Outcome*> results;
    for (const auto& test : planned) {
      if (std::find(test.keys.begin(), test.keys.end(), key) == test.keys.end()) continue;
      auto it = outcomes.find(test.full());
      if (it != outcomes.end()) results.push_back(&it->second);
    }
    size_t failed = 0, passed = 0;
    for (const Outcome* o : results) {
      failed += o->kind == Outcome::Failed;
      passed += o->kind == Outcome::Passed;
    }
    CoverageLine line{std::get<0>(key), label(index, key), "", ""};
    if (failed > 0) {
      line.status = "failed";
      line.detail = std::to_string(failed) + " failing test(s)";
    } else if (passed > 0) {
      line.status = "passed";
      line.detail = std::to_string(results.size()) + " test(s)";
    } else if (!results.empty() && results.front()->kind == Outcome::Skipped) {
      line.status = "skipped";
      line.detail = results.front()->message;
    } else {
      line.status = "missing";
      line.detail = hint(key);
    }
    lines.push_back(line);
  }
  return lines;
}

void print_coverage(const Index& index, const Report& report, bool not_enforced) {
  std::ostream& out = std::cout;
  out << "\n----------------------------- sdd spec coverage -----------------------------\n";
  for (const auto& spec : index.specs) {
    std::vector<const CoverageLine*> lines;
    for (const auto& line : report.coverage) {
      if (line.feature == spec->feature) lines.push_back(&line);
    }
    size_t covered = std::count_if(lines.begin(), lines.end(),
                                   [](const CoverageLine* l) { return l->status == "passed"; });
    out << spec->feature << ": " << covered << "/" << lines.size() << " spec items covered\n";
    for (const CoverageLine* line : lines) {
      if (line->status == "passed") continue;
      out << "  " << std::left << std::setw(8) << line->status << " " << line->item << "  ("
          << line->detail << ")\n";
    }
  }
  if (report.strict_failed) {
    out << "strict: some spec items are not covered by a passing test\n";
  } else if (not_enforced) {
    out << "strict not enforced: tests were filtered\n";
  }
  out.flush();
}

/// A gtest filter pattern matching exactly `name` ('-' and ':' are special in filters).
std::string filter_pattern(const std::string& name) {
  std::string out = name;
  std::replace(out.begin(), out.end(), '-', '?');
  std::replace(out.begin(), out.end(), ':', '?');
  return out;
}

}  // namespace

// --- execute ------------------------------------------------------------------------------

Report Runner::execute(int argc, char** argv) {
  auto specs = ir::parse(ir_text_ ? *ir_text_ : load_ir(root_, spec_paths_));
  auto index = std::make_shared<const Index>(std::move(specs));
  std::vector<std::string> problems;

  using Key = std::pair<size_t, std::string>;
  auto bind = [&](auto& bindings, const char* section, const char* method) {
    std::map<Key, typename std::decay_t<decltype(bindings)>::value_type::second_type> bound;
    for (auto& [name, f] : bindings) {
      try {
        bound[index->resolve_in(name, section)] = f;
      } catch (const ConfigError& e) {
        problems.push_back(std::string(".") + method + "(" + quote_json(name) + "): " + e.what());
      }
    }
    return bound;
  };
  auto rules = bind(rules_, "rules", "rule");
  auto states = bind(states_, "states", "state_machine");
  auto perf = bind(performance_, "performance", "performance");
  auto authz = bind(authz_, "contracts", "authorization");

  std::vector<Planned> planned;
  for (size_t spec_i = 0; spec_i < index->specs.size(); ++spec_i) {
    auto spec = index->specs[spec_i];
    const std::string& feature = spec->feature;
    for (const auto& rule : spec->rules) {
      auto binding = rules.find({spec_i, rule.id});
      for (size_t row = 1; row <= rule.decision_table.size(); ++row) {
        Planned p{feature,
                  rule.id + "[" + std::to_string(row) + "]",
                  {{feature, "rule", rule.id}},
                  {},
                  std::nullopt,
                  spec->source};
        if (binding == rules.end()) {
          p.skip = missing_binding("rule", rule.id);
        } else {
          p.check = [spec, rule = &rule, row, f = binding->second] {
            return check_rule_row(*spec, *rule, row, f);
          };
        }
        planned.push_back(std::move(p));
      }
    }
    for (const auto& machine : spec->states) {
      auto binding = states.find({spec_i, machine.name});
      for (const auto& [source, _] : machine.transitions) {
        Planned p{feature,
                  machine.name + "[" + source + "]",
                  {{feature, "state", machine.name}},
                  {},
                  std::nullopt,
                  spec->source};
        if (binding == states.end()) {
          p.skip = missing_binding("state_machine", machine.name);
        } else {
          p.check = [spec, m = &machine, source = source, f = binding->second] {
            return check_state(f, *m, source);
          };
        }
        planned.push_back(std::move(p));
      }
    }
    for (const auto& budget : spec->performance) {
      bool latency = budget.p50_ms || budget.p95_ms || budget.p99_ms;
      auto binding = perf.find({spec_i, budget.contract});
      Planned p{feature,
                budget.contract + "[performance]",
                {{feature, "performance", budget.contract}},
                {},
                std::nullopt,
                spec->source};
      if (!latency) {
        p.skip = "throughput budgets need a load test; only latency is checked here";
      } else if (binding == perf.end()) {
        p.skip = missing_binding("performance", budget.contract);
      } else {
        p.check = [spec, b = &budget, f = binding->second, runs = perf_runs_] {
          return check_performance(*b, f, runs);
        };
      }
      planned.push_back(std::move(p));
    }
    if (!spec->authz.empty()) {
      for (const auto& contract : spec->contracts) {
        auto binding = authz.find({spec_i, contract.name});
        for (const auto& [role, _] : spec->authz) {
          Planned p{feature,
                    contract.name + "[as-" + role + "]",
                    {{feature, "authorization", contract.name}},
                    {},
                    std::nullopt,
                    spec->source};
          if (binding == authz.end()) {
            p.skip = missing_binding("authorization", contract.name);
          } else {
            p.check = [spec, name = contract.name, role = role, f = binding->second] {
              return check_authorization(*spec, name, role, f);
            };
          }
          planned.push_back(std::move(p));
        }
      }
    }
  }

  auto tests = detail::registry();
  tests.insert(tests.end(), tests_.begin(), tests_.end());
  for (auto& [ids, name, fn] : tests) {
    std::vector<CoverageKey> keys;
    std::vector<std::string> requirements;
    std::vector<std::pair<size_t, std::string>> checked;  // requirements, for the automatic check
    std::optional<size_t> feature;
    for (const auto& id : ids) {
      try {
        auto [spec_i, item] = index->resolve(id);
        const ir::Spec& spec = *index->specs[spec_i];
        feature = spec_i;
        if (spec.requirement(item)) {
          keys.emplace_back(spec.feature, "requirement", item);
          requirements.push_back(spec.feature + ":" + item);
          checked.emplace_back(spec_i, item);
        } else if (spec.rule(item)) {
          keys.emplace_back(spec.feature, "rule", item);
        } else if (spec.state_machine(item)) {
          keys.emplace_back(spec.feature, "state", item);
        }
      } catch (const ConfigError& e) {
        problems.push_back(".test(" + quote_json(id) + ", " + quote_json(name) + "): " + e.what());
      }
    }
    if (!feature) continue;
    std::optional<std::string> default_requirement;
    if (requirements.size() == 1) default_requirement = requirements[0];
    const auto& spec = index->specs[*feature];
    Planned p{spec->feature, name, keys, {}, std::nullopt, spec->source};
    p.check = [index, fn = fn, default_requirement, feature,
               checked]() -> std::optional<std::string> {
      Effects::Resolver resolver = [index](const std::string& r) {
        auto [spec_i, id] = index->resolve_in(r, "requirements");
        return std::make_pair(id, index->specs[spec_i]->requirement(id)->side_effects);
      };
      Effects effects(resolver, default_requirement);
      TestContext ctx(index, effects, feature);
      fn(ctx);
      return auto_verify(*index, checked, effects);
    };
    planned.push_back(std::move(p));
  }

  if (!problems.empty()) throw ConfigError("invalid spec references:\n  " + join(problems, "\n  "));

  // GoogleTest flags, then substrings selecting tests (like `cargo test BR-001`).
  std::vector<char*> args(argv, argv + argc);
  if (args.empty()) args.push_back(const_cast<char*>("spec_tests"));
  int count = static_cast<int>(args.size());
  args.push_back(nullptr);
  ::testing::InitGoogleTest(&count, args.data());
  std::vector<std::string> selectors;
  for (int i = 1; i < count; ++i) {
    std::string arg = args[i];
    if (!arg.empty() && arg[0] == '-') throw ConfigError("unknown option " + arg);
    selectors.push_back(arg);
  }
  if (!selectors.empty()) {
    std::vector<std::string> patterns;
    for (const auto& test : planned) {
      for (const auto& s : selectors) {
        if (test.full().find(s) != std::string::npos ||
            (test.suite + "::" + test.name).find(s) != std::string::npos) {
          patterns.push_back(filter_pattern(test.full()));
          break;
        }
      }
    }
    GTEST_FLAG_SET(filter, patterns.empty() ? std::string("-*") : join(patterns, ":"));
  }
  bool partial = std::string(GTEST_FLAG_GET(filter)) != "*";
  bool list_only = GTEST_FLAG_GET(list_tests);

  auto outcomes = std::make_shared<Outcomes>();
  for (const auto& test : planned) {
    if (test.skip) (*outcomes)[test.full()] = Outcome{Outcome::Skipped, *test.skip};
    ::testing::RegisterTest(
        test.suite.c_str(), test.name.c_str(), nullptr, nullptr, test.source.c_str(), 1,
        [check = test.check, skip = test.skip, source = test.source]() -> ::testing::Test* {
          return new SpecTest(check, skip, source);
        });
  }
  ::testing::UnitTest::GetInstance()->listeners().Append(new OutcomeListener(outcomes));

  Report report;
  report.tests_failed = RUN_ALL_TESTS() != 0;
  report.outcomes = *outcomes;
  report.partial = partial;
  if (list_only) return report;
  report.coverage = coverage(*index, planned, report.outcomes);
  bool uncovered = std::any_of(report.coverage.begin(), report.coverage.end(),
                               [](const CoverageLine& l) { return l.status != "passed"; });
  report.strict_failed = strict_ && !partial && !report.tests_failed && uncovered;
  print_coverage(*index, report, strict_ && partial);
  return report;
}

}  // namespace sdd
