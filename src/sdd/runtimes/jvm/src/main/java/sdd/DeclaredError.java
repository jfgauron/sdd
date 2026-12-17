package sdd;

/**
 * A function failed with an error of the catalog that the test did not expect. It keeps its
 * code, so that an authorization binding can refuse a role with it.
 */
final class DeclaredError extends SpecFailure implements ErrorCode {
    private static final long serialVersionUID = 1L;

    DeclaredError(String message, Throwable cause) {
        super(message, cause);
    }

    @Override
    public String errorCode() {
        return Errors.codeOf(getCause());
    }
}
