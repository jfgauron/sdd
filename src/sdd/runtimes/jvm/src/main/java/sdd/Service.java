package sdd;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

/**
 * A service of {@code tests/wiring.yaml}. Get one with {@code ctx.service("name")}. What a test
 * does there is its setup, not a side effect.
 */
public final class Service {
    /**
     * What arrived: a call has an {@code operation}, a {@code request} and a {@code body}; an event
     * has an {@code event} and a {@code body}. The others are null.
     */
    public record Received(String operation, String request, String event, JsonNode body) {}

    private final String name;
    private final Talk talk;

    Service(String name, Talk talk) {
        this.name = name;
        this.talk = talk;
    }

    /** Where the test can prepare or read it. */
    public String address() {
        return talk.ask("service", request()).path("address").asString();
    }

    /**
     * What a fake answers in this test, for example {@code answer("charge", Map.of("status", 402))}.
     * With several, each request gets the next one; the last one is for all that follow.
     */
    @SafeVarargs
    public final void answer(String operation, Map<String, ?>... answers) {
        ObjectNode request = request().put("operation", operation);
        var several = request.putArray("answers");
        for (Map<String, ?> answer : answers) {
            several.add(Json.toJson(answer));
        }
        talk.ask("service", request);
    }

    /** What arrived in this test. */
    public List<Received> received() {
        List<Received> found = new ArrayList<>();
        talk.ask("service", request().put("received", true)).path("received").forEach(one -> found.add(
                new Received(
                        one.path("operation").asString(null),
                        one.path("request").asString(null),
                        one.path("event").asString(null),
                        one.get("body"))));
        return found;
    }

    private ObjectNode request() {
        return Json.MAPPER.createObjectNode().put("service", name);
    }
}
