package sdd;

import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Path;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.stream.Stream;

import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.DynamicNode;
import org.junit.jupiter.api.TestFactory;
import org.junit.jupiter.api.io.TempDir;

/**
 * Tests of {@code parallel(true)}: sdd sees the tests apart, and the coverage test, which is strict,
 * comes after them.
 */
class ParallelTest {
    private static final int TESTS = 8;

    @BeforeAll
    static void directory(@TempDir Path temporary) {
        RuntimeTest.temporary = temporary;
    }

    /** Each test keeps a log of its own, and the first ones wait for each other. */
    @TestFactory
    Stream<DynamicNode> interfacesRunTogether() {
        var together = new CountDownLatch(2);
        Runner runner = InterfaceTest.complete(RuntimeTest.temporary).parallel(true);
        for (int n = 0; n < TESTS; n++) {
            runner.test("FR-003", "together_" + n, ctx -> {
                together.countDown();
                assertTrue(together.await(60, TimeUnit.SECONDS), "the tests do not run at the same time");
                ctx.interfaceOf("greet").use(Map.of("name", "Ada", "environment", Map.of("LOG", "1"))).expect("0");
            });
        }
        return runner.tests();
    }

    /** These work in this process: one after another, though the runner is parallel. */
    @TestFactory
    Stream<DynamicNode> functionsRunAlone() {
        Runner runner = RuntimeTest.complete().parallel(true);
        for (int n = 0; n < TESTS; n++) {
            runner.test("FR-001", "alone_" + n, RuntimeTest::adds);
        }
        return runner.tests();
    }
}
