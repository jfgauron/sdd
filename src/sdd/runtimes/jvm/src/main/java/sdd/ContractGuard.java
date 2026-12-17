package sdd;

import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.function.Consumer;

import com.networknt.schema.Schema;
import com.networknt.schema.SchemaRegistry;
import com.networknt.schema.SpecificationVersion;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

/** Calls an implementation and enforces its contract. Get one with {@code ctx.contract("name")}. */
public final class ContractGuard {
    /** The code under test: takes the input, returns the output or throws. */
    @FunctionalInterface
    public interface Call<I, T> {
        T apply(I input) throws Exception;
    }

    private static final SchemaRegistry REGISTRY =
            SchemaRegistry.withDefaultDialect(SpecificationVersion.DRAFT_2020_12);

    private final String name;
    private final Spec.Contract contract;
    private final Spec spec;
    private final Consumer<String> used;
    private final Talk talk;
    private final ObjectNode options;

    ContractGuard(Spec spec, String name, Consumer<String> used, Talk talk) {
        this(spec, name, used, talk, Json.MAPPER.createObjectNode());
    }

    private ContractGuard(Spec spec, String name, Consumer<String> used, Talk talk, ObjectNode options) {
        this.contract = spec.contracts.get(name);
        if (contract == null) {
            throw new SpecFailure("unknown contract `" + name + "` in " + spec.feature);
        }
        if (!contract.mode().equals("call")) {
            throw new SpecFailure("contract `" + name + "` is a " + contract.kind()
                    + " interface, not a function: use interfaceOf(\"" + name + "\")");
        }
        this.spec = spec;
        this.name = name;
        this.used = used;
        this.talk = talk;
        this.options = options;
    }

    /**
     * The directory that the code works in: its files are compared with the spec by their names
     * there (default: a new directory of sdd). Returns a new guard.
     */
    public ContractGuard directory(Path directory) {
        return new ContractGuard(spec, name, used, talk, Json.MAPPER.createObjectNode()
                .put("directory", directory.toAbsolutePath().toString()));
    }

    /**
     * Validate {@code input}, call {@code f(input)}, validate its output. An error fails the
     * test (use {@link #expectError} when an error is expected).
     */
    public <I, T> T call(I input, Call<? super I, ? extends T> f) {
        T value;
        try {
            value = run(input, f);
        } catch (Throwable error) {
            Errors.rethrowAssertions(error);
            String id = declared(error);
            throw new DeclaredError(
                    "`" + name + "` failed with " + id + " (" + Errors.codeOf(error) + "): " + error, error);
        }
        if (contract.output() != null) {
            validate(contract.output(), toJson(value, "output"), name + " output");
        }
        return value;
    }

    /** Validate {@code input}, call {@code f(input)}, and require it to fail with {@code errorId}. */
    public <I> void expectError(String errorId, I input, Call<? super I, ?> f) {
        Spec.ErrorDef expected = spec.errors.get(errorId);
        if (expected == null) {
            throw new SpecFailure("unknown error " + errorId);
        }
        try {
            run(input, f);
        } catch (Throwable error) {
            Errors.rethrowAssertions(error);
            String id = declared(error);
            if (!id.equals(errorId)) {
                throw new SpecFailure("expected " + errorId + " (" + expected.code() + "), got " + id + " ("
                        + Errors.codeOf(error) + "): " + error, error);
            }
            return;
        }
        throw new SpecFailure("expected " + errorId + " (" + expected.code() + "), but `" + name + "` succeeded");
    }

    /** Call {@code f} while sdd looks at what leaves the process. */
    private <I, T> T run(I input, Call<? super I, ? extends T> f) throws Throwable {
        validate(contract.input(), toJson(input, "input"), name + " input");
        used.accept(null);
        ObjectNode end = Talk.request(spec, name, options);
        talk.ask("begin", Talk.request(spec, name, options));
        T value;
        try {
            value = f.apply(input);
        } catch (Throwable error) {
            talk.ask("end", end.put("failed", true));
            throw error;
        }
        talk.ask("end", end.put("failed", false));
        return value;
    }

    private String declared(Throwable error) {
        String code = Errors.codeOf(error);
        if (code == null) {
            throw new SpecFailure("`" + name + "` threw " + error + ", which has no error code (give the exception "
                    + "a code() method returning the spec error's code, or implement sdd.ErrorCode)", error);
        }
        String id = spec.errorIdFor(code);
        if (id == null) {
            throw new SpecFailure("`" + name + "` returned error code \"" + code + "\" (" + error
                    + "), which is not in the spec's error catalog", error);
        }
        if (!contract.raises().contains(id)) {
            throw new SpecFailure("`" + name + "` returned " + id + " (" + code
                    + "), which the contract does not declare in raises", error);
        }
        return id;
    }

    private static JsonNode toJson(Object value, String what) {
        try {
            return Json.toJson(value);
        } catch (RuntimeException e) {
            throw new SpecFailure("cannot serialize " + what + ": " + e.getMessage(), e);
        }
    }

    /** Validate {@code instance} against a JSON Schema (draft 2020-12, formats included). */
    private static void validate(JsonNode schema, JsonNode instance, String what) {
        Schema compiled;
        try {
            compiled = REGISTRY.getSchema(schema);
        } catch (RuntimeException e) {
            throw new SpecFailure(what + ": invalid schema: " + e.getMessage(), e);
        }
        List<com.networknt.schema.Error> errors = compiled.validate(
                instance, context -> context.executionConfig(config -> config.formatAssertionsEnabled(true)));
        if (errors.isEmpty()) {
            return;
        }
        List<String> problems = new ArrayList<>();
        for (var error : errors) {
            String path = error.getInstanceLocation().toString().replaceFirst("^(\\$\\.?|/)", "");
            String message = error.getMessage();
            String prefix = error.getInstanceLocation() + ": ";
            if (message.startsWith(prefix)) {
                message = message.substring(prefix.length());
            }
            problems.add((path.isEmpty() ? "<root>" : path) + ": " + message);
        }
        problems.sort(null);
        throw new SpecFailure(what + " violates its schema:\n  - " + String.join("\n  - ", problems));
    }
}
