package sdd;

/** A ready-made exception carrying a spec error code: {@code throw new SpecError("TOO_BIG")}. */
public class SpecError extends RuntimeException implements ErrorCode {
    private static final long serialVersionUID = 1L;
    private final String code;

    public SpecError(String code) {
        this(code, code);
    }

    public SpecError(String code, String message) {
        super(message);
        this.code = code;
    }

    @Override
    public String errorCode() {
        return code;
    }
}
