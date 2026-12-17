// End-to-end tests of the runner on the specs of tests/fixtures (read through
// `sdd export`, so the sdd CLI must be installed). Run them with `sdd test`. Each scenario
// runs in its own process (calc_scenarios.cpp): GoogleTest runs once per process.

#include <gtest/gtest.h>
#include <sys/wait.h>

#include <cstdio>
#include <string>
#include <utility>

namespace {

struct Process {
  int status;
  std::string output;

  bool has(const std::string& text) const { return output.find(text) != std::string::npos; }
};

/// `settings` are arguments of env.
Process scenario(const std::string& name, const std::string& args = "",
                 const std::string& settings = "") {
  std::string command = std::string("cd '") + RUNTIME_DIR + "' && env " + settings + " '" +
                        CALC_SCENARIOS + "' " + name + " " + args + " 2>&1";
  Process run{-1, ""};
  FILE* pipe = popen(command.c_str(), "r");
  if (!pipe) return run;
  char buffer[4096];
  size_t n;
  while ((n = fread(buffer, 1, sizeof buffer, pipe)) > 0) run.output.append(buffer, n);
  int status = pclose(pipe);
  run.status = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
  return run;
}

#define EXPECT_OUTPUT(run, text) \
  EXPECT_TRUE((run).has(text)) << "missing: " << (text) << "\n" << (run).output

TEST(Runner, EverythingPassesAndIsCovered) {
  Process run = scenario("complete");
  EXPECT_EQ(run.status, 0) << run.output;
  // 1 test + 4 rows + 2 states + 1 performance + 2 authorization cells
  EXPECT_OUTPUT(run, "#report tests_failed=0 strict_failed=0 outcomes=10");
  EXPECT_OUTPUT(run, "calc: 5/5 spec items covered");
  EXPECT_OUTPUT(run, "[       OK ] calc.BR-001[1]");
  EXPECT_OUTPUT(run, "[       OK ] calc.door[closed]");
  EXPECT_OUTPUT(run, "[       OK ] calc.add[performance]");
  EXPECT_OUTPUT(run, "[       OK ] calc.add[as-guest]");
  EXPECT_OUTPUT(run, "[       OK ] calc.add_numbers");
}

TEST(Runner, WrongRuleOutputIsReported) {
  Process run = scenario("wrong_rule_output");
  EXPECT_EQ(run.status, 1);
  EXPECT_OUTPUT(run, "#outcome calc.BR-001[2] failed");
  EXPECT_OUTPUT(run, "BR-001 row 2 (n=0)");
  EXPECT_OUTPUT(run, "sign: expected \"zero\", got \"positive\"");
  EXPECT_OUTPUT(run, "  failed   BR-001 Sign  (1 failing test(s))");
}

TEST(Runner, RuleRowExpectingAnError) {
  Process run = scenario("rule_row_expecting_an_error");
  EXPECT_OUTPUT(run, "#outcome calc.BR-001[4] failed");
  EXPECT_OUTPUT(run, "expected ERR-001, but it returned");
}

TEST(Runner, ForbiddenTransitionAcceptedFails) {
  Process run = scenario("forbidden_transition_accepted");
  EXPECT_OUTPUT(run, "#outcome calc.door[closed] failed");
  EXPECT_OUTPUT(run, "closed -> closed is forbidden but was accepted");
}

TEST(Runner, SideEffectsThatAreNotDeclaredFail) {
  const std::pair<const char*, const char*> cases[] = {
      {"undeclared_side_effect",
       "side effects do not match FR-001:\n  - undeclared created file `oops`"},
      {"side_effect_that_does_not_happen", "expected created file `added.log`, none"},
      {"side_effect_before_an_exception", "created file `oops`"},
  };
  for (const auto& [name, told] : cases) {
    Process run = scenario(name);
    EXPECT_OUTPUT(run, "#outcome calc.add failed");
    EXPECT_OUTPUT(run, told);
  }
}

TEST(Runner, FailingTestKeepsItsOwnFailure) {
  Process run = scenario("own_failure_is_kept");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "own failure");
  EXPECT_FALSE(run.has("added.log")) << run.output;
}

TEST(Runner, WithoutASessionSideEffectsAreUnproven) {
  const std::string line = "#coverage FR-001 Add numbers | unproven | its side effects are not ";
  Process run = scenario("complete", "", "-u SDD_SESSION -u SDD_UNSEEN");
  EXPECT_EQ(run.status, 1);
  EXPECT_OUTPUT(run, "#report tests_failed=0 strict_failed=1 outcomes=10");
  EXPECT_OUTPUT(run, line + "proven: run the tests with `sdd test`: nobody saw what this test did");
  run = scenario("complete", "", "-u SDD_SESSION SDD_UNSEEN='no strace'");
  EXPECT_OUTPUT(run, line + "proven: no strace");
}

TEST(Jobs, RunTestsAtTheSameTime) {
  for (const char* args : {"--jobs 4", "--jobs=2"}) {
    Process run = scenario("together", args);
    EXPECT_EQ(run.status, 0) << run.output;
    EXPECT_OUTPUT(run, "#report tests_failed=0 strict_failed=0 outcomes=20");
    EXPECT_OUTPUT(run, "#coverage FR-001 Add numbers | passed | 11 test(s)");
    EXPECT_OUTPUT(run, "calc: 5/5 spec items covered");
  }
}

TEST(Jobs, OutcomesAreThoseOfTheTests) {
  Process run = scenario("undeclared_side_effect", "--jobs 3");
  EXPECT_EQ(run.status, 1);
  EXPECT_OUTPUT(run, "#report tests_failed=1 strict_failed=0 outcomes=10");
  EXPECT_OUTPUT(run, "undeclared created file `oops`");
  EXPECT_OUTPUT(run, "#outcome calc.BR-001[1] passed");
  run = scenario("missing_binding", "--jobs 3");
  EXPECT_OUTPUT(run, "#outcome calc.door[open] skipped");
  run = scenario("complete", "--jobs 3", "-u SDD_SESSION -u SDD_UNSEEN");
  EXPECT_OUTPUT(run, "#coverage FR-001 Add numbers | unproven | its side effects");
  run = scenario("interfaces", "--jobs 3");
  EXPECT_OUTPUT(run, "tool: 11/11 spec items covered");
}

TEST(Jobs, ATestThatEndsItsProcessFails) {
  Process run = scenario("crash", "--jobs 2");
  EXPECT_OUTPUT(run, "#report tests_failed=1 strict_failed=0 outcomes=10");
  EXPECT_OUTPUT(run, "the process of this test ended before the test: signal Killed");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "#outcome calc.add[as-guest] passed");
}

TEST(Jobs, OtherValuesAreRefused) {
  for (const char* args : {"--jobs", "--jobs 0", "--jobs=x", "--jobs 2 --gtest_repeat=2"}) {
    Process run = scenario("complete", args);
    EXPECT_EQ(run.status, 2) << run.output;
    EXPECT_OUTPUT(run, "#config-error --jobs ");
  }
}

TEST(Runner, ContractInputIsValidated) {
  Process run = scenario("contract_input_is_validated");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "add input violates its schema");
  EXPECT_OUTPUT(run, "b:");
}

TEST(Runner, ContractOutputIsValidated) {
  Process run = scenario("contract_output_is_validated");
  EXPECT_OUTPUT(run, "add output violates its schema");
}

TEST(Runner, UndeclaredErrorFails) {
  Process run = scenario("undeclared_error");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "which the contract does not declare in raises");
}

TEST(Runner, ThrownCodedErrorsAreErrorResults) {
  Process run = scenario("thrown_coded_error");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "`add` failed with ERR-001 (TOO_BIG)");
}

TEST(Runner, ExpectedErrorHelper) {
  Process run = scenario("expected_error_helper");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "expected ERR-001 (TOO_BIG), but `add` succeeded");
}

TEST(Runner, ForbiddenRoleThatGetsThroughFails) {
  Process run = scenario("forbidden_role_that_gets_through");
  EXPECT_OUTPUT(run, "#outcome calc.add[as-guest] failed");
  EXPECT_OUTPUT(
      run,
      "role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))");
}

TEST(Runner, RefusedCallWithSideEffectsFails) {
  Process run = scenario("refused_call_with_side_effects");
  EXPECT_OUTPUT(run, "#outcome calc.add[as-guest] failed");
  EXPECT_OUTPUT(run, "refused call had side effects");
  EXPECT_OUTPUT(run, "undeclared created file `audit`");
}

TEST(Runner, RefusedCallThatNobodySawFails) {
  Process run = scenario("refused_call_that_nobody_saw");
  EXPECT_OUTPUT(run, "#outcome calc.add[as-guest] failed");
  EXPECT_OUTPUT(run, "nobody saw what the refused call of `add` did");
}

TEST(Runner, UnknownTestIdIsAConfigurationError) {
  Process run = scenario("unknown_test_id");
  EXPECT_EQ(run.status, 2);
  EXPECT_OUTPUT(run, "#config-error invalid spec references");
  EXPECT_OUTPUT(run, "unknown spec item 'FR-042'");
}

TEST(Runner, BindingForUnknownRuleIsAConfigurationError) {
  Process run = scenario("binding_for_unknown_rule");
  EXPECT_EQ(run.status, 2);
  EXPECT_OUTPUT(run, ".rule(\"BR-009\")");
}

TEST(Runner, MissingRequirementTestFailsStrictMode) {
  Process run = scenario("missing_requirement_test");
  EXPECT_EQ(run.status, 1);
  EXPECT_OUTPUT(run, "#report tests_failed=0 strict_failed=1");
  EXPECT_OUTPUT(run, "#coverage FR-001 Add numbers | missing |");
  EXPECT_OUTPUT(run, "calc: 4/5 spec items covered");
  EXPECT_OUTPUT(run, "strict: some spec items are not covered by a passing test");
}

TEST(Runner, StrictModeIsNotEnforcedOnFilteredRuns) {
  for (const char* args : {"BR-001", "--gtest_filter=calc.BR?001*"}) {
    Process run = scenario("missing_requirement_test", args);
    EXPECT_EQ(run.status, 0) << args << "\n" << run.output;
    EXPECT_OUTPUT(run, "#report tests_failed=0 strict_failed=0 outcomes=4");
    EXPECT_OUTPUT(run, "strict not enforced: tests were filtered");
    EXPECT_FALSE(run.has("calc.door[open]")) << run.output;
  }
}

TEST(Runner, MissingBindingIsSkippedAndReported) {
  Process run = scenario("missing_binding");
  EXPECT_EQ(run.status, 1);
  EXPECT_OUTPUT(run, "#outcome calc.door[open] skipped");
  EXPECT_OUTPUT(run, "[  SKIPPED ] calc.door[open]");
  EXPECT_OUTPUT(run,
                "#coverage state machine `door` | skipped | no binding: register one with "
                ".state_machine(\"door\", ...)");
  EXPECT_OUTPUT(run, "strict_failed=1");
}

TEST(Runner, SddExportFailureIsAConfigurationError) {
  Process run = scenario("complete", "", "SDD_BIN=no-such-sdd");
  EXPECT_EQ(run.status, 2);
  EXPECT_OUTPUT(run, "cannot run `no-such-sdd export`");
}

// --- interfaces (tests/fixtures/interfaces) ---

TEST(Interface, IsUsedAndCovered) {
  Process run = scenario("interfaces");
  EXPECT_EQ(run.status, 0) << run.output;
  EXPECT_OUTPUT(run, "#report tests_failed=0 strict_failed=0 outcomes=6");
  EXPECT_OUTPUT(run, "tool: 11/11 spec items covered");
}

TEST(Interface, WorksWithoutASession) {
  Process run = scenario("interfaces", "", "-u SDD_SESSION -u SDD_UNSEEN");
  EXPECT_OUTPUT(run, "#report tests_failed=0 strict_failed=1 outcomes=6");
  EXPECT_OUTPUT(run, "tool: 10/11 spec items covered");
  EXPECT_OUTPUT(run, "#coverage FR-003 Keep a log | unproven | its side effects are not proven");
}

TEST(Interface, ServicesAreAnsweredAndRead) {
  Process run = scenario("service");
  EXPECT_OUTPUT(run, "#outcome tool.charges passed");
}

TEST(Interface, OutcomesThatNoPassingTestSawAreMissing) {
  Process run = scenario("unseen_outcomes");
  EXPECT_OUTPUT(run, "`greet`: expected 0, got outcome 2");
  EXPECT_OUTPUT(run,
                "#coverage FR-001 Greet someone | unproven | no passing test of it used `greet` "
                "through sdd\n");
  EXPECT_OUTPUT(run, "#coverage outcome 2 of `greet` | missing | no passing test saw it\n");
  EXPECT_OUTPUT(run, "#coverage outcome 0 of `greet` | passed | 1 test(s)\n");
}

TEST(Interface, ThatBreaksItsContractFails) {
  const std::pair<const char*, const char*> cases[] = {
      {"undeclared_outcome", "gave the outcome 3, which the contract does not declare"},
      {"outcome_not_as_declared", "stdout does not match"},
      {"interface_as_a_function", "is a cli interface"},
      {"no_receiver", "give the code that reads the event with receive"},
      {"swallowed_problem", "gave the outcome 3, which the contract does not declare"},
      {"function_as_an_interface", "is a function: use contract(\"add\")"},
      {"guard_failure_in_authorization", "sdd uses the real one, not a function"},
      {"missing_file", "expected created file `log/*.txt`, none"},
      {"receiver_that_crashes", "boom"},
      {"missing_file", "expected created file `log/*.txt`, none"},
      {"unchecked_answer", "`greet` was used, but its outcome was never checked: add .expect(...)"},
      {"unknown_service", "printer"},
  };
  for (const auto& [name, told] : cases) {
    Process run = scenario(name);
    EXPECT_EQ(run.status, 1) << name;
    EXPECT_OUTPUT(run, told);
  }
}

}  // namespace
