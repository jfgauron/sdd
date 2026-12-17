package sdd;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import sdd.Report.CoverageLine;
import sdd.Report.Status;

/** Tests of the interface guard on src/test/fixtures/interfaces: a command, an event and a file. */
class InterfaceTest {
    private static final Path HERE = Path.of("src/test/fixtures/interfaces");

    @TempDir
    Path dir;

    static Runner tool() {
        Runner runner = new Runner().specs("src/test/fixtures/interfaces").strict(true).filter(null);
        return runner
                .rule("BR-001", row -> {
                    Answer answer = runner.context().interfaceOf("greet").directory(HERE)
                            .use(Map.of("name", row.getString("name"))).expect("0");
                    return Map.of("printed", answer.text("stdout").strip());
                })
                .authorization("greet", (role, ctx) -> ctx.interfaceOf("greet")
                        .directory(HERE)
                        .environment("ROLE", role)
                        .use(Map.of("name", "Ada"))
                        .orThrow());
    }

    /** Every item of the spec; words are kept in {@code dir}. */
    static Runner complete(Path dir) {
        return tool()
                .test("FR-001", "greets", InterfaceTest::greets)
                .test("FR-002", "takes_words", ctx -> takesWords(ctx, dir))
                .test("FR-003", "logs", logs("1"));
    }

    private static void greets(TestContext ctx) {
        InterfaceGuard greet = ctx.interfaceOf("greet").directory(HERE);
        Answer seen = greet.use(Map.of("name", "Ada", "environment", Map.of("GREETING", "Hi"))).expect("0");
        assertEquals("Hi, Ada!\n", seen.text("stdout"));
        greet.use(Map.of("name", "bad")).expect("ERR-001");
        greet.use().expect("2");
    }

    /** Keeps a log, in the new directory that sdd makes for the test. */
    private static Runner.RequirementTest logs(String log) {
        return ctx -> ctx.interfaceOf("greet")
                .use(Map.of("name", "Ada", "environment", Map.of("LOG", log))).expect("0");
    }

    private static void takesWords(TestContext ctx, Path dir) {
        InterfaceGuard said = ctx.interfaceOf("word_said").directory(dir).receive(delivery -> {
            var word = delivery.payload().path("word");
            if (!word.isString() || word.asString().equals("bad")) {
                throw new SpecError("BAD_WORD");
            }
            Files.writeString(dir.resolve("words.json"), Json.toJson(List.of(word)).toString());
        });
        said.use(Map.of("payload", Map.of("word", "hi"))).expect("accepted");
        for (Object refused : List.of("bad", 3)) {
            said.use(Map.of("payload", Map.of("word", refused))).expect("ERR-001");
        }
        ctx.interfaceOf("word_list").directory(dir).use().expect("written");
    }

    @Test
    void interfacesAreUsedAndCovered() {
        Report report = complete(dir).execute();
        assertFalse(report.failed(), report::toString);
        assertEquals(11, report.coverage().size());
    }

    @Test
    void outcomesThatNoPassingTestSawAreMissing() {
        Report report = tool()
                .test("FR-001", "around", ctx -> {})
                .test("FR-002", "fails", ctx -> ctx.interfaceOf("greet").directory(HERE).use().expect("0"))
                .execute();
        RuntimeTest.assertContains(RuntimeTest.failure(report, "fails"), "`greet`: expected 0, got outcome 2");
        Map<String, CoverageLine> lines = new HashMap<>();
        report.coverage().forEach(line -> lines.put(line.item(), line));
        for (CoverageLine wanted : List.of(
                new CoverageLine("tool", "FR-001 Greet someone", "unproven",
                        "no passing test of it used `greet` through sdd"),
                new CoverageLine("tool", "outcome 2 of `greet`", "missing", "no passing test saw it"),
                new CoverageLine("tool", "outcome 0 of `greet`", "passed", "2 test(s)"))) {
            assertEquals(wanted, lines.get(wanted.item()));
        }
    }

    private static void assertBroken(String told, Runner.RequirementTest test) {
        RuntimeTest.assertContains(
                RuntimeTest.failure(tool().test("FR-001", "broken", test).execute(), "broken"), told);
    }

    @Test
    void interfacesThatBreakTheirContractFail() {
        assertBroken("gave the outcome 3, which the contract does not declare",
                ctx -> ctx.interfaceOf("greet").use(Map.of("name", "crash")));
        assertBroken("stdout does not match",
                ctx -> ctx.interfaceOf("greet").use(Map.of("name", "Ada", "environment", Map.of("GREETING", "hi"))));
        assertBroken("is a cli interface", ctx -> ctx.contract("greet"));
        assertBroken("with receive", ctx -> ctx.interfaceOf("word_said").use());
        assertBroken("sdd uses the real one, not a function",
                ctx -> ctx.interfaceOf("greet").receive(delivery -> {}).use());
        assertBroken("which is not in the spec's error catalog",
                ctx -> ctx.interfaceOf("word_said")
                        .receive(delivery -> {
                            throw new IllegalStateException("a bug");
                        })
                        .use(Map.of("payload", Map.of("word", "hi"))));
    }

    @Test
    void aNullVariableIsRemovedAndAGuardDoesNotChange() {
        Report report = tool().test("FR-001", "roles", ctx -> {
            InterfaceGuard guest = ctx.interfaceOf("greet").environment("ROLE", "guest");
            guest.environment("ROLE", null).use(Map.of("name", "Ada")).expect("0");
            guest.use(Map.of("name", "Ada")).expect("ERR-002");
        }).execute();
        assertEquals(Status.PASSED, report.outcome("roles").status(), report::toString);
    }

    @Test
    void aFunctionIsNotAnInterface() {
        Report report = RuntimeTest.calcTest(ctx -> ctx.interfaceOf("add")).execute();
        assertTrue(RuntimeTest.failure(report, "add").contains("contract `add` is a function: use contract(\"add\")"));
        assertThrows(IllegalStateException.class, () -> new Runner().context());
    }

    @Test
    void aFailureOfTheGuardIsNotADenial() {
        Runner runner = new Runner().filter(null).withIrJson("""
                {"sdd_ir": 4, "specs": [{"source": "x", "spec": {"feature": "x", "title": "X",
                 "requirements": {}, "rules": {}, "states": {}, "errors": {}, "performance": {},
                 "contracts": {"go": {"kind": "cli", "mode": "exchange", "outcomes": ["0"], "roles": true,
                                     "raises": []}},
                 "security": {"authz": {"guest": []}, "denied_error": null}}}]}
                """);
        runner.authorization("go", (role, ctx) -> ctx.interfaceOf("go").receive(delivery -> {}).use().orThrow());
        RuntimeTest.failure(runner.execute(), "x::go[as-guest]");
    }

    @Test
    void aRefusedCallThatChangesAFileFails() {
        Report report = tool().authorization("greet", (role, ctx) -> {
            ctx.interfaceOf("greet").environment("LOG", "1").use(Map.of("name", "Ada"));
            throw new SpecError("NOT_ALLOWED");
        }).execute();
        RuntimeTest.assertContains(RuntimeTest.failure(report, "tool::greet[as-guest]"),
                "undeclared created file `log/Ada.txt`");
    }

    private static void assertFails(String told, String requirement, Runner.RequirementTest test) {
        Report report = tool().test(requirement, "fails", test).execute();
        RuntimeTest.assertContains(RuntimeTest.failure(report, "fails"), told);
    }

    @Test
    void sideEffectsOfAnInterfaceAreChecked() {
        assertFails("expected created file `log/*.txt`, none", "FR-003", logs(""));
    }

    @Test
    void anAnswerThatNobodyCheckedFails() {
        assertFails("`greet` was used, but its outcome was never checked: add .expect(...)", "FR-001",
                ctx -> ctx.interfaceOf("greet").use(Map.of("name", "Ada")));
    }

    @Test
    void aProblemFailsTheTestThatCatchesIt() {
        assertFails("gave the outcome 3, which the contract does not declare", "FR-001", ctx ->
                assertThrows(SpecFailure.class, () -> ctx.interfaceOf("greet").use(Map.of("name", "crash"))));
    }

    @Test
    void aFailedAssertionOfAReceiverFailsTheTest() {
        assertFails("wrong word", "FR-002", ctx -> ctx.interfaceOf("word_said").receive(delivery -> {
            throw new AssertionError("wrong word");
        }).use(Map.of("payload", Map.of("word", "hi"))));
    }

    @Test
    void aServiceThatTheWiringDoesNotHave() {
        assertFails("printer", "FR-001", ctx -> ctx.service("printer").address());
    }

    @Test
    void aContractThatIsUsedAfterItsTestFails() {
        List<InterfaceGuard> kept = new ArrayList<>();
        tool().test("FR-001", "keeps", ctx -> kept.add(ctx.interfaceOf("greet"))).execute();
        var error = assertThrows(SpecFailure.class, () -> kept.get(0).use(Map.of("name", "Ada")));
        RuntimeTest.assertContains(error.getMessage(), "used after the end of its test");
    }
}
