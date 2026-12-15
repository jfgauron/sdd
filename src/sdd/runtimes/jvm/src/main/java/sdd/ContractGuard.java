package sdd;

import java.util.ArrayList;
import java.util.List;

import com.networknt.schema.Schema;
import com.networknt.schema.SchemaRegistry;
import com.networknt.schema.SpecificationVersion;
import tools.jackson.databind.JsonNode;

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

    ContractGuard(Spec spec, String name) {
        this.contract = spec.contracts.get(name);
        if (contract == null) {
            throw new SpecFailure("unknown contract `" + name + "` in " + spec.feature);
        }
        this.spec = spec;
        this.name = name;
    }

    /**
     * Validate {@code input}, call {@code f(input)}, validate its output. An error fails the
     * test (use {@link #expectError} when an error is expected).
     */
    public <I, T> T call(I input, Call<? super I, ? extends T> f) {
        checkInput(input);
        T value;
        try {
            value = f.apply(input);
        } catch (Throwable error) {
            Errors.rethrowAssertions(error);
            String id = declared(error);
            throw new SpecFailure("`" + name + "` failed with " + id + " (" + Errors.codeOf(error) + "): " + error,
                    error);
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
        checkInput(input);
        try {
            f.apply(input);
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

    private void checkInput(Object input) {
        validate(contract.input(), toJson(input, "input"), name + " input");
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
    public static void validate(JsonNode schema, JsonNode instance, String what) {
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
