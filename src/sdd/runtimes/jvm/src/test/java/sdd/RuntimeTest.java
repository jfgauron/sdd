package sdd;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.function.UnaryOperator;
import java.util.stream.IntStream;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.DynamicNode;
import org.junit.jupiter.api.DynamicTest;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.opentest4j.TestAbortedException;

import sdd.Report.CoverageLine;
import sdd.Report.Outcome;
import sdd.Report.Status;

/**
 * End-to-end tests of the runner on src/test/fixtures/calc.spec.yaml (read through
 * {@code sdd export}, so the sdd CLI must be installed). Run them with {@code sdd test -- mvn test}.
 */
class RuntimeTest {
    @TempDir
    static Path temporary;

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

    /** Writes added.log in {@code directory}, if there is one. */
    static long add(long a, long b, Path directory, String role) throws CalcError {
        if (!role.equals("user")) {
            throw new CalcError("FORBIDDEN");
        }
        if (a >= 1000 || b >= 1000) {
            throw new CalcError("TOO_BIG");
        }
        if (directory != null) {
            write(directory, "added.log");
        }
        return a + b;
    }

    static void write(Path directory, String name) {
        try {
            Files.writeString(directory.resolve(name), "x");
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    static Path newDirectory() throws IOException {
        return Files.createTempDirectory(temporary, "sdd");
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
        return new Runner().specs("src/test/fixtures/calc.spec.yaml").strict(true).perfRuns(5).filter(null);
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

    /** The code under test, which works in a directory. */
    interface Code {
        Object run(Path directory) throws Exception;
    }

    /** Calls {@code f} through the contract of add, in a new directory. */
    static Object addAs(TestContext ctx, Object input, Code f) throws IOException {
        Path directory = newDirectory();
        return ctx.contract("add").directory(directory).call(input, i -> f.run(directory));
    }

    static Runner withAuthz(Runner r) {
        return r.authorization("add", (role, ctx) ->
                addAs(ctx, new AddInput(1, 2), directory -> add(1, 2, directory, role)));
    }

    static void adds(TestContext ctx) throws IOException {
        assertEquals(3L, addAs(ctx, new AddInput(1, 2), directory -> add(1, 2, directory, "user")));
    }

    static Runner withTest(Runner r) {
        return r.test("FR-001", "add_numbers", RuntimeTest::adds);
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

    /** Everything except a test of FR-001, and that test. */
    static Runner calcTest(Runner.RequirementTest f) {
        return with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf, RuntimeTest::withAuthz)
                .test("FR-001", "add", f);
    }

    /** Everything except the authorization of add, and that. */
    static Runner calcAuthz(Runner.AuthorizationBinding f) {
        return with(RuntimeTest::withRule, RuntimeTest::withDoor, RuntimeTest::withPerf, RuntimeTest::withTest)
                .authorization("add", f);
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
        Report report = calcTest(ctx -> addAs(ctx, new AddInput(1, 2), directory -> {
            write(directory, "oops");
            return add(1, 2, directory, "user");
        })).execute();
        assertEquals("side effects do not match FR-001:\n  - undeclared created file `oops`", failure(report, "add"));
    }

    @Test
    void aSideEffectThatDoesNotHappenFails() {
        Report report = calcTest(ctx -> addAs(ctx, new AddInput(1, 2), directory -> 3)).execute();
        assertContains(failure(report, "add"), "expected created file `added.log`, none");
    }

    @Test
    void aFileOutsideTheDirectoryFails() {
        Report report = calcTest(ctx -> addAs(ctx, new AddInput(1, 2), directory -> {
            write(directory.getParent(), "outside");
            return add(1, 2, directory, "user");
        })).execute();
        assertContains(failure(report, "add"), "outside, outside its directory");
    }

    @Test
    void contractInputIsValidated() {
        String message = failure(
                calcTest(ctx -> ctx.contract("add").call(Map.of("a", 1, "b", "2"), i -> 3)).execute(), "add");
        assertContains(message, "add input violates its schema");
        assertContains(message, "  - b: ");
    }

    @Test
    void contractOutputIsValidated() {
        Report report = calcTest(ctx -> ctx.contract("add").call(new AddInput(1, 2), i -> "three")).execute();
        assertContains(failure(report, "add"), "add output violates its schema");
    }

    @Test
    void undeclaredErrorFails() {
        Report report = calcTest(ctx -> ctx.contract("add").call(new AddInput(1, 2), i -> {
            throw new SpecError("UNUSED");
        })).execute();
        assertContains(failure(report, "add"), "which the contract does not declare in raises");
    }

    @Test
    void expectedErrorHelper() {
        Report report = calcTest(ctx -> {
            ContractGuard guard = ctx.contract("add");
            guard.expectError("ERR-001", new AddInput(1000, 1), i -> add(i.a(), i.b(), null, "user"));
            guard.expectError("ERR-001", new AddInput(1, 1), i -> add(i.a(), i.b(), null, "user"));
        }).execute();
        assertContains(failure(report, "add"), "expected ERR-001 (TOO_BIG), but `add` succeeded");
    }

    @Test
    void forbiddenRoleThatGetsThroughFails() {
        assertContains(failure(calcAuthz((role, ctx) -> adds(ctx)).execute(), "calc::add[as-guest]"),
                "role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))");
    }

    @Test
    void refusedCallWithSideEffectsFails() {
        Report report = calcAuthz((role, ctx) -> addAs(ctx, new AddInput(1, 2), directory -> {
            write(directory, "audit");
            return add(1, 2, directory, role);
        })).execute();
        String message = failure(report, "calc::add[as-guest]");
        assertContains(message, "refused call had side effects");
        assertContains(message, "undeclared created file `audit`");
    }

    @Test
    void refusedCallThatNobodySawFails() {
        Report report = calcAuthz((role, ctx) -> add(1, 2, null, role)).execute();
        assertContains(failure(report, "calc::add[as-guest]"), "nobody saw what the refused call of `add` did");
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
    void aFailingTestKeepsItsOwnFailure() {
        Report report = calcTest(ctx -> {
            addAs(ctx, new AddInput(1, 2), directory -> 3);
            fail("boom");
        }).execute();
        assertEquals("boom", failure(report, "add"));
    }

    /** Strict mode applies: a requirement without a passing test must fail the build. */
    @Test
    void anAbortedTestIsSkippedAndDoesNotCover() throws Throwable {
        Runner runner = calcTest(ctx -> addAs(ctx, new AddInput(1, 2), directory -> {
            Assumptions.assumeTrue(false, "no printer");
            return 3;
        }));
        Report report = runner.execute();
        assertEquals(new Outcome(Status.SKIPPED, "Assumption failed: no printer"), report.outcome("add"));
        CoverageLine line = report.coverage().get(0);
        assertEquals("skipped", line.status(), line::toString);
        assertFalse(report.testsFailed());
        assertTrue(report.strictFailed());

        for (DynamicNode node : runner.tests().toList()) {
            var test = ((DynamicTest) node).getExecutable();
            switch (node.getDisplayName()) {
                case "add" -> assertThrows(TestAbortedException.class, test);
                case Runner.COVERAGE_TEST -> assertContains(
                        assertThrows(SpecFailure.class, test).getMessage(), "skipped FR-001");
                default -> test.execute();
            }
        }

        assertFalse(calcTest(ctx -> Assumptions.abort("no printer")).test("FR-001", "other", RuntimeTest::adds)
                .execute().failed());
    }

    /** What the JVM and the tools around it do is not a side effect of the function. */
    @Test
    void theWorkOfTheJvmIsNotASideEffect() {
        Report report = calcTest(ctx -> addAs(ctx, new AddInput(1, 2), directory -> {
            System.out.println("printed by the function");
            System.err.println("printed by the function");
            System.gc();
            IntStream.range(0, 1000).parallel().mapToObj(i -> "n" + i).toList();
            var thread = Executors.newSingleThreadExecutor();
            try {
                return thread.submit(() -> add(1, 2, directory, "user")).get();
            } finally {
                thread.shutdown();
            }
        })).execute();
        assertEquals(Status.PASSED, report.outcome("add").status(), report::toString);
    }

    /** The environment of this process cannot change: run the tests in another one. */
    @Test
    void withoutASessionSideEffectsAreUnproven() throws Exception {
        var command = new ProcessBuilder(Path.of(System.getProperty("java.home"), "bin", "java").toString(),
                "-cp", System.getProperty("java.class.path"), WithoutSession.class.getName(), temporary.toString())
                .redirectErrorStream(true);
        command.environment().remove("SDD_SESSION");
        command.environment().remove("SDD_UNSEEN");
        Process process = command.start();
        String told = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        assertEquals(0, process.waitFor(), told);
        assertContains(told, "unproven FR-001 Add numbers  (its side effects are not proven: run the tests with `sdd test`");
        assertContains(told, "tests failed: false, strict failed: true");
    }

    static final class WithoutSession {
        public static void main(String[] args) {
            temporary = Path.of(args[0]);
            Report report = complete().execute();
            System.out.println("tests failed: " + report.testsFailed() + ", strict failed: " + report.strictFailed());
        }
    }

    @Test
    void irVersion1IsRejected() {
        var error = assertThrows(ConfigurationError.class,
                () -> base().withIrJson("{\"sdd_ir\": 1, \"specs\": []}").execute());
        assertContains(error.getMessage(), "spec document version 1 is not supported (expected 4)");
    }
}
