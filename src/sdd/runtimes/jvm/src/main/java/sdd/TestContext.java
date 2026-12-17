package sdd;

import java.util.function.Consumer;

/** What a test gets: guards of contracts, and the services of {@code tests/wiring.yaml}. */
public final class TestContext {
    private final Runner.Plan plan;
    private final String test;
    private final Integer feature;
    final Talk talk;

    TestContext(Runner.Plan plan, String test, Integer feature, Talk talk) {
        this.plan = plan;
        this.test = test;
        this.feature = feature;
        this.talk = talk;
    }

    /** A guard enforcing the function {@code name} ({@code "place_order"} or {@code "feature:place_order"}). */
    public ContractGuard contract(String name) {
        Runner.Ref ref = resolve(name);
        return new ContractGuard(spec(ref), ref.id(), recorder(ref), talk);
    }

    /** A guard that uses a command, a server, an event or a file as its user does. */
    public InterfaceGuard interfaceOf(String name) {
        Runner.Ref ref = resolve(name);
        if (spec(ref).contracts.get(ref.id()).mode().equals("call")) {
            throw new SpecFailure("contract `" + ref.id() + "` is a function: use contract(\"" + ref.id() + "\")");
        }
        return new InterfaceGuard(spec(ref), ref.id(), recorder(ref), talk);
    }

    /** A service of {@code tests/wiring.yaml}: its address, what it answers and what it got. */
    public Service service(String name) {
        return new Service(name, talk);
    }

    /** If the test used the contract {@code name} of its own feature. */
    boolean used(String name) {
        return plan.uses.stream().anyMatch(use -> use.test().equals(test)
                && use.feature().equals(plan.index.spec(feature).feature) && use.contract().equals(name));
    }

    private Runner.Ref resolve(String name) {
        try {
            return plan.index.resolveIn(name, "contracts", feature);
        } catch (IllegalArgumentException e) {
            throw new SpecFailure(e.getMessage());
        }
    }

    private Spec spec(Runner.Ref ref) {
        return plan.index.spec(ref.spec());
    }

    private Consumer<String> recorder(Runner.Ref ref) {
        return outcome -> plan.uses.add(new Runner.Use(test, spec(ref).feature, ref.id(), outcome));
    }
}
