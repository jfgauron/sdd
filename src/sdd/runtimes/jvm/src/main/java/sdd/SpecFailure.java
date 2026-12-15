package sdd;

/** A spec violation found by a guard, a generated test or the effects recorder. */
public class SpecFailure extends AssertionError {
    private static final long serialVersionUID = 1L;

    public SpecFailure(String message) {
        super(message);
    }

    public SpecFailure(String message, Throwable cause) {
        super(message, cause);
    }
}
