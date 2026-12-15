package sdd;

/** The runner is misconfigured (unknown spec IDs, specs that cannot be loaded...): the run fails. */
public class ConfigurationError extends RuntimeException {
    private static final long serialVersionUID = 1L;

    public ConfigurationError(String message) {
        super(message);
    }
}
