package sdd;

import java.util.List;
import java.util.Map;

/** The result of a run (see {@link Runner#execute()}). */
public record Report(
        Map<String, Outcome> outcomes, List<CoverageLine> coverage, boolean testsFailed, boolean strictFailed) {

    public enum Status { PASSED, FAILED, SKIPPED }

    /** Outcome of one test: the failure message or skip reason in {@code message}. */
    public record Outcome(Status status, String message) {}

    /** Coverage of one spec item; status is passed, failed, skipped, missing or unproven. */
    public record CoverageLine(String feature, String item, String status, String detail) {}

    public Outcome outcome(String test) {
        return outcomes.get(test);
    }

    public boolean failed() {
        return testsFailed || strictFailed;
    }
}
