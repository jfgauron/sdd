// C++ runtime for sdd specs: generated tests, effects recorder, contract guard, coverage.
//
// Specs are written in YAML and validated by the `sdd` CLI; this library reads them
// (through `sdd export`) and turns them into GoogleTest tests. The test program's
// `main` builds a Runner and ends with `.run(argc, argv)`:
//
//     SDD_TEST("FR-001", place_order_for_in_stock_items) {
//       auto order = ctx.contract("place_order").call(request, place_order_checked);
//       EXPECT_EQ(order.status, "placed");
//       ctx.effects().verify();
//     }
//
//     int main(int argc, char** argv) {
//       return sdd::Runner()
//           .specs({"spec"})
//           .strict(true)
//           .rule("BR-001", [](const sdd::Row& row) -> sdd::Result<sdd::json> { ... })
//           .state_machine("order", OrderLifecycle{})
//           .performance("place_order", [] { return [] { ... }; })
//           .authorization("place_order", [](const std::string& role, sdd::Effects& fx) { ... })
//           .run(argc, argv);
//     }
//
// Errors are matched to the spec's error catalog by code: return `sdd::error("CART_EMPTY")`
// (the error's `code`, or its ID "ERR-001") in a `sdd::Result`, or throw `sdd::CodedError`.
#pragma once

#include <gtest/gtest.h>

#include <any>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <nlohmann/json.hpp>
#include <optional>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>
#include <variant>
#include <vector>

namespace sdd {

using json = nlohmann::json;

/// A spec violation found by a guard or the effects recorder. Thrown; fails the test.
class Failure : public std::runtime_error {
 public:
  using std::runtime_error::runtime_error;
};

/// A configuration problem (unknown IDs, `sdd export` failing...). The run stops.
class ConfigError : public std::runtime_error {
 public:
  using std::runtime_error::runtime_error;
};

/// An error result: the spec error's `code` ("CART_EMPTY") or ID ("ERR-001"), plus any
/// detail worth showing in a failure message.
struct Error {
  std::string code;
  std::string detail;
};

inline Error error(std::string code, std::string detail = {}) {
  return Error{std::move(code), std::move(detail)};
}

/// An exception carrying a spec error code; thrown from a binding or a guarded call it
/// counts as returning `sdd::error(code)`.
class CodedError : public std::runtime_error {
 public:
  explicit CodedError(std::string code, const std::string& detail = {})
      : std::runtime_error(detail.empty() ? code : detail), code_(std::move(code)) {}
  const std::string& code() const noexcept { return code_; }

 private:
  std::string code_;
};

/// A value or an Error.
template <class T>
class Result {
 public:
  using value_type = T;

  template <class U, class = std::enable_if_t<std::is_constructible_v<T, U&&> &&
                                              !std::is_same_v<std::decay_t<U>, Error> &&
                                              !std::is_same_v<std::decay_t<U>, Result>>>
  Result(U&& value) : state_(std::in_place_index<0>, std::forward<U>(value)) {}
  Result(Error error) : state_(std::in_place_index<1>, std::move(error)) {}

  bool ok() const { return state_.index() == 0; }
  explicit operator bool() const { return ok(); }
  T& value() { return std::get<0>(state_); }
  const T& value() const { return std::get<0>(state_); }
  const Error& error() const { return std::get<1>(state_); }

 private:
  std::variant<T, Error> state_;
};

/// Success (default) or an Error.
template <>
class Result<void> {
 public:
  using value_type = void;

  Result() = default;
  Result(Error error) : error_(std::move(error)) {}

  bool ok() const { return !error_.has_value(); }
  explicit operator bool() const { return ok(); }
  const Error& error() const { return *error_; }

 private:
  std::optional<Error> error_;
};

namespace detail {
template <class R>
struct is_result : std::false_type {};
template <class T>
struct is_result<Result<T>> : std::true_type {};

/// Call `f`, turning a thrown CodedError into an Error result. Plain values become Ok.
template <class F, class... Args>
auto invoke_result(F&& f, Args&&... args) {
  using R = std::invoke_result_t<F, Args...>;
  if constexpr (is_result<R>::value) {
    try {
      return R(std::invoke(std::forward<F>(f), std::forward<Args>(args)...));
    } catch (const CodedError& e) {
      return R(Error{e.code(), e.what()});
    }
  } else if constexpr (std::is_void_v<R>) {
    try {
      std::invoke(std::forward<F>(f), std::forward<Args>(args)...);
      return Result<void>();
    } catch (const CodedError& e) {
      return Result<void>(Error{e.code(), e.what()});
    }
  } else {
    try {
      return Result<R>(std::invoke(std::forward<F>(f), std::forward<Args>(args)...));
    } catch (const CodedError& e) {
      return Result<R>(Error{e.code(), e.what()});
    }
  }
}

std::string describe(const Error& error);
}  // namespace detail

// --- spec document ("IR", produced by `sdd export`) ------------------------------------

namespace ir {
using ordered = nlohmann::ordered_json;

/// How many times an event or call must happen: a number, or nullopt for "at least once"
/// (the spec's `any`).
using Count = std::optional<std::int64_t>;

struct EventEffect {
  std::string name;
  Count count = 1;
};

struct ExternalCall {
  std::string service;
  std::string operation;
  Count count = 1;
};

struct SideEffects {
  std::vector<std::pair<std::string, json>> db;
  std::vector<EventEffect> events;
  std::vector<ExternalCall> external_calls;
  std::vector<std::string> cache_set;
  std::vector<std::string> cache_invalidated;
};

struct Requirement {
  std::string id;
  std::string title;
  std::optional<SideEffects> side_effects;
};

struct Contract {
  std::string name;
  json input;
  std::optional<json> output;
  std::vector<std::string> raises;
};

struct Rule {
  std::string id;
  std::string title;
  std::vector<std::string> inputs;
  std::vector<std::string> outputs;
  std::vector<ordered> decision_table;
};

struct StateMachine {
  std::string name;
  std::vector<std::string> initial;
  std::vector<std::pair<std::string, std::vector<std::string>>> transitions;
  const std::vector<std::string>* allowed(const std::string& from) const;
};

struct ErrorDef {
  std::string id;
  std::string title;
  std::string code;
};

struct Budget {
  std::string contract;
  std::optional<double> p50_ms, p95_ms, p99_ms, throughput_rps;
};

struct Spec {
  std::string source;
  std::string feature;
  std::string title;
  std::vector<Requirement> requirements;
  std::vector<Contract> contracts;
  std::vector<Rule> rules;
  std::vector<StateMachine> states;
  std::vector<ErrorDef> errors;
  std::vector<std::pair<std::string, std::vector<std::string>>> authz;
  std::optional<std::string> denied_error;
  std::vector<Budget> performance;

  const Requirement* requirement(const std::string& id) const;
  const Contract* contract(const std::string& name) const;
  const Rule* rule(const std::string& id) const;
  const StateMachine* state_machine(const std::string& name) const;
  const ErrorDef* error(const std::string& id) const;
  const Budget* budget(const std::string& contract) const;
  /// The catalog ID for an error code ("CART_EMPTY") or an ID ("ERR-001").
  std::optional<std::string> error_id_for(const std::string& code) const;
  bool error_matches(const std::string& error_id, const std::string& code) const;
};

constexpr int IR_VERSION = 2;

/// Parse the document printed by `sdd export` (throws ConfigError).
std::vector<std::shared_ptr<const Spec>> parse(const std::string& text);
}  // namespace ir

// --- effects ----------------------------------------------------------------------------

/// A change to a table/collection: a row delta (+1) or a word ("updated").
using DbChange = std::variant<std::int64_t, std::string>;

/// Everything recorded so far.
struct Recorded {
  std::vector<std::pair<std::string, DbChange>> db;
  std::vector<std::string> events;
  std::vector<std::pair<std::string, std::string>> calls;
  std::vector<std::string> cache_writes;
  std::vector<std::string> cache_invalidations;
};

/// Problems found comparing a recording with declared side effects (empty if they match).
std::vector<std::string> compare(const ir::SideEffects& expected, const Recorded& recorded);

/// Records a test's side effects. Copies share the same recording, so hand one copy to
/// each test double: `effects.db("orders", 1)`, `effects.event("OrderPlaced")`, ...
class Effects {
 public:
  using Resolver =
      std::function<std::pair<std::string, std::optional<ir::SideEffects>>(const std::string&)>;

  Effects();
  Effects(Resolver resolver, std::optional<std::string> default_requirement);

  void db(const std::string& table, std::int64_t rows) const;
  void db(const std::string& table, const std::string& word) const;
  void db(const std::string& table, const char* word) const { db(table, std::string(word)); }
  void event(const std::string& name) const;
  void call(const std::string& service, const std::string& operation) const;
  void cache_set(const std::string& key) const;
  void cache_invalidated(const std::string& key) const;

  /// Forget everything recorded so far (call it after a test's setup).
  void clear() const;
  Recorded recorded() const;
  bool is_empty() const;
  /// Throw a Failure if anything at all was recorded (e.g. at the end of a failure path).
  void assert_none() const;
  /// Check the recording against the side effects of the requirement the test is
  /// registered for: everything declared happened, as many times as declared, and nothing
  /// undeclared happened.
  void verify() const;
  void verify_for(const std::string& requirement) const;
  /// Whether verify(), verify_for() or assert_none() was called (clear() keeps it). A
  /// requirement test that calls none of them is verified automatically when it ends.
  bool verified() const;

 private:
  void mark_verified() const;
  struct State;
  std::shared_ptr<State> state_;
};

// --- contract guard ---------------------------------------------------------------------

/// Validate `instance` against a JSON Schema (formats included); throws Failure.
void validate(const json& schema, const json& instance, const std::string& what);

/// Calls an implementation and enforces its contract. Get one with `ctx.contract("name")`.
class ContractGuard {
 public:
  ContractGuard(std::shared_ptr<const ir::Spec> spec, const std::string& name);

  /// Validate `input`, call `f(input)`, validate its output and return it. An error
  /// result fails the test (use `expect_error` when an error is expected). `f` returns a
  /// `sdd::Result<T>` or a plain `T` (or throws sdd::CodedError); `input` and `T` must
  /// convert to sdd::json.
  template <class I, class F>
  auto call(const I& input, F&& f) {
    check_input(json(input));
    auto result = detail::invoke_result(std::forward<F>(f), input);
    using T = typename decltype(result)::value_type;
    if (!result.ok()) fail_with(result.error());
    if constexpr (std::is_void_v<T>) {
      check_output(json());
      return;
    } else {
      check_output(json(result.value()));
      return std::move(result.value());
    }
  }

  /// Validate `input`, call `f(input)`, and require it to fail with `error_id`.
  template <class I, class F>
  void expect_error(const std::string& error_id, const I& input, F&& f) {
    const ir::ErrorDef& expected = expected_error(error_id);
    check_input(json(input));
    auto result = detail::invoke_result(std::forward<F>(f), input);
    if (result.ok()) succeeded_unexpectedly(expected);
    check_expected(expected, result.error());
  }

 private:
  void check_input(const json& input) const;
  void check_output(const json& output) const;
  [[noreturn]] void fail_with(const Error& error) const;
  const ir::ErrorDef& expected_error(const std::string& error_id) const;
  [[noreturn]] void succeeded_unexpectedly(const ir::ErrorDef& expected) const;
  void check_expected(const ir::ErrorDef& expected, const Error& got) const;
  std::string declared(const Error& error) const;

  std::shared_ptr<const ir::Spec> spec_;
  const ir::Contract* contract_;
};

// --- runner -----------------------------------------------------------------------------

/// One decision-table row's inputs.
class Row {
 public:
  Row(std::string case_name, json values)
      : case_(std::move(case_name)), values_(std::move(values)) {}

  /// The input `name`, converted to T. Throws (failing the test) if it does not fit.
  template <class T>
  T get(const std::string& name) const {
    const json& value = at(name);
    try {
      return value.get<T>();
    } catch (const std::exception& e) {
      throw Failure(case_ + ": input `" + name + "` = " + value.dump() +
                    " has the wrong type: " + e.what());
    }
  }

  const json* value(const std::string& name) const;
  const json& values() const { return values_; }

 private:
  const json& at(const std::string& name) const;
  std::string case_;
  json values_;
};

class Index;

/// What a registered test gets: the effects recorder and contract guards.
class TestContext {
 public:
  TestContext(std::shared_ptr<const Index> index, Effects effects, std::optional<size_t> feature);
  /// The test's side-effect recorder (copies share one recording).
  Effects& effects() { return effects_; }
  /// A guard enforcing contract `name` ("place_order" or "feature:place_order").
  ContractGuard contract(const std::string& name) const;

 private:
  std::shared_ptr<const Index> index_;
  Effects effects_;
  std::optional<size_t> feature_;
};

/// Outcome of one test.
struct Outcome {
  enum Kind { Passed, Failed, Skipped } kind;
  std::string message;
};

/// Coverage status of one spec item.
struct CoverageLine {
  std::string feature;
  std::string item;
  std::string status;  // passed | failed | skipped | missing
  std::string detail;
};

/// The result of a run.
struct Report {
  std::map<std::string, Outcome> outcomes;  // "feature.BR-001[1]" -> outcome
  std::vector<CoverageLine> coverage;
  bool tests_failed = false;
  bool strict_failed = false;
  bool partial = false;
  int exit_code() const { return tests_failed || strict_failed ? 1 : 0; }
};

/// Type-erased state machine binding (built by Runner::state_machine).
struct StateDriver {
  std::function<std::any(const std::string&)> start;
  std::function<Result<void>(std::any&, const std::string&)> apply;
  std::function<std::string(const std::any&)> state_of;
};

using TestFn = std::function<void(TestContext&)>;
using RuleFn = std::function<Result<json>(const Row&)>;
using PerfFactory = std::function<std::function<void()>()>;
using AuthzFn = std::function<Result<void>(const std::string&, Effects&)>;

/// Builds and runs the spec tests: the `main` of a GoogleTest program.
class Runner {
 public:
  Runner();

  /// Spec files or directories, relative to the project root (default: {"spec"}).
  Runner& specs(std::vector<std::string> paths);
  /// Where `sdd export` runs (default: the current directory).
  Runner& root(std::string dir);
  /// Use an already exported spec document instead of running `sdd export`.
  Runner& ir_json(std::string text);
  /// Fail the run when a spec item has no passing test (not enforced on filtered runs).
  Runner& strict(bool on);
  /// Timed runs per performance budget (default 30).
  Runner& perf_runs(int runs);

  /// Bind a business rule: called once per decision-table row with that row's inputs.
  /// Return the outputs as a JSON object, or the error the row expects.
  template <class F>
  Runner& rule(const std::string& id, F f) {
    rules_.emplace_back(id, RuleFn([f = std::move(f)](const Row& row) -> Result<json> {
                          auto result = detail::invoke_result(f, row);
                          if (!result.ok()) return result.error();
                          return json(result.value());
                        }));
    return *this;
  }

  /// Bind a state machine: every (from, to) pair is tried. `machine` provides
  /// `Entity start(const std::string& state)`, `apply(Entity&, const std::string& target)`
  /// (refuses with an error Result, `false` or an exception) and
  /// `std::string state_of(const Entity&)`.
  template <class M>
  Runner& state_machine(const std::string& name, M machine) {
    auto m = std::make_shared<M>(std::move(machine));
    using Entity = std::decay_t<decltype(m->start(std::string()))>;
    StateDriver driver;
    driver.start = [m](const std::string& s) { return std::any(m->start(s)); };
    driver.apply = [m](std::any& entity, const std::string& target) -> Result<void> {
      Entity& e = std::any_cast<Entity&>(entity);
      using R = decltype(m->apply(e, target));
      try {
        if constexpr (std::is_same_v<R, bool>) {
          if (!m->apply(e, target)) return Error{"", "refused"};
          return {};
        } else {
          auto result = detail::invoke_result([&] { return m->apply(e, target); });
          if (!result.ok()) return result.error();
          return {};
        }
      } catch (const std::exception& ex) {
        return Error{"", ex.what()};
      }
    };
    driver.state_of = [m](const std::any& entity) {
      return std::string(m->state_of(std::any_cast<const Entity&>(entity)));
    };
    states_.emplace_back(name, std::move(driver));
    return *this;
  }

  /// Bind a performance budget: `factory` does the setup and returns the code to time.
  Runner& performance(const std::string& contract, PerfFactory factory);

  /// Bind the authorization matrix for a contract: `f(role, effects)` calls it as `role`
  /// with otherwise valid inputs. Wire `effects` into your test doubles: a refused call
  /// must leave it empty.
  template <class F>
  Runner& authorization(const std::string& contract, F f) {
    authz_.emplace_back(contract, AuthzFn([f = std::move(f)](const std::string& role,
                                                             Effects& effects) -> Result<void> {
                          auto result = detail::invoke_result(f, role, effects);
                          if (!result.ok()) return result.error();
                          return {};
                        }));
    return *this;
  }

  /// Register a test that verifies one spec item (e.g. "FR-001").
  Runner& test(const std::string& id, const std::string& name, TestFn fn);
  /// Register a test that verifies several spec items.
  Runner& test_for(std::vector<std::string> ids, const std::string& name, TestFn fn);

  /// Run with the command-line arguments (GoogleTest flags, or substrings selecting
  /// tests: `spec_tests BR-001`) and return the exit code.
  int run(int argc, char** argv);
  /// Run and return the report; throws ConfigError for configuration problems.
  Report execute(int argc, char** argv);

 private:
  std::vector<std::string> spec_paths_;
  std::string root_;
  std::optional<std::string> ir_text_;
  bool strict_ = false;
  int perf_runs_ = 30;
  std::vector<std::pair<std::string, RuleFn>> rules_;
  std::vector<std::pair<std::string, StateDriver>> states_;
  std::vector<std::pair<std::string, PerfFactory>> performance_;
  std::vector<std::pair<std::string, AuthzFn>> authz_;
  std::vector<std::tuple<std::vector<std::string>, std::string, TestFn>> tests_;
};

namespace detail {
/// Tests declared with SDD_TEST, added to every Runner.
struct Registration {
  Registration(std::vector<std::string> ids, const char* name, void (*fn)(TestContext&));
};
std::vector<std::tuple<std::vector<std::string>, std::string, TestFn>>& registry();
}  // namespace detail

}  // namespace sdd

/// Declare a test verifying one spec item: `SDD_TEST("FR-001", name) { ... ctx ... }`.
#define SDD_TEST(id, name) SDD_TEST_FOR(name, id)

/// Declare a test verifying several spec items: `SDD_TEST_FOR(name, "FR-001", "FR-002")`.
#define SDD_TEST_FOR(name, ...)                                                          \
  static void sdd_test_##name(::sdd::TestContext& ctx);                                  \
  static const ::sdd::detail::Registration sdd_registration_##name({__VA_ARGS__}, #name, \
                                                                   &sdd_test_##name);    \
  static void sdd_test_##name([[maybe_unused]] ::sdd::TestContext& ctx)
