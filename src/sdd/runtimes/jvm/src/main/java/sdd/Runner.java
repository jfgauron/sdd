package sdd;

import java.io.IOException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;
import java.util.stream.Stream;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.DynamicContainer;
import org.junit.jupiter.api.DynamicNode;
import org.junit.jupiter.api.DynamicTest;
import org.junit.jupiter.api.function.Executable;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.opentest4j.TestAbortedException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

import sdd.Report.CoverageLine;
import sdd.Report.Outcome;
import sdd.Report.Status;

/**
 * Builds and runs the spec tests: tests generated from the specs (decision-table rows,
 * state machines, performance budgets, the authorization matrix) plus the requirement
 * tests you register, then a coverage report. Return {@link #tests()} from a JUnit
 * {@code @TestFactory}:
 *
 * <pre>{@code
 * @TestFactory
 * Stream<DynamicNode> spec() {
 *     return new Runner()
 *             .specs("spec")
 *             .strict(true)
 *             .rule("BR-001", row -> Map.of("status", approve(row.getLong("total_cents"))))
 *             .stateMachine("order", new OrderLifecycle())
 *             .performance("place_order", () -> { var svc = setup(); return () -> svc.placeOrder(...); })
 *             .authorization("place_order", (role, ctx) -> placeAs(role, ctx))
 *             .test("FR-001", "place order for in-stock items", SpecTest::placeOrderForInStockItems)
 *             .tests();
 * }
 * }</pre>
 *
 * Errors are matched to the spec's error catalog by code: throw an exception with a
 * {@code code()} (or {@code getCode()}) method returning the error's code, e.g.
 * {@code "CART_EMPTY"}, or implement {@link ErrorCode}.
 */
public final class Runner {
    /** A decision-table binding: return the outputs (a map or an object), or throw the row's error. */
    @FunctionalInterface
    public interface RuleBinding {
        Object apply(Row row) throws Exception;
    }

    /** Uses a contract through {@code ctx} as {@code role}, with otherwise valid inputs. */
    @FunctionalInterface
    public interface AuthorizationBinding {
        void call(String role, TestContext ctx) throws Exception;
    }

    /** Does the setup and returns the code to time. */
    @FunctionalInterface
    public interface PerformanceBinding {
        Timed setup() throws Exception;
    }

    /** The code a performance test times. */
    @FunctionalInterface
    public interface Timed {
        void run() throws Exception;
    }

    /**
     * A requirement test. When it passes, sdd compares what left the program with the
     * {@code side_effects} of its requirements, and requires that each answer of an interface was
     * checked with {@code expect}.
     */
    @FunctionalInterface
    public interface RequirementTest {
        void run(TestContext ctx) throws Exception;
    }

    @FunctionalInterface
    private interface Body {
        void run(TestContext ctx) throws Throwable;
    }

    private interface StateCheck {
        void check(String name, Spec.StateMachineSpec spec, String source) throws Exception;
    }

    private record Key(String feature, String kind, String name) {}

    /** {@code feature} is the index of its spec, {@code requirements} those that it shows. */
    private record Case(String name, Integer feature, List<Key> keys, List<String> requirements, Body body,
            String skip) {}

    private record Registered(List<String> ids, String name, RequirementTest f) {}

    record Ref(int spec, String id) {}

    /** One use of a contract by a test ({@code outcome} is null for a function). */
    record Use(String test, String feature, String contract, String outcome) {}

    /** A requirement ({@code feature:FR-001}) that a test shows. */
    private record Proof(String test, String requirement) {}

    /** The kinds that run in a process of their own. */
    private static final Set<String> OUTSIDE = Set.of("cli", "http", "graphql", "grpc");

    /** The test that prints the coverage report (and enforces strict mode). */
    public static final String COVERAGE_TEST = "sdd spec coverage";

    private List<String> specPaths = List.of("spec");
    private Path root = Path.of(System.getProperty("user.dir"));
    private boolean strict;
    private boolean parallel;
    private int perfRuns = 30;
    private String filter = emptyToNull(System.getProperty("sdd.filter"));
    private String irJson;
    private final Map<String, RuleBinding> rules = new LinkedHashMap<>();
    private final Map<String, StateCheck> states = new LinkedHashMap<>();
    private final Map<String, PerformanceBinding> performance = new LinkedHashMap<>();
    private final Map<String, AuthorizationBinding> authorization = new LinkedHashMap<>();
    private final List<Registered> tests = new ArrayList<>();
    /** That of the binding that runs in this thread: tests can run at the same time. */
    private final ThreadLocal<TestContext> current = new InheritableThreadLocal<>();

    /** Spec files or directories, relative to the project root (default: {@code "spec"}). */
    public Runner specs(String... paths) {
        specPaths = List.of(paths);
        return this;
    }

    /** The folder {@code sdd export} runs in (default: the working directory, i.e. the project). */
    public Runner root(Path dir) {
        root = dir;
        return this;
    }

    /** Use an already exported spec document instead of running {@code sdd export}. */
    public Runner withIrJson(String json) {
        irJson = json;
        return this;
    }

    /** Fail the run when a spec item has no passing test (not enforced on filtered runs). */
    public Runner strict(boolean strict) {
        this.strict = strict;
        return this;
    }

    /**
     * Let tests of commands and servers run at the same time, in as many threads as JUnit has
     * ({@code junit.jupiter.execution.parallel.enabled=true} in junit-platform.properties). The
     * others run afterwards, one after another: they call code in this process, where nobody can
     * tell apart what two threads do.
     */
    public Runner parallel(boolean parallel) {
        this.parallel = parallel;
        return this;
    }

    /** Timed runs per performance budget (default 30). */
    public Runner perfRuns(int runs) {
        perfRuns = Math.max(1, runs);
        return this;
    }

    /**
     * Run only the tests whose name contains {@code text} (default: the {@code sdd.filter}
     * system property, e.g. {@code mvn test -Dsdd.filter=BR-001}). Strict mode is not
     * enforced on filtered runs.
     */
    public Runner filter(String text) {
        filter = emptyToNull(text);
        return this;
    }

    /** Bind a business rule: called once per decision-table row with that row's inputs. */
    public Runner rule(String id, RuleBinding f) {
        rules.put(id, f);
        return this;
    }

    /** Bind a state machine: every (from, to) pair is tried. */
    public <E> Runner stateMachine(String name, StateMachine<E> machine) {
        states.put(name, (n, spec, source) -> checkState(machine, n, spec, source));
        return this;
    }

    /** Bind a performance budget: {@code setup} returns the code to time. */
    public Runner performance(String contract, PerformanceBinding setup) {
        performance.put(contract, setup);
        return this;
    }

    /**
     * Bind the authorization matrix for a contract: {@code f(role, ctx)} uses it as
     * {@code role}, with otherwise valid inputs. Use the contract through {@code ctx}: a refused call
     * must have no side effects.
     */
    public Runner authorization(String contract, AuthorizationBinding f) {
        authorization.put(contract, f);
        return this;
    }

    /** What a test gets, for the bindings of a rule, a state machine or a budget, which get none. */
    public TestContext context() {
        TestContext found = current.get();
        if (found == null) {
            throw new IllegalStateException("context: use it inside a binding, when the runner runs");
        }
        return found;
    }

    /** Register a test that verifies one spec item (e.g. {@code "FR-001"}). */
    public Runner test(String id, String name, RequirementTest f) {
        return testFor(List.of(id), name, f);
    }

    /** Register a test that verifies several spec items. */
    public Runner testFor(List<String> ids, String name, RequirementTest f) {
        tests.add(new Registered(List.copyOf(ids), name, f));
        return this;
    }

    // --- running ---------------------------------------------------------------------

    /**
     * The tests, for a JUnit {@code @TestFactory}. The last one, {@value #COVERAGE_TEST},
     * prints the coverage report and fails in strict mode when an item is not covered.
     */
    public Stream<DynamicNode> tests() {
        Plan plan = plan();
        Map<String, Outcome> outcomes = Collections.synchronizedMap(new TreeMap<>());
        List<DynamicNode> together = new ArrayList<>();
        List<DynamicNode> nodes = new ArrayList<>();
        for (Case c : plan.cases) {
            if (!selected(c)) {
                continue;
            }
            boolean alone = !parallel || alone(plan, c);
            ExecutionMode mode = alone ? ExecutionMode.SAME_THREAD : ExecutionMode.CONCURRENT;
            (alone ? nodes : together).add(test(c.name(), mode, () -> {
                if (c.body() == null) {
                    outcomes.put(c.name(), new Outcome(Status.SKIPPED, c.skip()));
                    Assumptions.abort(c.skip());
                }
                Throwable error = run(plan, c, outcomes);
                if (error instanceof SpecFailure failure) {
                    // Name the test: build tools do not always show dynamic tests' names.
                    SpecFailure named = new SpecFailure("[" + c.name() + "] " + failure.getMessage(), failure.getCause());
                    named.setStackTrace(failure.getStackTrace());
                    throw named;
                }
                if (error != null) {
                    throw Errors.sneaky(error);
                }
            }));
        }
        if (!together.isEmpty()) {
            // It ends when all its tests ended.
            nodes.add(0, DynamicContainer.dynamicContainer(
                    to -> to.displayName("spec").executionMode(ExecutionMode.SAME_THREAD).children(together)));
        }
        nodes.add(test(COVERAGE_TEST, ExecutionMode.SAME_THREAD, () -> {
            Report report = finish(plan, outcomes);
            if (report.strictFailed()) {
                List<String> lines = report.coverage().stream()
                        .filter(l -> !l.status().equals("passed"))
                        .map(l -> l.feature() + ": " + l.status() + " " + l.item() + "  (" + l.detail() + ")")
                        .toList();
                throw new SpecFailure("strict: some spec items are not covered by a passing test:\n  "
                        + String.join("\n  ", lines));
            }
        }));
        return nodes.stream();
    }

    /** If no other test can run beside it: it can call code in this process, or it takes the time. */
    private static boolean alone(Plan plan, Case c) {
        if (c.feature() == null || c.keys().stream().anyMatch(key -> key.kind().equals("performance"))) {
            return true;
        }
        Stream<Spec.Contract> contracts = c.requirements().isEmpty()
                ? plan.index.spec(c.feature()).contracts.values().stream()
                : c.keys().stream().filter(key -> key.kind().equals("requirement")).map(key -> {
                    Spec spec = plan.index.spec(key.feature());
                    return spec.contracts.get(spec.requirements.get(key.name()).contract());
                });
        return !contracts.allMatch(contract -> contract != null && OUTSIDE.contains(contract.kind()));
    }

    private static DynamicTest test(String name, ExecutionMode mode, Executable body) {
        return DynamicTest.dynamicTest(to -> to.displayName(name).executionMode(mode).executable(body));
    }

    /** Run every test now, print the coverage report and return the results. */
    public Report execute() {
        Plan plan = plan();
        Map<String, Outcome> outcomes = Collections.synchronizedMap(new TreeMap<>());
        for (Case c : plan.cases) {
            if (!selected(c)) {
                continue;
            }
            if (c.body() == null) {
                outcomes.put(c.name(), new Outcome(Status.SKIPPED, c.skip()));
            } else {
                run(plan, c, outcomes);
            }
        }
        return finish(plan, outcomes);
    }

    private boolean selected(Case c) {
        return filter == null || c.name().contains(filter);
    }

    private Throwable run(Plan plan, Case c, Map<String, Outcome> outcomes) {
        Talk talk = new Talk(c.name(), root, specPaths, c.requirements());
        TestContext ctx = new TestContext(plan, c.name(), c.feature(), talk);
        current.set(ctx);
        Throwable error = null;
        try {
            c.body().run(ctx);
        } catch (Throwable thrown) {
            error = thrown;
        } finally {
            current.remove();
        }
        error = finish(plan, c, talk, error);
        Status status = error == null ? Status.PASSED
                : error instanceof TestAbortedException ? Status.SKIPPED : Status.FAILED;
        outcomes.put(c.name(), new Outcome(status, error == null ? "" : describe(error)));
        return error;
    }

    /** Ask sdd what it saw. A failed test keeps its own failure. */
    private static Throwable finish(Plan plan, Case c, Talk talk, Throwable error) {
        JsonNode found;
        try {
            found = talk.finish();
        } catch (SpecFailure problem) {
            return error == null ? problem : error;
        }
        if (error != null) {
            return error;
        }
        found.path("proven").forEach(ref -> plan.proven.add(new Proof(c.name(), ref.asString())));
        found.path("unproven").properties().forEach(why ->
                plan.unproven.put(new Proof(c.name(), why.getKey()), why.getValue().asString()));
        List<String> problems = new ArrayList<>();
        found.path("problems").forEach(problem -> problems.add(problem.asString()));
        problems.addAll(talk.untold());
        return problems.isEmpty() ? null : new SpecFailure(String.join("\n", problems));
    }

    private static String describe(Throwable error) {
        if ((error instanceof AssertionError || error instanceof TestAbortedException) && error.getMessage() != null) {
            return error.getMessage();
        }
        return error.toString();
    }

    private Report finish(Plan plan, Map<String, Outcome> outcomes) {
        Map<String, Outcome> snapshot;
        synchronized (outcomes) {
            snapshot = new TreeMap<>(outcomes);
        }
        boolean testsFailed = snapshot.values().stream().anyMatch(o -> o.status() == Status.FAILED);
        boolean partial = filter != null;
        List<CoverageLine> coverage = coverage(plan, snapshot);
        boolean uncovered = coverage.stream().anyMatch(l -> !l.status().equals("passed"));
        boolean strictFailed = strict && !partial && !testsFailed && uncovered;
        Report report = new Report(Collections.unmodifiableMap(snapshot), coverage, testsFailed, strictFailed);
        printCoverage(plan.index, report, strict && partial);
        return report;
    }

    // --- planning --------------------------------------------------------------------

    static final class Plan {
        final Index index;
        private final List<Case> cases = new ArrayList<>();
        final Set<Use> uses = ConcurrentHashMap.newKeySet();
        private final Set<Proof> proven = ConcurrentHashMap.newKeySet();
        /** Why a test that passed did not prove the side effects. */
        private final Map<Proof, String> unproven = new ConcurrentHashMap<>();

        Plan(Index index) {
            this.index = index;
        }
    }

    private Plan plan() {
        Index index = new Index(loadIr());
        List<String> problems = new ArrayList<>();
        Map<Ref, RuleBinding> ruleBindings = resolveAll(index, rules, "rules", "rule", problems);
        Map<Ref, StateCheck> stateBindings = resolveAll(index, states, "states", "stateMachine", problems);
        Map<Ref, PerformanceBinding> perfBindings =
                resolveAll(index, performance, "performance", "performance", problems);
        Map<Ref, AuthorizationBinding> authzBindings =
                resolveAll(index, authorization, "contracts", "authorization", problems);

        Plan plan = new Plan(index);
        for (int specIndex = 0; specIndex < index.specs.size(); specIndex++) {
            Spec spec = index.spec(specIndex);
            String feature = spec.feature;
            for (var entry : spec.rules.entrySet()) {
                String ruleId = entry.getKey();
                RuleBinding binding = ruleBindings.get(new Ref(specIndex, ruleId));
                for (int row = 1; row <= entry.getValue().decisionTable().size(); row++) {
                    int number = row;
                    plan.cases.add(new Case(
                            feature + "::" + ruleId + "[" + row + "]",
                            specIndex,
                            List.of(new Key(feature, "rule", ruleId)), List.of(),
                            binding == null ? null : ctx -> checkRuleRow(spec, ruleId, number, binding),
                            missingBinding("rule", ruleId)));
                }
            }
            for (var entry : spec.states.entrySet()) {
                String machine = entry.getKey();
                StateCheck binding = stateBindings.get(new Ref(specIndex, machine));
                for (String source : entry.getValue().transitions().keySet()) {
                    plan.cases.add(new Case(
                            feature + "::" + machine + "[" + source + "]",
                            specIndex,
                            List.of(new Key(feature, "state", machine)), List.of(),
                            binding == null ? null : ctx -> binding.check(machine, entry.getValue(), source),
                            missingBinding("stateMachine", machine)));
                }
            }
            for (var entry : spec.performance.entrySet()) {
                String contract = entry.getKey();
                Spec.Budget budget = entry.getValue();
                boolean latency = budget.p50Ms() != null || budget.p95Ms() != null || budget.p99Ms() != null;
                PerformanceBinding binding = perfBindings.get(new Ref(specIndex, contract));
                int runs = perfRuns;
                plan.cases.add(new Case(
                        feature + "::" + contract + "[performance]",
                        specIndex,
                        List.of(new Key(feature, "performance", contract)), List.of(),
                        binding == null || !latency ? null : ctx -> checkPerformance(contract, budget, binding, runs),
                        latency
                                ? missingBinding("performance", contract)
                                : "throughput budgets need a load test; only latency is checked here"));
            }
            if (!spec.security.authz().isEmpty()) {
                for (String contract : roleContracts(spec)) {
                    AuthorizationBinding binding = authzBindings.get(new Ref(specIndex, contract));
                    for (String role : spec.security.authz().keySet()) {
                        plan.cases.add(new Case(
                                feature + "::" + contract + "[as-" + role + "]",
                                specIndex,
                                List.of(new Key(feature, "authorization", contract)), List.of(),
                                binding == null ? null : ctx -> checkAuthorization(spec, contract, role, binding, ctx),
                                missingBinding("authorization", contract)));
                    }
                }
            }
        }

        for (Registered test : tests) {
            List<Key> keys = new ArrayList<>();
            List<String> requirements = new ArrayList<>();
            Integer feature = null;
            for (String id : test.ids()) {
                try {
                    Ref ref = index.resolve(id);
                    Spec spec = index.spec(ref.spec());
                    feature = ref.spec();
                    String kind = coverageKind(spec, ref.id());
                    if (kind != null) {
                        keys.add(new Key(spec.feature, kind, ref.id()));
                    }
                    if (spec.requirements.containsKey(ref.id())) {
                        requirements.add(spec.feature + ":" + ref.id());
                    }
                } catch (IllegalArgumentException e) {
                    problems.add(".test(" + quote(id) + ", " + quote(test.name()) + "): " + e.getMessage());
                }
            }
            plan.cases.add(new Case(test.name(), feature, keys, requirements, ctx -> test.f().run(ctx), null));
        }

        if (!problems.isEmpty()) {
            throw new ConfigurationError("invalid spec references:\n  " + String.join("\n  ", problems));
        }
        return plan;
    }

    private static <F> Map<Ref, F> resolveAll(
            Index index, Map<String, F> bindings, String section, String method, List<String> problems) {
        Map<Ref, F> resolved = new LinkedHashMap<>();
        for (var entry : bindings.entrySet()) {
            try {
                resolved.put(index.resolveIn(entry.getKey(), section, null), entry.getValue());
            } catch (IllegalArgumentException e) {
                problems.add("." + method + "(" + quote(entry.getKey()) + "): " + e.getMessage());
            }
        }
        return resolved;
    }

    private static String quote(String s) {
        return "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
    }

    private static String emptyToNull(String s) {
        return s == null || s.isBlank() ? null : s;
    }

    private static String missingBinding(String method, String name) {
        return "no binding: register one with ." + method + "(" + quote(name) + ", ...)";
    }

    private JsonNode loadIr() {
        JsonNode ir;
        if (irJson != null) {
            try {
                ir = Json.MAPPER.readTree(irJson);
            } catch (RuntimeException e) {
                throw new ConfigurationError("invalid spec document: " + e.getMessage());
            }
        } else {
            ir = export();
        }
        int version = ir.path("sdd_ir").asInt(-1);
        if (version != Spec.IR_VERSION) {
            throw new ConfigurationError("spec document version " + ir.path("sdd_ir") + " is not supported (expected "
                    + Spec.IR_VERSION + "); use the sdd CLI that matches this runtime");
        }
        return ir;
    }

    private JsonNode export() {
        SddCli.Ran ran;
        try {
            ran = SddCli.run(root, "export", specPaths, "");
        } catch (IOException e) {
            throw new ConfigurationError(e.getMessage() + ". Install the sdd CLI (pip install ./vendor/sdd) or set SDD_BIN.");
        }
        if (ran.status() != 0) {
            throw new ConfigurationError("`sdd export " + String.join(" ", specPaths) + "` failed:\n"
                    + ran.stderr().strip());
        }
        try {
            return Json.MAPPER.readTree(ran.stdout());
        } catch (RuntimeException e) {
            throw new ConfigurationError("cannot read the output of `sdd export`: " + e.getMessage());
        }
    }

    // --- coverage --------------------------------------------------------------------

    private static String coverageKind(Spec spec, String id) {
        if (spec.requirements.containsKey(id)) {
            return "requirement";
        } else if (spec.rules.containsKey(id)) {
            return "rule";
        } else if (spec.states.containsKey(id)) {
            return "state";
        }
        return null;
    }

    /** The contracts that the authorization matrix applies to. */
    private static List<String> roleContracts(Spec spec) {
        return spec.contracts.keySet().stream().filter(k -> spec.contracts.get(k).roles()).toList();
    }

    private static List<Key> coverageKeys(Index index) {
        List<Key> keys = new ArrayList<>();
        for (Spec spec : index.specs) {
            String f = spec.feature;
            spec.requirements.keySet().forEach(k -> keys.add(new Key(f, "requirement", k)));
            spec.contracts.forEach((k, contract) -> contract.outcomes()
                    .forEach(outcome -> keys.add(new Key(f, "outcome", k + "." + outcome))));
            spec.rules.keySet().forEach(k -> keys.add(new Key(f, "rule", k)));
            spec.states.keySet().forEach(k -> keys.add(new Key(f, "state", k)));
            spec.performance.keySet().forEach(k -> keys.add(new Key(f, "performance", k)));
            if (!spec.security.authz().isEmpty()) {
                roleContracts(spec).forEach(k -> keys.add(new Key(f, "authorization", k)));
            }
        }
        return keys;
    }

    private static String label(Index index, Key key) {
        Spec spec = index.spec(key.feature());
        String name = key.name();
        return switch (key.kind()) {
            case "requirement" -> name + " " + spec.requirements.get(name).title();
            case "outcome" -> "outcome " + name.substring(name.indexOf('.') + 1) + " of `"
                    + name.substring(0, name.indexOf('.')) + "`";
            case "rule" -> name + " " + spec.rules.get(name).title();
            case "state" -> "state machine `" + name + "`";
            case "authorization" -> "authorization for `" + name + "`";
            default -> "performance budget `" + name + "`";
        };
    }

    private static String hint(Key key) {
        String name = key.name();
        return switch (key.kind()) {
            case "requirement" -> "no test registered with .test(" + quote(name) + ", ...)";
            case "outcome" -> "no passing test saw it";
            case "rule" -> missingBinding("rule", name);
            case "state" -> missingBinding("stateMachine", name);
            case "authorization" -> missingBinding("authorization", name);
            default -> missingBinding("performance", name);
        };
    }

    private static boolean passed(Map<String, Outcome> outcomes, String test) {
        return outcomes.containsKey(test) && outcomes.get(test).status() == Status.PASSED;
    }

    /** The contract of a requirement when none of its passing tests used it, else null. */
    private static String unusedContract(Plan plan, Map<String, Outcome> outcomes, Key key) {
        if (!key.kind().equals("requirement")) {
            return null;
        }
        String contract = plan.index.spec(key.feature()).requirements.get(key.name()).contract();
        boolean used = plan.cases.stream()
                .filter(c -> c.keys().contains(key) && passed(outcomes, c.name()))
                .anyMatch(c -> plan.uses.stream().anyMatch(u -> u.test().equals(c.name())
                        && u.feature().equals(key.feature()) && u.contract().equals(contract)));
        return used ? null : contract;
    }

    /** Why nobody knows that the declared side effects of a requirement are the real ones, else null. */
    private static String whyUnproven(Plan plan, Map<String, Outcome> outcomes, Key key) {
        if (!key.kind().equals("requirement")) {
            return null;
        }
        Spec spec = plan.index.spec(key.feature());
        if (!spec.requirements.get(key.name()).sideEffects()) {
            return null;
        }
        String why = "no passing test of it used a contract";
        for (Case c : plan.cases) {
            if (!c.keys().contains(key) || !passed(outcomes, c.name())) {
                continue;
            }
            Proof shown = new Proof(c.name(), key.feature() + ":" + key.name());
            if (plan.proven.contains(shown)) {
                return null;
            }
            why = plan.unproven.getOrDefault(shown, why);
        }
        return "its side effects are not proven: " + (Talk.notSeen() == null ? why : Talk.notSeen());
    }

    private static List<CoverageLine> coverage(Plan plan, Map<String, Outcome> outcomes) {
        List<CoverageLine> lines = new ArrayList<>();
        for (Key key : coverageKeys(plan.index)) {
            List<Outcome> results = new ArrayList<>(plan.cases.stream()
                    .filter(c -> c.keys().contains(key))
                    .map(c -> outcomes.get(c.name()))
                    .filter(o -> o != null)
                    .toList());
            if (key.kind().equals("outcome")) {
                plan.uses.stream()
                        .filter(u -> u.feature().equals(key.feature()) && passed(outcomes, u.test())
                                && key.name().equals(u.contract() + "." + u.outcome()))
                        .forEach(u -> results.add(outcomes.get(u.test())));
            }
            String unused = unusedContract(plan, outcomes, key);
            String unproven = whyUnproven(plan, outcomes, key);
            long failed = results.stream().filter(o -> o.status() == Status.FAILED).count();
            long passed = results.stream().filter(o -> o.status() == Status.PASSED).count();
            String status;
            String detail;
            if (failed > 0) {
                status = "failed";
                detail = failed + " failing test(s)";
            } else if (passed > 0 && unused != null) {
                status = "unproven";
                detail = "no passing test of it used `" + unused + "` through sdd";
            } else if (passed > 0 && unproven != null) {
                status = "unproven";
                detail = unproven;
            } else if (passed > 0) {
                status = "passed";
                detail = results.size() + " test(s)";
            } else if (!results.isEmpty() && results.get(0).status() == Status.SKIPPED) {
                status = "skipped";
                detail = results.get(0).message();
            } else {
                status = "missing";
                detail = hint(key);
            }
            lines.add(new CoverageLine(key.feature(), label(plan.index, key), status, detail));
        }
        return Collections.unmodifiableList(lines);
    }

    private static void printCoverage(Index index, Report report, boolean notEnforced) {
        StringBuilder out = new StringBuilder();
        out.append("\n----------------------------- sdd spec coverage -----------------------------\n");
        for (Spec spec : index.specs) {
            List<CoverageLine> lines = report.coverage().stream()
                    .filter(l -> l.feature().equals(spec.feature))
                    .toList();
            long covered = lines.stream().filter(l -> l.status().equals("passed")).count();
            out.append(spec.feature).append(": ").append(covered).append('/').append(lines.size())
                    .append(" spec items covered\n");
            for (CoverageLine line : lines) {
                if (!line.status().equals("passed")) {
                    out.append(String.format("  %-8s %s  (%s)%n", line.status(), line.item(), line.detail()));
                }
            }
        }
        if (report.strictFailed()) {
            out.append("strict: some spec items are not covered by a passing test\n");
        } else if (notEnforced) {
            out.append("strict not enforced: tests were filtered\n");
        }
        System.out.print(out);
        System.out.flush();
    }

    // --- spec lookup -----------------------------------------------------------------

    /** The loaded specs, with ID lookup across them. */
    static final class Index {
        final List<Spec> specs = new ArrayList<>();

        Index(JsonNode ir) {
            ir.path("specs").forEach(entry -> specs.add(new Spec(entry.path("spec"))));
        }

        Spec spec(int i) {
            return specs.get(i);
        }

        Spec spec(String feature) {
            return specs.stream().filter(s -> s.feature.equals(feature)).findFirst().orElseThrow();
        }

        private static boolean hasId(Spec spec, String id) {
            return spec.requirements.containsKey(id) || spec.contracts.containsKey(id)
                    || spec.rules.containsKey(id) || spec.states.containsKey(id) || spec.errors.containsKey(id);
        }

        /** {@code "FR-001"} (unique across specs) or {@code "feature:FR-001"}. */
        Ref resolve(String reference) {
            int colon = reference.indexOf(':');
            if (colon >= 0) {
                String feature = reference.substring(0, colon);
                String id = reference.substring(colon + 1);
                for (int i = 0; i < specs.size(); i++) {
                    if (specs.get(i).feature.equals(feature) && hasId(specs.get(i), id)) {
                        return new Ref(i, id);
                    }
                }
                throw new IllegalArgumentException("unknown spec item '" + reference + "'");
            }
            List<Integer> matches = new ArrayList<>();
            for (int i = 0; i < specs.size(); i++) {
                if (hasId(specs.get(i), reference)) {
                    matches.add(i);
                }
            }
            if (matches.isEmpty()) {
                throw new IllegalArgumentException("unknown spec item '" + reference + "'");
            }
            if (matches.size() > 1) {
                throw new IllegalArgumentException(
                        "'" + reference + "' is ambiguous; write it as 'feature:" + reference + "'");
            }
            return new Ref(matches.get(0), reference);
        }

        /** Resolve and require the item to be in {@code section}; {@code prefer} breaks ties toward a spec. */
        Ref resolveIn(String reference, String section, Integer prefer) {
            if (prefer != null && !reference.contains(":") && inSection(specs.get(prefer), section, reference)) {
                return new Ref(prefer, reference);
            }
            Ref ref = resolve(reference);
            if (inSection(specs.get(ref.spec()), section, ref.id())) {
                return ref;
            }
            throw new IllegalArgumentException("'" + reference + "' is not in " + section);
        }

        private static boolean inSection(Spec spec, String section, String id) {
            return switch (section) {
                case "requirements" -> spec.requirements.containsKey(id);
                case "contracts" -> spec.contracts.containsKey(id);
                case "rules" -> spec.rules.containsKey(id);
                case "states" -> spec.states.containsKey(id);
                case "performance" -> spec.performance.containsKey(id);
                default -> false;
            };
        }
    }

    // --- checks ----------------------------------------------------------------------

    private static void checkRuleRow(Spec spec, String ruleId, int rowNumber, RuleBinding f) {
        Spec.Rule rule = spec.rules.get(ruleId);
        ObjectNode row = rule.decisionTable().get(rowNumber - 1);
        ObjectNode inputs = Json.MAPPER.createObjectNode();
        List<String> shown = new ArrayList<>();
        for (String name : rule.inputs()) {
            JsonNode value = row.get(name);
            if (value != null) {
                inputs.set(name, value);
                shown.add(name + "=" + value);
            }
        }
        String caseName = ruleId + " row " + rowNumber + " (" + String.join(", ", shown) + ")";
        JsonNode errorNode = row.get("error");
        String expectedError = errorNode != null && errorNode.isString() ? errorNode.asString() : null;
        Object result;
        try {
            result = f.apply(new Row(caseName, inputs));
        } catch (Throwable error) {
            Errors.rethrowAssertions(error);
            String code = Errors.codeOf(error);
            if (expectedError == null) {
                throw new SpecFailure(caseName + ": returned error " + code + ": " + error, error);
            }
            if (spec.errorMatches(expectedError, code)) {
                return;
            }
            throw new SpecFailure(caseName + ": expected " + expectedError + " ("
                    + spec.errors.get(expectedError).code() + "), got error code "
                    + (code == null ? "none (" + error + ")" : quote(code)), error);
        }
        JsonNode value = Json.toJson(result);
        if (expectedError != null) {
            throw new SpecFailure(caseName + ": expected " + expectedError + ", but it returned " + value);
        }
        if (!value.isObject()) {
            throw new SpecFailure(caseName + ": the binding must return a map or object of outputs, got " + value);
        }
        List<String> mismatches = new ArrayList<>();
        for (String name : rule.outputs()) {
            JsonNode want = row.get(name);
            if (want == null) {
                continue;
            }
            JsonNode got = value.get(name);
            if (got == null) {
                mismatches.add(name + ": expected " + want + ", got nothing");
            } else if (!Json.same(want, got)) {
                mismatches.add(name + ": expected " + want + ", got " + got);
            }
        }
        if (!mismatches.isEmpty()) {
            throw new SpecFailure(caseName + ":\n  " + String.join("\n  ", mismatches));
        }
    }

    private static <E> void checkState(StateMachine<E> machine, String name, Spec.StateMachineSpec spec,
            String source) {
        String state = machine.stateOf(machine.start(source));
        if (!source.equals(state)) {
            throw new SpecFailure("start(" + quote(source) + ") returned an entity in state " + quote(state));
        }
        List<String> allowed = spec.transitions().get(source);
        List<String> problems = new ArrayList<>();
        for (String target : spec.transitions().keySet()) {
            E entity = machine.start(source);
            boolean isAllowed = allowed.contains(target);
            Throwable refused = null;
            try {
                machine.apply(entity, target);
            } catch (Throwable error) {
                Errors.rethrowAssertions(error);
                refused = error;
            }
            String now = machine.stateOf(entity);
            if (refused != null && isAllowed) {
                problems.add(source + " -> " + target + " is allowed but failed: " + refused);
            } else if (refused != null) {
                if (!source.equals(now)) {
                    problems.add(source + " -> " + target + " was refused but the state became " + quote(now));
                }
            } else if (!isAllowed) {
                problems.add(source + " -> " + target + " is forbidden but was accepted");
            } else if (!target.equals(now)) {
                problems.add(source + " -> " + target + " succeeded but the state is " + quote(now));
            }
        }
        if (!problems.isEmpty()) {
            throw new SpecFailure("state machine `" + name + "` from `" + source + "`:\n  - "
                    + String.join("\n  - ", problems));
        }
    }

    private static void checkPerformance(String name, Spec.Budget budget, PerformanceBinding factory, int runs)
            throws Exception {
        Timed f = factory.setup();
        for (int i = 0; i < Math.min(runs, 3); i++) {
            f.run();
        }
        double[] samples = new double[runs];
        for (int i = 0; i < runs; i++) {
            long start = System.nanoTime();
            f.run();
            samples[i] = (System.nanoTime() - start) / 1_000_000.0;
        }
        Arrays.sort(samples);
        List<String> problems = new ArrayList<>();
        Object[][] limits = {{"p50", 50.0, budget.p50Ms()}, {"p95", 95.0, budget.p95Ms()}, {"p99", 99.0, budget.p99Ms()}};
        for (Object[] limit : limits) {
            Double max = (Double) limit[2];
            if (max == null) {
                continue;
            }
            int rank = (int) Math.ceil(((Double) limit[1] / 100.0) * samples.length);
            double got = samples[Math.max(rank - 1, 0)];
            if (got > max) {
                problems.add(String.format("%s %.2f ms exceeds the budget of %s ms", limit[0], got, number(max)));
            }
        }
        if (!problems.isEmpty()) {
            throw new SpecFailure("`" + name + "` over " + runs + " runs:\n  - " + String.join("\n  - ", problems));
        }
    }

    private static String number(double value) {
        return value == Math.rint(value) && !Double.isInfinite(value)
                ? Long.toString((long) value)
                : Double.toString(value);
    }

    private static void checkAuthorization(Spec spec, String contract, String role, AuthorizationBinding f,
            TestContext ctx) {
        boolean allowed = spec.security.authz().get(role).contains(contract);
        String denied = spec.security.deniedError();
        String denial = denied == null ? "an error" : denied + " (" + spec.errors.get(denied).code() + ")";
        try {
            f.call(role, ctx);
        } catch (Throwable error) {
            Errors.rethrowAssertions(error);
            String code = Errors.codeOf(error);
            boolean isDenial = denied == null || spec.errorMatches(denied, code);
            if (!isDenial) {
                throw new SpecFailure("calling `" + contract + "` as `" + role + "` returned error " + code + " ("
                        + error + "), which is not a denial (expected " + denial + " or success)", error);
            }
            if (allowed) {
                throw new SpecFailure("role `" + role + "` may call `" + contract + "`, but was denied", error);
            }
            ctx.talk.denied();
            if (Talk.notSeen() == null && !ctx.used(contract)) {
                throw new SpecFailure("nobody saw what the refused call of `" + contract + "` did: the binding must use"
                        + " the contract through its ctx", error);
            }
            return;
        }
        if (!allowed) {
            throw new SpecFailure("role `" + role + "` may not call `" + contract
                    + "`, but the call succeeded (expected " + denial + ")");
        }
    }
}
