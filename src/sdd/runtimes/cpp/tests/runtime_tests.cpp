// End-to-end tests of the runner on tests/fixtures/calc.spec.yaml (read through
// `sdd export`, so the sdd CLI must be installed). Each scenario runs in its own
// process (calc_scenarios.cpp): GoogleTest runs once per process.

#include <gtest/gtest.h>
#include <sys/wait.h>

#include <cstdio>
#include <string>

namespace {

struct Process {
  int status;
  std::string output;

  bool has(const std::string& text) const { return output.find(text) != std::string::npos; }
};

Process scenario(const std::string& name, const std::string& args = "") {
  std::string command = std::string("cd '") + RUNTIME_DIR + "' && '" + CALC_SCENARIOS + "' " +
                        name + " " + args + " 2>&1";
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
  // 2 tests + 4 rows + 2 states + 1 performance + 2 authorization cells
  EXPECT_OUTPUT(run, "#report tests_failed=0 strict_failed=0 outcomes=11");
  EXPECT_OUTPUT(run, "calc: 6/6 spec items covered");
  EXPECT_OUTPUT(run, "[       OK ] calc.BR-001[1]");
  EXPECT_OUTPUT(run, "[       OK ] calc.door[closed]");
  EXPECT_OUTPUT(run, "[       OK ] calc.add[performance]");
  EXPECT_OUTPUT(run, "[       OK ] calc.add[as-guest]");
  EXPECT_OUTPUT(run, "[       OK ] calc.add_numbers");
  EXPECT_OUTPUT(run, "[       OK ] calc.add_quietly");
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

TEST(Runner, UndeclaredSideEffectFails) {
  Process run = scenario("undeclared_side_effect");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "side effects do not match FR-001");
  EXPECT_OUTPUT(run, "undeclared event `Oops`");
}

const char* const AUTO_CHECKED =
    "side effects do not match FR-001 (checked after the test, which did not call verify() or "
    "assert_none()):\n";

TEST(Runner, UnverifiedTestPassesWhenEffectsMatch) {
  Process run = scenario("unverified_matching");
  EXPECT_OUTPUT(run, "#outcome calc.add passed");
}

TEST(Runner, UnverifiedTestIsCheckedWhenItEnds) {
  Process run = scenario("unverified_mismatch");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, std::string(AUTO_CHECKED) + "  - event `Added`: expected 1, emitted 2");

  run = scenario("unverified_missing");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, std::string(AUTO_CHECKED) +
                         "  - expected event `Added`, not emitted\n  - undeclared event `Oops`");
}

TEST(Runner, AssertNoneReplacesTheAutomaticCheck) {
  Process run = scenario("assert_none_replaces_the_check");
  EXPECT_OUTPUT(run, "#outcome calc.add passed");
}

TEST(Runner, FailingTestKeepsItsOwnFailure) {
  Process run = scenario("own_failure_is_kept");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "own failure");
  EXPECT_FALSE(run.has("checked after the test")) << run.output;
}

TEST(Runner, RequirementWithoutSideEffectsIsNotChecked) {
  Process run = scenario("unspecified_side_effects_are_not_checked");
  EXPECT_OUTPUT(run, "#outcome calc.add_quietly passed");
}

TEST(Runner, ContractInputIsValidated) {
  Process run = scenario("contract_input_is_validated");
  EXPECT_OUTPUT(run, "#outcome calc.add failed");
  EXPECT_OUTPUT(run, "add input violates its schema");
  EXPECT_OUTPUT(run, "b:");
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
  EXPECT_OUTPUT(run, "undeclared event `Audit`");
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
  EXPECT_OUTPUT(run, "calc: 4/6 spec items covered");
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
  Process missing{-1, ""};
  std::string command = std::string("cd '") + RUNTIME_DIR + "' && SDD_BIN=no-such-sdd '" +
                        CALC_SCENARIOS + "' complete 2>&1";
  FILE* pipe = popen(command.c_str(), "r");
  char buffer[4096];
  size_t n;
  while ((n = fread(buffer, 1, sizeof buffer, pipe)) > 0) missing.output.append(buffer, n);
  missing.status = WEXITSTATUS(pclose(pipe));
  EXPECT_EQ(missing.status, 2);
  EXPECT_OUTPUT(missing, "cannot run `no-such-sdd export`");
}

}  // namespace
