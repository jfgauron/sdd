package sdd;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

import java.util.List;
import java.util.Map;
import java.util.function.UnaryOperator;

import org.junit.jupiter.api.Test;

import sdd.Report.CoverageLine;
import sdd.Report.Outcome;
import sdd.Report.Status;

/**
 * End-to-end tests of the runner on src/test/fixtures/calc.spec.yaml (read through
 * {@code sdd export}, so the sdd CLI must be installed).
 */
class RuntimeTest {
    record AddInput(long a, long b) {}

    /** An error with a code() method, like production code would have. */
    static final class CalcError extends Exception {
        private static final long serialVersionUID = 1L;
        private final String code;

        CalcError(String code) {
            super(code);
            this.code = code;
        }

        public String code() {
            return code;
        }
    }

    static long add(long a, long b, Effects events, String role) throws CalcError {
        if (!role.equals("user")) {
            throw new CalcError("FORBIDDEN");
        }
        if (a >= 1000 || b >= 1000) {
            throw new CalcError("TOO_BIG");
        }
        if (events != null) {
            events.event("Added");
        }
        return a + b;
    }

    static String sign(long n) {
        if (n >= 1000) {
            throw new SpecError("TOO_BIG");
        }
        return n < 0 ? "negative" : n == 0 ? "zero" : "positive";
    }

    static final class Door {
        String state;

        Door(String state) {
            this.state = state;
        }
    }

    static StateMachine<Door> door(boolean allowSame) {
        return new StateMachine<>() {
            @Override
            public Door start(String state) {
                return new Door(state);
            }

            @Override
            public void apply(Door door, String target) {
                if (door.state.equals(target) && !allowSame) {
                    throw new IllegalStateException("already there");
                }
                door.state = target;
            }

            @Override
            public String stateOf(Door door) {
                return door.state;
            }
        };
    }

    static Runner base() {
        return new Runner().specs("src/test/fixtures").strict(true).perfRuns(5).filter(null);
    }

    static Runner withRule(Runner r) {
        return r.rule("BR-001", row -> Map.of("sign", sign(row.getLong("n"))));
    }

    static Runner withDoor(Runner r) {
        return r.stateMachine("door", door(false));
    }

    static Runner withPerf(Runner r) {
        return r.performance("add", () -> () -> add(1, 2, null, "user"));
    }

    static Runner withAuthz(Runner r) {
        return r.authorization("add", (role, effects) -> add(1, 2, effects, role));
    }

    static Runner withTest(Runner r) {
        return r.test("FR-001", "add_numbers", ctx -> {
            Effects events = ctx.effects();
            long sum = ctx.contract("add").call(new AddInput(1, 2), i -> add(i.a(), i.b(), events, "user"));
            assertEquals(3, sum);
            ctx.effects().verify();
        });
    }

    @SafeVarargs
    static Runner with(UnaryOperator<Runner>... parts) {
        Runner r = base();
        for (UnaryOperator<Runner> part : parts) {
            r = part.apply(r);
        }
        return r;
    }

    static Runner complete() {
        return with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf, RuntimeTest::withAuthz,
                RuntimeTest::withTest);
    }

    static String failure(Report report, String test) {
        Outcome outcome = report.outcome(test);
        if (outcome == null || outcome.status() != Status.FAILED) {
            fail("expected " + test + " to fail, got " + outcome);
        }
        return outcome.message();
    }

    static void assertContains(String message, String part) {
        assertTrue(message.contains(part), () -> "missing " + part + " in:\n" + message);
    }

    @Test
    void everythingPassesAndIsCovered() {
        Report report = complete().execute();
        assertFalse(report.testsFailed(), report.outcomes()::toString);
        assertFalse(report.strictFailed());
        assertEquals(5, report.coverage().size());
        assertTrue(report.coverage().stream().allMatch(l -> l.status().equals("passed")),
                report.coverage()::toString);
        // 1 test + 4 rows + 2 states + 1 performance + 2 authorization cells
        assertEquals(10, report.outcomes().size());
    }

    @Test
    void generatedTestNames() {
        assertEquals(
                List.of("add_numbers", "calc::BR-001[1]", "calc::BR-001[2]", "calc::BR-001[3]", "calc::BR-001[4]",
                        "calc::add[as-guest]", "calc::add[as-user]", "calc::add[performance]", "calc::door[closed]",
                        "calc::door[open]"),
                List.copyOf(complete().execute().outcomes().keySet()));
        var names = complete().tests().map(n -> n.getDisplayName()).toList();
        assertEquals(11, names.size());
        assertEquals("calc::BR-001[1]", names.get(0));
        assertEquals(Runner.COVERAGE_TEST, names.get(10));
    }

    @Test
    void wrongRuleOutputIsReported() {
        Runner runner = with(RuntimeTest::withDoor, RuntimeTest::withPerf, RuntimeTest::withAuthz,
                RuntimeTest::withTest)
                .rule("BR-001", row -> {
                    long n = row.getLong("n");
                    return Map.of("sign", n == 0 ? "positive" : sign(n));
                });
        String message = failure(runner.execute(), "calc::BR-001[2]");
        assertContains(message, "BR-001 row 2 (n=0)");
        assertContains(message, "sign: expected \"zero\", got \"positive\"");
    }

    @Test
    void ruleRowExpectingAnError() {
        Runner runner = with(RuntimeTest::withDoor, RuntimeTest::withPerf, RuntimeTest::withAuthz,
                RuntimeTest::withTest)
                .rule("BR-001", row -> Map.of("sign", "positive"));
        assertContains(failure(runner.execute(), "calc::BR-001[4]"), "expected ERR-001, but it returned");
    }

    @Test
    void forbiddenTransitionAcceptedFails() {
        Runner runner = with(RuntimeTest::withRule, RuntimeTest::withPerf, RuntimeTest::withAuthz,
                RuntimeTest::withTest)
                .stateMachine("door", door(true));
        assertContains(failure(runner.execute(), "calc::door[closed]"),
                "closed -> closed is forbidden but was accepted");
    }

    @Test
    void undeclaredSideEffectFails() {
        Runner runner = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withAuthz)
                .test("FR-001", "add", ctx -> {
                    ctx.effects().event("Added");
                    ctx.effects().event("Oops");
                    ctx.effects().verify();
                });
        assertContains(failure(runner.execute(), "add"), "undeclared event `Oops`");
    }

    @Test
    void contractInputIsValidated() {
        Runner runner = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withAuthz)
                .test("FR-001", "add", ctx -> ctx.contract("add").call(Map.of("a", 1, "b", "2"), i -> 3));
        String message = failure(runner.execute(), "add");
        assertContains(message, "add input violates its schema");
        assertContains(message, "  - b: ");
    }

    @Test
    void contractOutputIsValidated() {
        Runner runner = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withAuthz)
                .test("FR-001", "add", ctx -> ctx.contract("add").call(new AddInput(1, 2), i -> "three"));
        assertContains(failure(runner.execute(), "add"), "add output violates its schema");
    }

    @Test
    void undeclaredErrorFails() {
        Runner runner = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withAuthz)
                .test("FR-001", "add", ctx -> ctx.contract("add").call(new AddInput(1, 2), i -> {
                    throw new SpecError("UNUSED");
                }));
        assertContains(failure(runner.execute(), "add"), "which the contract does not declare in raises");
    }

    @Test
    void expectedErrorHelper() {
        Runner runner = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withAuthz)
                .test("FR-001", "add", ctx -> {
                    ContractGuard guard = ctx.contract("add");
                    guard.expectError("ERR-001", new AddInput(1000, 1), i -> add(i.a(), i.b(), null, "user"));
                    guard.expectError("ERR-001", new AddInput(1, 1), i -> add(i.a(), i.b(), null, "user"));
                });
        assertContains(failure(runner.execute(), "add"), "expected ERR-001 (TOO_BIG), but `add` succeeded");
    }

    @Test
    void forbiddenRoleThatGetsThroughFails() {
        Runner runner = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withTest)
                .authorization("add", (role, effects) -> add(1, 2, effects, "user"));
        assertContains(failure(runner.execute(), "calc::add[as-guest]"),
                "role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))");
    }

    @Test
    void refusedCallWithSideEffectsFails() {
        Runner runner = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withTest)
                .authorization("add", (role, effects) -> {
                    effects.event("Audit");
                    add(1, 2, null, role);
                });
        String message = failure(runner.execute(), "calc::add[as-guest]");
        assertContains(message, "refused call had side effects");
        assertContains(message, "undeclared event `Audit`");
    }

    @Test
    void unknownTestIdIsAConfigurationError() {
        var error = assertThrows(ConfigurationError.class, () -> base().test("FR-042", "nope", ctx -> {}).execute());
        assertContains(error.getMessage(), "unknown spec item 'FR-042'");
    }

    @Test
    void bindingForUnknownRuleIsAConfigurationError() {
        var error = assertThrows(ConfigurationError.class, () -> base().rule("BR-009", row -> Map.of()).execute());
        assertContains(error.getMessage(), ".rule(\"BR-009\")");
        assertThrows(ConfigurationError.class, () -> base().rule("BR-009", row -> Map.of()).tests());
    }

    @Test
    void missingRequirementTestFailsStrictMode() {
        Report report = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withAuthz).execute();
        assertFalse(report.testsFailed());
        assertTrue(report.strictFailed());
        CoverageLine line = report.coverage().stream()
                .filter(l -> l.item().startsWith("FR-001")).findFirst().orElseThrow();
        assertEquals("missing", line.status());
    }

    @Test
    void strictModeIsNotEnforcedOnFilteredRuns() {
        Report report = with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf,
                RuntimeTest::withAuthz).filter("BR-001").execute();
        assertFalse(report.strictFailed());
        assertEquals(4, report.outcomes().size());
    }

    @Test
    void missingBindingIsSkippedAndReported() {
        Report report = with(RuntimeTest::withRule, RuntimeTest::withPerf, RuntimeTest::withAuthz,
                RuntimeTest::withTest).execute();
        assertEquals(Status.SKIPPED, report.outcome("calc::door[open]").status());
        CoverageLine line = report.coverage().stream()
                .filter(l -> l.item().equals("state machine `door`")).findFirst().orElseThrow();
        assertEquals("skipped", line.status());
        assertContains(line.detail(), ".stateMachine(\"door\", ...)");
        assertTrue(report.strictFailed());
    }

    @Test
    void effectsCompareReportsMissingWrongAndUndeclaredEffects() {
        var expected = new Spec.SideEffects(
                Map.of("orders", Json.MAPPER.getNodeFactory().numberNode(1),
                        "carts", Json.MAPPER.getNodeFactory().stringNode("emptied")),
                List.of(new Spec.EventEffect("OrderPlaced", 1)),
                List.of(new Spec.ExternalCall("inventory", "reserve", null)),
                List.of(),
                List.of("cart:{customer_id}"));
        Effects ok = new Effects();
        ok.db("orders", 1);
        ok.db("carts", "emptied");
        ok.event("OrderPlaced");
        ok.call("inventory", "reserve");
        ok.call("inventory", "reserve");
        ok.cacheInvalidated("cart:42");
        assertEquals(List.of(), Effects.compare(expected, ok.recorded()));

        Effects bad = new Effects();
        bad.db("orders", 2);
        bad.db("audit", 1);
        bad.call("mailer", "send");
        bad.cacheInvalidated("cart:1");
        bad.cacheInvalidated("session:1");
        List<String> problems = Effects.compare(expected, bad.recorded());
        for (String wanted : List.of(
                "`orders`: expected +1 rows, recorded +2",
                "expected a change to `carts` (emptied), none recorded",
                "undeclared change to `audit`: 1",
                "expected event `OrderPlaced`, not emitted",
                "expected external call `inventory.reserve`, not made",
                "undeclared external call `mailer.send`",
                "undeclared cache invalidation `session:1`")) {
            assertTrue(problems.contains(wanted), () -> "missing " + wanted + " in " + problems);
        }

        bad.clear();
        bad.assertNone();
        bad.event("Seen");
        assertThrows(SpecFailure.class, bad::assertNone);
    }

    // --- counts and the automatic check -------------------------------------------------

    static final String AUTO = " (checked after the test, which did not call verify() or assertNone())";

    /** src/test/counts: FR-001 declares counts (and `any`), FR-002 declares no side effects. */
    static Runner tally() {
        return new Runner().specs("src/test/counts").strict(false).filter(null);
    }

    static Runner calcTest(Runner.RequirementTest f) {
        return with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf, RuntimeTest::withAuthz)
                .test("FR-001", "add", f);
    }

    static void assertPassed(Report report, String test) {
        Outcome outcome = report.outcome(test);
        assertEquals(Status.PASSED, outcome.status(), outcome::toString);
    }

    static void emit(Effects effects, String event, int times) {
        for (int i = 0; i < times; i++) {
            effects.event(event);
        }
    }

    static void call(Effects effects, String service, String operation, int times) {
        for (int i = 0; i < times; i++) {
            effects.call(service, operation);
        }
    }

    @Test
    void eventAndCallCountsAreExactUnlessAny() {
        Report report = tally()
                .test("FR-001", "exact", ctx -> {
                    emit(ctx.effects(), "LinePriced", 2);
                    emit(ctx.effects(), "Seen", 5);
                    call(ctx.effects(), "inventory", "reserve", 1);
                    call(ctx.effects(), "audit", "log", 3);
                    ctx.effects().verify();
                })
                .test("FR-001", "wrong", ctx -> {
                    emit(ctx.effects(), "LinePriced", 3);
                    emit(ctx.effects(), "Seen", 1);
                    call(ctx.effects(), "inventory", "reserve", 2);
                    call(ctx.effects(), "audit", "log", 1);
                    ctx.effects().verify();
                })
                .test("FR-001", "missing", ctx -> ctx.effects().verify())
                .execute();
        assertPassed(report, "exact");
        assertEquals("side effects do not match FR-001:\n"
                + "  - event `LinePriced`: expected 2, emitted 3\n"
                + "  - external call `inventory.reserve`: expected 1, made 2", failure(report, "wrong"));
        assertEquals("side effects do not match FR-001:\n"
                + "  - expected event `LinePriced`, not emitted\n"
                + "  - expected event `Seen`, not emitted\n"
                + "  - expected external call `audit.log`, not made\n"
                + "  - expected external call `inventory.reserve`, not made", failure(report, "missing"));
    }

    @Test
    void aPlainEventIsExpectedOnce() {
        Report report = calcTest(ctx -> {
            emit(ctx.effects(), "Added", 2);
            ctx.effects().verify();
        }).execute();
        assertEquals("side effects do not match FR-001:\n  - event `Added`: expected 1, emitted 2",
                failure(report, "add"));
    }

    @Test
    void aTestThatDoesNotVerifyPassesWhenTheEffectsMatch() {
        Report report = calcTest(ctx -> {
            ctx.effects().event("Setup");
            ctx.effects().clear();
            ctx.effects().event("Added");
        }).execute();
        assertPassed(report, "add");
    }

    @Test
    void aTestThatDoesNotVerifyIsCheckedWhenItEnds() {
        Report report = calcTest(ctx -> {
            ctx.effects().event("Added");
            ctx.effects().event("Oops");
        }).execute();
        assertEquals("side effects do not match FR-001" + AUTO + ":\n  - undeclared event `Oops`",
                failure(report, "add"));
        assertEquals("side effects do not match FR-001" + AUTO + ":\n  - expected event `Added`, not emitted",
                failure(calcTest(ctx -> {}).execute(), "add"));
    }

    @Test
    void assertNoneReplacesTheAutomaticCheck() {
        // FR-001 expects `Added`: the automatic check would fail.
        assertPassed(calcTest(ctx -> {
            ctx.effects().assertNone();
            ctx.effects().clear();
        }).execute(), "add");
        assertEquals("expected no side effects:\n  - undeclared event `Audit`",
                failure(calcTest(ctx -> {
                    ctx.effects().event("Audit");
                    ctx.effects().assertNone();
                }).execute(), "add"));
    }

    @Test
    void aFailingVerifyIsNotCheckedAgain() {
        Report report = calcTest(ctx -> {
            try {
                ctx.effects().verify();
            } catch (SpecFailure expected) {
                // the test decides; the flag is set either way
            }
        }).execute();
        assertPassed(report, "add");
    }

    @Test
    void aFailingTestKeepsItsOwnFailure() {
        String message = failure(calcTest(ctx -> fail("boom")).execute(), "add");
        assertEquals("boom", message);
    }

    @Test
    void requirementsWithoutSideEffectsAreNotChecked() {
        Report report = tally()
                .test("FR-002", "read", ctx -> ctx.effects().event("Anything"))
                .testFor(List.of("FR-002", "FR-001"), "both", ctx -> {
                    emit(ctx.effects(), "LinePriced", 1);
                    call(ctx.effects(), "inventory", "reserve", 1);
                    call(ctx.effects(), "audit", "log", 1);
                })
                .execute();
        assertPassed(report, "read");
        assertEquals("side effects do not match FR-001" + AUTO + ":\n"
                + "  - event `LinePriced`: expected 2, emitted 1\n"
                + "  - expected event `Seen`, not emitted", failure(report, "both"));
    }

    @Test
    void irVersion1IsRejected() {
        var error = assertThrows(ConfigurationError.class,
                () -> base().withIrJson("{\"sdd_ir\": 1, \"specs\": []}").execute());
        assertContains(error.getMessage(), "spec document version 1 is not supported (expected 2)");
    }
}
