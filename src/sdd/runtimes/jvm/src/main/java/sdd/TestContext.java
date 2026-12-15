package sdd;

/** What a requirement test gets: the effects recorder and contract guards. */
public final class TestContext {
    private final Runner.Index index;
    private final Effects effects;
    private final Integer feature;

    TestContext(Runner.Index index, Effects effects, Integer feature) {
        this.index = index;
        this.effects = effects;
        this.feature = feature;
    }

    /** The test's side-effect recorder. */
    public Effects effects() {
        return effects;
    }

    /** A guard enforcing contract {@code name} ({@code "place_order"} or {@code "feature:place_order"}). */
    public ContractGuard contract(String name) {
        Runner.Ref ref;
        try {
            ref = index.resolveIn(name, "contracts", feature);
        } catch (IllegalArgumentException e) {
            throw new SpecFailure(e.getMessage());
        }
        return new ContractGuard(index.spec(ref.spec()), ref.id());
    }
}
