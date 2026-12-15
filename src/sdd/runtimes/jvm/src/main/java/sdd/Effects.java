package sdd;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.function.Function;
import java.util.regex.Pattern;

import tools.jackson.databind.JsonNode;

/**
 * Records a test's side effects, checked against a requirement's {@code side_effects}.
 * Hand it to your test doubles: {@code effects.db("orders", 1)},
 * {@code effects.event("OrderPlaced")}, ... It is thread-safe.
 */
public final class Effects {
    /** A change to a table/collection: a row delta ({@code +1}) or a word ({@code "updated"}). */
    public record DbChange(String table, Long rows, String word) {
        @Override
        public String toString() {
            return rows != null ? rows.toString() : word;
        }
    }

    public record Call(String service, String operation) {}

    /** Everything recorded so far. */
    public record Recorded(
            List<DbChange> db,
            List<String> events,
            List<Call> calls,
            List<String> cacheWrites,
            List<String> cacheInvalidations) {}

    private final List<DbChange> db = new ArrayList<>();
    private final List<String> events = new ArrayList<>();
    private final List<Call> calls = new ArrayList<>();
    private final List<String> cacheWrites = new ArrayList<>();
    private final List<String> cacheInvalidations = new ArrayList<>();
    private final Function<String, Resolved> resolver;
    private final String defaultRequirement;
    private volatile boolean verified;

    /** A requirement's ID and declared side effects (null when it declares none). */
    record Resolved(String id, Spec.SideEffects sideEffects) {}

    /** A free-standing recorder (not attached to a spec: {@link #verify()} is unavailable). */
    public Effects() {
        this(null, null);
    }

    Effects(Function<String, Resolved> resolver, String defaultRequirement) {
        this.resolver = resolver;
        this.defaultRequirement = defaultRequirement;
    }

    public synchronized void db(String table, long rowDelta) {
        db.add(new DbChange(table, rowDelta, null));
    }

    public synchronized void db(String table, String word) {
        db.add(new DbChange(table, null, word));
    }

    public synchronized void event(String name) {
        events.add(name);
    }

    public synchronized void call(String service, String operation) {
        calls.add(new Call(service, operation));
    }

    public synchronized void cacheSet(String key) {
        cacheWrites.add(key);
    }

    public synchronized void cacheInvalidated(String key) {
        cacheInvalidations.add(key);
    }

    /** Forget everything recorded so far (call it after a test's setup). */
    public synchronized void clear() {
        db.clear();
        events.clear();
        calls.clear();
        cacheWrites.clear();
        cacheInvalidations.clear();
    }

    public synchronized Recorded recorded() {
        return new Recorded(
                List.copyOf(db), List.copyOf(events), List.copyOf(calls),
                List.copyOf(cacheWrites), List.copyOf(cacheInvalidations));
    }

    public boolean isEmpty() {
        return compare(Spec.SideEffects.NONE, recorded()).isEmpty();
    }

    /**
     * Whether the test checked this recording itself, with {@link #verify()},
     * {@link #verifyFor(String)} or {@link #assertNone()} (passing or not).
     * {@link #clear()} does not reset it.
     */
    public boolean verified() {
        return verified;
    }

    /** Fail if anything at all was recorded (e.g. at the end of a failure path). */
    public void assertNone() {
        verified = true;
        List<String> problems = compare(Spec.SideEffects.NONE, recorded());
        if (!problems.isEmpty()) {
            throw new SpecFailure("expected no side effects:\n  - " + String.join("\n  - ", problems));
        }
    }

    /**
     * Check the recording against the side effects of the requirement the test is
     * registered for: everything declared happened, as many times as declared, and
     * nothing undeclared happened. A requirement test that calls neither this nor
     * {@link #assertNone()} is verified automatically when it ends.
     */
    public void verify() {
        verified = true;
        if (defaultRequirement == null) {
            throw new SpecFailure("verify() needs a requirement: register the test for exactly one "
                    + "requirement, or call verifyFor(\"FR-001\")");
        }
        verifyFor(defaultRequirement);
    }

    public void verifyFor(String requirement) {
        verified = true;
        if (resolver == null) {
            throw new SpecFailure("this Effects is not attached to a spec; use ctx.effects() in spec tests");
        }
        Resolved resolved = resolver.apply(requirement);
        if (resolved.sideEffects() == null) {
            throw new SpecFailure(resolved.id() + " does not specify side effects. Add side_effects to the "
                    + "spec (use {} if there must be none).");
        }
        check(resolved.id(), resolved.sideEffects(), "");
    }

    static final String AUTO_VERIFIED = "checked after the test, which did not call verify() or assertNone()";

    /**
     * After a passing requirement test that did not check the recording itself: compare it
     * with each requirement that declares side effects, in order; fail on the first mismatch.
     */
    void autoVerify(List<Resolved> requirements) {
        if (verified) {
            return;
        }
        for (Resolved requirement : requirements) {
            if (requirement.sideEffects() != null) {
                check(requirement.id(), requirement.sideEffects(), " (" + AUTO_VERIFIED + ")");
            }
        }
    }

    private void check(String requirementId, Spec.SideEffects expected, String note) {
        List<String> problems = compare(expected, recorded());
        if (!problems.isEmpty()) {
            throw new SpecFailure("side effects do not match " + requirementId + note + ":\n  - "
                    + String.join("\n  - ", problems));
        }
    }

    @Override
    public String toString() {
        return "Effects" + recorded();
    }

    /** {@code "cart:{customer_id}"} matches {@code "cart:42"}. */
    static Pattern keyPattern(String key) {
        String[] parts = key.split("\\{[^{}]+\\}", -1);
        List<String> quoted = new ArrayList<>();
        for (String part : parts) {
            quoted.add(part.isEmpty() ? "" : Pattern.quote(part));
        }
        return Pattern.compile("^" + String.join(".+?", quoted) + "$");
    }

    /** Problems found comparing a recording with declared side effects (empty if they match). */
    public static List<String> compare(Spec.SideEffects expected, Recorded recorded) {
        List<String> problems = new ArrayList<>();

        Map<String, List<DbChange>> byTable = new LinkedHashMap<>();
        for (DbChange change : recorded.db()) {
            byTable.computeIfAbsent(change.table(), t -> new ArrayList<>()).add(change);
        }
        for (var entry : expected.db().entrySet()) {
            String table = entry.getKey();
            JsonNode want = entry.getValue();
            List<DbChange> got = byTable.remove(table);
            if (got == null) {
                String shown = want.isString() ? want.asString() : want.toString();
                problems.add("expected a change to `" + table + "` (" + shown + "), none recorded");
                continue;
            }
            if (want.isIntegralNumber()) {
                long delta = got.stream().mapToLong(c -> c.rows() == null ? 0 : c.rows()).sum();
                if (delta != want.asLong()) {
                    problems.add(String.format("`%s`: expected %+d rows, recorded %+d", table, want.asLong(), delta));
                }
            }
        }
        for (var entry : byTable.entrySet()) {
            List<String> shown = entry.getValue().stream().map(DbChange::toString).toList();
            problems.add("undeclared change to `" + entry.getKey() + "`: " + String.join(", ", shown));
        }

        Set<String> declaredEvents = new HashSet<>();
        for (Spec.EventEffect event : expected.events()) {
            declaredEvents.add(event.name());
            long got = recorded.events().stream().filter(event.name()::equals).count();
            if (got == 0) {
                problems.add("expected event `" + event.name() + "`, not emitted");
            } else if (event.count() != null && got != event.count()) {
                problems.add("event `" + event.name() + "`: expected " + event.count() + ", emitted " + got);
            }
        }
        for (String name : new TreeSet<>(recorded.events())) {
            if (!declaredEvents.contains(name)) {
                problems.add("undeclared event `" + name + "`");
            }
        }

        Comparator<Call> order = Comparator.comparing(Call::service).thenComparing(Call::operation);
        Map<Call, Integer> declaredCalls = new TreeMap<>(order);
        for (Spec.ExternalCall c : expected.externalCalls()) {
            declaredCalls.put(new Call(c.service(), c.operation()), c.count());
        }
        for (var entry : declaredCalls.entrySet()) {
            Call call = entry.getKey();
            Integer count = entry.getValue();
            String name = call.service() + "." + call.operation();
            long got = recorded.calls().stream().filter(call::equals).count();
            if (got == 0) {
                problems.add("expected external call `" + name + "`, not made");
            } else if (count != null && got != count) {
                problems.add("external call `" + name + "`: expected " + count + ", made " + got);
            }
        }
        recorded.calls().stream()
                .filter(c -> !declaredCalls.containsKey(c))
                .distinct()
                .sorted(order)
                .forEach(c -> problems.add("undeclared external call `" + c.service() + "." + c.operation() + "`"));

        checkCache(problems, "cache write", expected.cacheSet(), recorded.cacheWrites());
        checkCache(problems, "cache invalidation", expected.cacheInvalidated(), recorded.cacheInvalidations());
        return problems;
    }

    private static void checkCache(List<String> problems, String label, List<String> declared, List<String> got) {
        List<Pattern> patterns = declared.stream().map(Effects::keyPattern).toList();
        for (int i = 0; i < declared.size(); i++) {
            Pattern pattern = patterns.get(i);
            if (got.stream().noneMatch(g -> pattern.matcher(g).matches())) {
                problems.add("expected " + label + " `" + declared.get(i) + "`, none recorded");
            }
        }
        for (String key : got) {
            if (patterns.stream().noneMatch(p -> p.matcher(key).matches())) {
                problems.add("undeclared " + label + " `" + key + "`");
            }
        }
    }
}
