package sdd;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

/**
 * One spec from the document produced by {@code sdd export} (the "IR"). The Python core
 * validates specs; this side only reads what it needs.
 */
public final class Spec {
    /** The `sdd_ir` version this runtime reads. */
    public static final int IR_VERSION = 2;

    public final String feature;
    public final String title;
    public final Map<String, Requirement> requirements;
    public final Map<String, Contract> contracts;
    public final Map<String, Rule> rules;
    public final Map<String, StateMachineSpec> states;
    public final Map<String, ErrorDef> errors;
    public final Security security;
    public final Map<String, Budget> performance;

    public record Requirement(String title, SideEffects sideEffects) {}

    /** Declared side effects; {@code db} values are a row delta (number) or a word. */
    public record SideEffects(
            Map<String, JsonNode> db,
            List<EventEffect> events,
            List<ExternalCall> externalCalls,
            List<String> cacheSet,
            List<String> cacheInvalidated) {
        public static final SideEffects NONE =
                new SideEffects(Map.of(), List.of(), List.of(), List.of(), List.of());
    }

    /** An event that must be emitted {@code count} times ({@code null}: at least once). */
    public record EventEffect(String name, Integer count) {}

    /** A call that must be made {@code count} times ({@code null}: at least once). */
    public record ExternalCall(String service, String operation, Integer count) {}

    public record Contract(JsonNode input, JsonNode output, List<String> raises) {}

    public record Rule(
            String title, List<String> inputs, List<String> outputs, List<ObjectNode> decisionTable) {}

    public record StateMachineSpec(Map<String, List<String>> transitions) {}

    public record ErrorDef(String title, String code) {}

    public record Security(Map<String, List<String>> authz, String deniedError) {}

    public record Budget(Double p50Ms, Double p95Ms, Double p99Ms, Double throughputRps) {}

    Spec(JsonNode node) {
        feature = node.path("feature").asString();
        title = node.path("title").asString("");
        requirements = map(node.path("requirements"), r -> new Requirement(
                r.path("title").asString(""),
                r.has("side_effects") && !r.get("side_effects").isNull()
                        ? sideEffects(r.get("side_effects"))
                        : null));
        contracts = map(node.path("contracts"), c -> new Contract(
                c.path("input"),
                c.has("output") && !c.get("output").isNull() ? c.get("output") : null,
                strings(c.path("raises"))));
        rules = map(node.path("rules"), r -> {
            List<ObjectNode> rows = new ArrayList<>();
            r.path("decision_table").forEach(row -> rows.add((ObjectNode) row));
            return new Rule(
                    r.path("title").asString(""),
                    strings(r.path("inputs")),
                    strings(r.path("outputs")),
                    Collections.unmodifiableList(rows));
        });
        states = map(node.path("states"), s -> new StateMachineSpec(map(s.path("transitions"), Spec::strings)));
        errors = map(node.path("errors"), e -> new ErrorDef(e.path("title").asString(""), e.path("code").asString()));
        JsonNode sec = node.path("security");
        JsonNode denied = sec.path("denied_error");
        security = new Security(
                map(sec.path("authz"), Spec::strings),
                denied.isString() ? denied.asString() : null);
        performance = map(node.path("performance"), b -> new Budget(
                number(b, "p50_ms"), number(b, "p95_ms"), number(b, "p99_ms"), number(b, "throughput_rps")));
    }

    /** The catalog ID for an error code ({@code "CART_EMPTY"}) or an ID ({@code "ERR-001"}). */
    public String errorIdFor(String code) {
        for (var entry : errors.entrySet()) {
            if (entry.getValue().code().equals(code) || entry.getKey().equals(code)) {
                return entry.getKey();
            }
        }
        return null;
    }

    public boolean errorMatches(String errorId, String code) {
        ErrorDef error = errors.get(errorId);
        return error != null && code != null && (error.code().equals(code) || errorId.equals(code));
    }

    private static SideEffects sideEffects(JsonNode node) {
        Map<String, JsonNode> db = map(node.path("db"), v -> v);
        List<EventEffect> events = new ArrayList<>();
        node.path("events").forEach(e -> events.add(new EventEffect(e.path("name").asString(), count(e))));
        List<ExternalCall> calls = new ArrayList<>();
        node.path("external_calls").forEach(c -> calls.add(
                new ExternalCall(c.path("service").asString(), c.path("operation").asString(), count(c))));
        return new SideEffects(
                db,
                Collections.unmodifiableList(events),
                Collections.unmodifiableList(calls),
                strings(node.path("cache_set")),
                strings(node.path("cache_invalidated")));
    }

    private static <T> Map<String, T> map(JsonNode node, Function<JsonNode, T> f) {
        Map<String, T> out = new LinkedHashMap<>();
        if (node.isObject()) {
            for (var entry : node.properties()) {
                out.put(entry.getKey(), f.apply(entry.getValue()));
            }
        }
        return Collections.unmodifiableMap(out);
    }

    private static List<String> strings(JsonNode node) {
        List<String> out = new ArrayList<>();
        if (node.isString()) {
            out.add(node.asString());
        } else {
            node.forEach(v -> out.add(v.asString()));
        }
        return Collections.unmodifiableList(out);
    }

    /** A side effect's {@code count}: a positive integer, or null for "at least once". */
    private static Integer count(JsonNode node) {
        JsonNode value = node.path("count");
        return value.isIntegralNumber() ? value.asInt() : null;
    }

    private static Double number(JsonNode node, String name) {
        JsonNode value = node.path(name);
        return value.isNumber() ? value.asDouble() : null;
    }
}
