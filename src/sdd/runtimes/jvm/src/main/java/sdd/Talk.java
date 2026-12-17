package sdd;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

/**
 * What one test says to {@code sdd test}, which sees everything that leaves the program. See
 * "The session protocol" in docs/development.md of sdd.
 */
final class Talk {
    private static final AtomicLong COUNT = new AtomicLong();

    private final String test;
    private final Path root;
    private final List<String> specs;
    private final List<String> requirements;
    private final List<String> problems = new ArrayList<>();
    private final List<Answer> unchecked = new ArrayList<>();
    private boolean used;
    private boolean denied;
    private boolean ended;

    /** {@code requirements}: those that the test shows, as {@code feature:FR-001}. */
    Talk(String test, Path root, List<String> specs, List<String> requirements) {
        // Two runners can have tests with the same name.
        this.test = test + " #" + COUNT.incrementAndGet();
        this.root = root;
        this.specs = specs;
        this.requirements = requirements;
    }

    /** Why side effects cannot be proven in this run, or null. */
    static String notSeen() {
        if (session() != null) {
            return null;
        }
        String why = System.getenv("SDD_UNSEEN");
        return why != null && !why.isEmpty()
                ? why
                : "run the tests with `sdd test`: nobody saw what this test did";
    }

    private static String session() {
        String directory = System.getenv("SDD_SESSION");
        return directory == null || directory.isEmpty() ? null : directory;
    }

    /** Send one request. Without a session, interfaces work, and nobody sees side effects. */
    JsonNode ask(String step, ObjectNode request) {
        try {
            synchronized (this) {
                if (ended) {
                    throw new SpecFailure("a contract or a service was used after the end of its test");
                }
            }
            String why = notSeen();
            if (why == null) {
                return askSession(step, request);
            }
            return switch (step) {
                case "begin", "end" -> request;
                case "service" -> throw new SpecFailure(
                        "a test uses the service `" + request.path("service").asString() + "`: " + why);
                default -> SddCli.ask(root, specs, request.put("step", step));
            };
        } catch (SpecFailure problem) {
            throw problem(problem);
        }
    }

    /** Remember a problem: it fails the test, also when the test catches it. */
    SpecFailure problem(SpecFailure problem) {
        synchronized (this) {
            if (!problems.contains(problem.getMessage())) {
                problems.add(problem.getMessage());
            }
        }
        return problem;
    }

    synchronized void given(Answer answer) {
        unchecked.add(answer);
    }

    synchronized void checked(Answer answer) {
        unchecked.remove(answer);
    }

    /** The role of the test was refused: nothing can have happened. */
    synchronized void denied() {
        denied = true;
    }

    /** The test ended: what sdd found, and what the test proved. */
    JsonNode finish() {
        ObjectNode request = Json.MAPPER.createObjectNode();
        synchronized (this) {
            ended = true;
            if (!used) {
                return request;
            }
            request.put("denied", denied);
        }
        return askSession("finish", request);
    }

    /** The problems that the test did not tell, and the answers that it never checked. */
    synchronized List<String> untold() {
        Set<String> found = new LinkedHashSet<>(problems);
        if (!requirements.isEmpty()) {
            unchecked.forEach(answer -> found.add(
                    "`" + answer.name() + "` was used, but its outcome was never checked: add .expect(...)"));
        }
        return List.copyOf(found);
    }

    private JsonNode askSession(String step, ObjectNode request) {
        synchronized (this) {
            used = true;
        }
        request.put("do", step).put("test", test);
        request.set("specs", Json.toJson(
                specs.stream().map(path -> root.resolve(path).toAbsolutePath().toString()).toList()));
        request.set("requirements", Json.toJson(requirements));
        if (step.equals("exchange") || step.equals("prepare")) {
            request.set("environ", Json.toJson(System.getenv()));
        }
        try {
            return SddCli.read(send(session(), request.toString()));
        } catch (IOException e) {
            throw new SpecFailure("cannot talk to `sdd test`: " + e.getMessage(), e);
        }
    }

    /** Take a free place of the session, write one line there and read one line. */
    private static String send(String session, String line) throws IOException {
        // Plain files: an interrupted thread can use them too, and it must end its test.
        File place = claim(new File(session));
        try {
            try (var ask = new FileOutputStream(new File(place, "ask"))) {
                ask.write((line + "\n").getBytes(StandardCharsets.UTF_8));
            }
            try (var answer = new BufferedReader(new InputStreamReader(
                    new FileInputStream(new File(place, "answer")), StandardCharsets.UTF_8))) {
                return answer.readLine();
            }
        } finally {
            new File(place, "claimed").delete();
        }
    }

    private static File claim(File session) throws IOException {
        String[] places = session.list();
        if (places == null) {
            throw new IOException("there is no directory " + session);
        }
        boolean interrupted = false;
        long start = System.nanoTime();
        try {
            while (System.nanoTime() - start < TimeUnit.MINUTES.toNanos(10)) {
                for (int number = 0; number < places.length; number++) {
                    File place = new File(session, Integer.toString(number));
                    if (place.isDirectory() && new File(place, "claimed").createNewFile()) {
                        return place;
                    }
                }
                try {
                    Thread.sleep(10);
                } catch (InterruptedException e) {
                    interrupted = true;
                }
            }
            throw new IOException("it does not answer");
        } finally {
            if (interrupted) {
                Thread.currentThread().interrupt();
            }
        }
    }

    /** The request fields that say which contract is used, and how. */
    static ObjectNode request(Spec spec, String contract, ObjectNode options) {
        ObjectNode request = Json.MAPPER.createObjectNode().put("contract", spec.feature + ":" + contract);
        request.set("options", options.deepCopy());
        return request;
    }
}
