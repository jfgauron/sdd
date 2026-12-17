package sdd;

import tools.jackson.databind.JsonNode;

/** What an interface answered. Check it with {@link #expect}. */
public final class Answer {
    private final Spec spec;
    private final String name;
    private final Talk talk;
    private final String outcome;
    private final String error;
    private final JsonNode observation;

    Answer(Spec spec, String name, Talk talk, JsonNode told) {
        this.spec = spec;
        this.name = name;
        this.talk = talk;
        outcome = told.path("outcome").asString();
        error = told.path("error").asString(null);
        observation = told.path("observation");
    }

    /** The name of the contract. */
    String name() {
        return name;
    }

    /** An exit code, an HTTP or gRPC status, {@code "data"}, {@code "accepted"}... */
    public String outcome() {
        return outcome;
    }

    /** The catalog ID of the error, or null. */
    public String error() {
        return error;
    }

    /** What came back: {@code stdout}, {@code body}, {@code response}, {@code content}... */
    public JsonNode observation() {
        return observation;
    }

    /** A text of the observation, such as {@code "stdout"} (empty if there is none). */
    public String text(String name) {
        return observation.path(name).asString("");
    }

    /** Require an outcome ({@code "409"}, {@code "NOT_FOUND"}) or an error of the catalog ({@code "ERR-002"}). */
    public Answer expect(String wanted) {
        talk.checked(this);
        if (!wanted.equals(spec.errors.containsKey(wanted) ? error : outcome)) {
            throw new SpecFailure("`" + name + "`: expected " + wanted + ", got outcome " + outcome
                    + (error == null ? "" : " (" + error + ")") + ": " + observation);
        }
        return this;
    }

    /** Throw the error that the interface answered with, if any. End an authorization binding with it. */
    public void orThrow() {
        if (error != null) {
            throw new SpecError(spec.errors.get(error).code());
        }
    }
}
