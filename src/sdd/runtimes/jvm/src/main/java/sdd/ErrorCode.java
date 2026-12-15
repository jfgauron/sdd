package sdd;

/**
 * How an exception maps to the spec's error catalog: its {@code code} (e.g.
 * {@code "CART_EMPTY"}) or ID ({@code "ERR-001"}).
 *
 * <p>Implementing it is optional: an exception with a public {@code code()},
 * {@code getCode()}, {@code errorCode()} or {@code getErrorCode()} method (returning a
 * String or an enum) is matched too, so production code needs no dependency on sdd.
 */
public interface ErrorCode {
    String errorCode();
}
