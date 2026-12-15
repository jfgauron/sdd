// Runs the runner on tests/fixtures/calc.spec.yaml in one configuration (a "scenario"),
// then prints a summary of the report. GoogleTest runs once per process, so
// runtime_tests.cpp starts this program once per scenario.
//
//   calc_scenarios <scenario> [GoogleTest flags or test selectors]

#include <functional>
#include <iostream>
#include <map>
#include <string>

#include "sdd/sdd.hpp"

namespace {

struct AddInput {
  long a;
  long b;
};
void to_json(sdd::json& j, const AddInput& in) { j = sdd::json{{"a", in.a}, {"b", in.b}}; }

sdd::Result<long> add(long a, long b, const sdd::Effects* events, const std::string& role) {
  if (role != "user") return sdd::error("FORBIDDEN");
  if (a >= 1000 || b >= 1000) return sdd::error("TOO_BIG");
  if (events) events->event("Added");
  return a + b;
}

sdd::Result<std::string> sign(long n) {
  if (n >= 1000) return sdd::error("TOO_BIG");
  if (n < 0) return std::string("negative");
  if (n == 0) return std::string("zero");
  return std::string("positive");
}

struct Door {
  bool allow_same = false;
  std::string start(const std::string& state) const { return state; }
  sdd::Result<void> apply(std::string& door, const std::string& target) const {
    if (door == target && !allow_same) return sdd::error("", "already there");
    door = target;
    return {};
  }
  std::string state_of(const std::string& door) const { return door; }
};

sdd::Runner& base(sdd::Runner& r) { return r.specs({"tests/fixtures"}).strict(true).perf_runs(5); }

sdd::Runner& with_rule(sdd::Runner& r) {
  return r.rule("BR-001", [](const sdd::Row& row) -> sdd::Result<sdd::json> {
    auto s = sign(row.get<long>("n"));
    if (!s) return s.error();
    return sdd::json{{"sign", s.value()}};
  });
}

sdd::Runner& with_door(sdd::Runner& r) { return r.state_machine("door", Door{}); }

sdd::Runner& with_perf(sdd::Runner& r) {
  return r.performance("add", [] { return [] { (void)add(1, 2, nullptr, "user"); }; });
}

sdd::Runner& with_authz(sdd::Runner& r) {
  return r.authorization("add", [](const std::string& role, sdd::Effects& effects) {
    auto result = add(1, 2, &effects, role);
    return result ? sdd::Result<void>() : sdd::Result<void>(result.error());
  });
}

sdd::Runner& with_test(sdd::Runner& r) {
  r.test("FR-001", "add_numbers", [](sdd::TestContext& ctx) {
    sdd::Effects events = ctx.effects();
    long sum = ctx.contract("add").call(
        AddInput{1, 2}, [&](const AddInput& in) { return add(in.a, in.b, &events, "user"); });
    EXPECT_EQ(sum, 3);
    ctx.effects().verify();
  });
  // FR-002 declares no side_effects: nothing to verify.
  return r.test("FR-002", "add_quietly", [](sdd::TestContext& ctx) {
    long sum = ctx.contract("add").call(
        AddInput{2, 2}, [](const AddInput& in) { return add(in.a, in.b, nullptr, "user"); });
    EXPECT_EQ(sum, 4);
  });
}

// Everything but the parts named in `without`.
sdd::Runner& complete(sdd::Runner& r, const std::string& without = "") {
  base(r);
  if (without.find("rule") == std::string::npos) with_rule(r);
  if (without.find("door") == std::string::npos) with_door(r);
  if (without.find("perf") == std::string::npos) with_perf(r);
  if (without.find("authz") == std::string::npos) with_authz(r);
  if (without.find("test") == std::string::npos) with_test(r);
  return r;
}

// FR-001 tests that do not call verify(): `added` events, then `then(ctx)`.
sdd::Runner& unverified(sdd::Runner& r, int added,
                        std::function<void(sdd::TestContext&)> then = nullptr) {
  return complete(r, "test").test("FR-001", "add", [added, then](sdd::TestContext& ctx) {
    for (int i = 0; i < added; ++i) ctx.effects().event("Added");
    if (then) then(ctx);
  });
}

void configure(sdd::Runner& r, const std::string& scenario) {
  if (scenario == "complete") {
    complete(r);
  } else if (scenario == "wrong_rule_output") {
    complete(r, "rule").rule("BR-001", [](const sdd::Row& row) -> sdd::Result<sdd::json> {
      long n = row.get<long>("n");
      auto s = sign(n);
      if (!s) return s.error();
      return sdd::json{{"sign", n == 0 ? "positive" : s.value()}};
    });
  } else if (scenario == "rule_row_expecting_an_error") {
    complete(r, "rule").rule("BR-001", [](const sdd::Row&) {
      return sdd::json{{"sign", "positive"}};
    });
  } else if (scenario == "forbidden_transition_accepted") {
    complete(r, "door").state_machine("door", Door{true});
  } else if (scenario == "undeclared_side_effect") {
    complete(r, "test").test("FR-001", "add", [](sdd::TestContext& ctx) {
      ctx.effects().event("Added");
      ctx.effects().event("Oops");
      ctx.effects().verify();
    });
  } else if (scenario == "unverified_matching") {
    unverified(r, 1);
  } else if (scenario == "unverified_mismatch") {
    unverified(r, 2);
  } else if (scenario == "unverified_missing") {
    unverified(r, 0, [](sdd::TestContext& ctx) { ctx.effects().event("Oops"); });
  } else if (scenario == "assert_none_replaces_the_check") {
    unverified(r, 0, [](sdd::TestContext& ctx) {
      ctx.effects().assert_none();
      ctx.effects().clear();
    });
  } else if (scenario == "own_failure_is_kept") {
    unverified(r, 2, [](sdd::TestContext&) { EXPECT_EQ(1, 2) << "own failure"; });
  } else if (scenario == "unspecified_side_effects_are_not_checked") {
    complete(r, "test").test("FR-002", "add_quietly",
                             [](sdd::TestContext& ctx) { ctx.effects().event("Whatever"); });
  } else if (scenario == "contract_input_is_validated") {
    complete(r, "test").test("FR-001", "add", [](sdd::TestContext& ctx) {
      ctx.contract("add").call(sdd::json{{"a", 1}, {"b", "2"}}, [](const sdd::json&) { return 3; });
    });
  } else if (scenario == "undeclared_error") {
    complete(r, "test").test("FR-001", "add", [](sdd::TestContext& ctx) {
      ctx.contract("add").call(AddInput{1, 2}, [](const AddInput&) -> sdd::Result<long> {
        return sdd::error("UNUSED");
      });
    });
  } else if (scenario == "thrown_coded_error") {
    complete(r, "test").test("FR-001", "add", [](sdd::TestContext& ctx) {
      ctx.contract("add").expect_error("ERR-001", AddInput{1000, 1}, [](const AddInput&) -> long {
        throw sdd::CodedError("TOO_BIG", "too big");
      });
      ctx.contract("add").call(AddInput{1, 2},
                               [](const AddInput&) -> long { throw sdd::CodedError("TOO_BIG"); });
    });
  } else if (scenario == "expected_error_helper") {
    complete(r, "test").test("FR-001", "add", [](sdd::TestContext& ctx) {
      auto guard = ctx.contract("add");
      guard.expect_error("ERR-001", AddInput{1000, 1},
                         [](const AddInput& in) { return add(in.a, in.b, nullptr, "user"); });
      guard.expect_error("ERR-001", AddInput{1, 1},
                         [](const AddInput& in) { return add(in.a, in.b, nullptr, "user"); });
    });
  } else if (scenario == "forbidden_role_that_gets_through") {
    complete(r, "authz").authorization("add", [](const std::string&, sdd::Effects& effects) {
      auto result = add(1, 2, &effects, "user");
      return result ? sdd::Result<void>() : sdd::Result<void>(result.error());
    });
  } else if (scenario == "refused_call_with_side_effects") {
    complete(r, "authz").authorization("add", [](const std::string& role, sdd::Effects& effects) {
      effects.event("Audit");
      auto result = add(1, 2, nullptr, role);
      return result ? sdd::Result<void>() : sdd::Result<void>(result.error());
    });
  } else if (scenario == "unknown_test_id") {
    base(r).test("FR-042", "nope", [](sdd::TestContext&) {});
  } else if (scenario == "binding_for_unknown_rule") {
    base(r).rule("BR-009", [](const sdd::Row&) { return sdd::json::object(); });
  } else if (scenario == "missing_requirement_test") {
    complete(r, "test");
  } else if (scenario == "missing_binding") {
    complete(r, "door");
  } else {
    std::cerr << "unknown scenario " << scenario << "\n";
    std::exit(3);
  }
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: calc_scenarios <scenario> [args]\n";
    return 3;
  }
  std::string scenario = argv[1];
  argv[1] = argv[0];  // the remaining arguments go to the runner
  sdd::Runner runner;
  configure(runner, scenario);
  try {
    sdd::Report report = runner.execute(argc - 1, argv + 1);
    static const std::map<sdd::Outcome::Kind, const char*> kinds = {
        {sdd::Outcome::Passed, "passed"},
        {sdd::Outcome::Failed, "failed"},
        {sdd::Outcome::Skipped, "skipped"}};
    std::cout << "#report tests_failed=" << report.tests_failed
              << " strict_failed=" << report.strict_failed << " outcomes=" << report.outcomes.size()
              << "\n";
    for (const auto& [name, outcome] : report.outcomes) {
      std::cout << "#outcome " << name << " " << kinds.at(outcome.kind) << "\n";
    }
    for (const auto& line : report.coverage) {
      std::cout << "#coverage " << line.item << " | " << line.status << " | " << line.detail
                << "\n";
    }
    return report.exit_code();
  } catch (const sdd::ConfigError& e) {
    std::cout << "#config-error " << e.what() << "\n";
    return 2;
  }
}
