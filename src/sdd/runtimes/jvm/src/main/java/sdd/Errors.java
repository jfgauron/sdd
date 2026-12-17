package sdd;

import java.lang.reflect.Method;
import java.lang.reflect.Modifier;

import org.opentest4j.TestAbortedException;

/** Finds the spec error code of an exception. */
final class Errors {
    private static final String[] METHODS = {"errorCode", "code", "getCode", "getErrorCode"};

    private Errors() {}

    /** The exception's error code, or null if it has none. */
    static String codeOf(Throwable error) {
        if (error instanceof ErrorCode coded) {
            return coded.errorCode();
        }
        for (String name : METHODS) {
            try {
                Method method = error.getClass().getMethod(name);
                if (Modifier.isStatic(method.getModifiers())) {
                    continue;
                }
                method.setAccessible(true);
                Object value = method.invoke(error);
                if (value instanceof Enum<?> e) {
                    return e.name();
                }
                if (value != null) {
                    return value.toString();
                }
            } catch (ReflectiveOperationException | RuntimeException ignored) {
                // not this one
            }
        }
        return null;
    }

    /**
     * Assertion failures are test failures, never an error result of the code under test. A
     * {@link DeclaredError} is such a result. An assumption that does not hold ends the test too.
     */
    static void rethrowAssertions(Throwable error) {
        if (error instanceof AssertionError assertion && !(error instanceof DeclaredError)) {
            throw assertion;
        }
        if (error instanceof TestAbortedException aborted) {
            throw aborted;
        }
    }

    @SuppressWarnings("unchecked")
    static <T extends Throwable> RuntimeException sneaky(Throwable error) throws T {
        throw (T) error;
    }
}
