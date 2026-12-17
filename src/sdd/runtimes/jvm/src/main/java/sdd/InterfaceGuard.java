package sdd;

import java.nio.file.Path;
import java.time.Duration;
import java.util.Map;
import java.util.function.Consumer;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

/**
 * Uses a command, a server, an event or a file the way its user does, and enforces its
 * contract. Get one with {@code ctx.interfaceOf("name")}. sdd does the work,
 * so that every language uses interfaces in the same way.
 *
 * <p>A guard does not change: each option returns a new guard.
 */
public final class InterfaceGuard {
    /** The code that takes in what the feature reads. An exception is the outcome {@code "rejected"}. */
    @FunctionalInterface
    public interface Receiver {
        void receive(Delivery delivery) throws Exception;
    }

    private final Spec spec;
    private final String name;
    private final Consumer<String> used;
    private final Talk talk;
    private final ObjectNode options;
    private final Receiver receiver;

    InterfaceGuard(Spec spec, String name, Consumer<String> used, Talk talk) {
        this(spec, name, used, talk, Json.MAPPER.createObjectNode(), null);
    }

    private InterfaceGuard(Spec spec, String name, Consumer<String> used, Talk talk, ObjectNode options,
            Receiver receiver) {
        this.spec = spec;
        this.name = name;
        this.used = used;
        this.talk = talk;
        this.options = options;
        this.receiver = receiver;
    }

    /**
     * A server that the test started: {@code "http://host:port"}, or {@code "host:port"} for
     * gRPC. Without it, sdd starts the server as {@code tests/wiring.yaml} says.
     */
    public InterfaceGuard baseUrl(String url) {
        return with(o -> o.put("base_url", url));
    }

    /**
     * Where the program works (default: a new directory for each test). For a file, it stands for the project directory,
     * {@code ~} and {@code /}.
     */
    public InterfaceGuard directory(Path directory) {
        return with(o -> o.put("directory", directory.toAbsolutePath().toString()));
    }

    /** Add a variable to the environment of a command; a null {@code value} removes it. */
    public InterfaceGuard environment(String variable, String value) {
        return with(o -> o.withObjectProperty("environment").put(variable, value));
    }

    /** The time limit of one use (default: 60 seconds). */
    public InterfaceGuard timeout(Duration limit) {
        return with(o -> o.put("timeout", limit.toMillis() / 1000.0));
    }

    private InterfaceGuard with(Consumer<ObjectNode> change) {
        ObjectNode changed = options.deepCopy();
        change.accept(changed);
        return new InterfaceGuard(spec, name, used, talk, changed, receiver);
    }

    /** The code that takes in a consumed event (its payload and headers) or a file (its path). */
    public InterfaceGuard receive(Receiver f) {
        return new InterfaceGuard(spec, name, used, talk, options, f);
    }

    /**
     * Use the interface once. An outcome that the contract does not declare, or one that is
     * not as declared, fails the test. Check the answer: {@code use(input).expect("201")}.
     */
    public Answer use(Map<String, ?> input) {
        Answer answer;
        try {
            answer = new Answer(spec, name, talk, send(Json.toJson(input)));
        } catch (SpecFailure problem) {
            throw talk.problem(problem);
        }
        used.accept(answer.outcome());
        talk.given(answer);
        return answer;
    }

    /** {@link #use(Map)} without any input. */
    public Answer use() {
        return use(Map.of());
    }

    private JsonNode send(JsonNode input) {
        if (contract().mode().equals("deliver")) {
            return deliver(input);
        }
        if (receiver != null) {
            throw new SpecFailure("`" + name + "` is a " + contract().kind()
                    + " interface: sdd uses the real one, not a function");
        }
        ObjectNode request = request();
        request.set("input", input);
        return talk.ask("exchange", request);
    }

    private Spec.Contract contract() {
        return spec.contracts.get(name);
    }

    private ObjectNode request() {
        return Talk.request(spec, name, options);
    }

    private JsonNode deliver(JsonNode input) {
        if (receiver == null) {
            throw new SpecFailure("`" + name + "`: give the code that reads the " + contract().kind()
                    + " with receive");
        }
        ObjectNode request = request();
        request.set("input", input);
        JsonNode prepared = talk.ask("prepare", request);
        JsonNode given = prepared.path("given");
        ObjectNode judged = request();
        judged.set("refused", prepared.path("refused"));
        Throwable failure = null;
        try {
            receiver.receive(new Delivery(
                    given.has("path") ? Path.of(given.get("path").asString()) : null,
                    given.path("payload"),
                    given.path("headers")));
        } catch (Throwable error) {
            failure = error;
            String code = Errors.codeOf(error);
            // Not null, which means that the input was accepted.
            judged.put("error", code == null ? "" : code).put("message", error.toString());
        }
        JsonNode answer;
        try {
            answer = talk.ask("judge", judged);
        } catch (SpecFailure problem) {
            Errors.rethrowAssertions(failure);
            throw new SpecFailure(problem.getMessage(), failure);
        }
        Errors.rethrowAssertions(failure);
        return answer;
    }
}
