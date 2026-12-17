package sdd;

import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

/** Runs the sdd CLI. */
final class SddCli {
    private static final Executor PIPES = task -> Thread.ofPlatform().daemon().start(task);

    private SddCli() {}

    /** What a run gave. */
    record Ran(int status, String stdout, String stderr) {}

    /** Run {@code sdd <command> <specs>} in {@code root}, with {@code input} as its stdin. */
    static Ran run(Path root, String command, List<String> specs, String input) throws IOException {
        String given = System.getenv("SDD_BIN");
        String bin = given == null || given.isBlank() ? "sdd" : given;
        List<String> words = new ArrayList<>(List.of(bin, command));
        words.addAll(specs);
        Process process;
        try {
            process = new ProcessBuilder(words).directory(root.toFile()).start();
        } catch (IOException e) {
            throw new IOException("cannot run `" + bin + " " + command + "`: " + e.getMessage(), e);
        }
        // In threads of their own: a full pipe would block both processes.
        CompletableFuture<String> stderr = CompletableFuture.supplyAsync(
                () -> readAll(process.getErrorStream()), PIPES);
        PIPES.execute(() -> {
            try (var stdin = process.getOutputStream()) {
                stdin.write(input.getBytes(StandardCharsets.UTF_8));
            } catch (IOException ignored) {
                // It ended without reading its input: its exit status tells why.
            }
        });
        try {
            String stdout = readAll(process.getInputStream());
            return new Ran(process.waitFor(), stdout, stderr.join());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IOException("interrupted while running `" + bin + " " + command + "`", e);
        }
    }

    /** Send one request to {@code sdd exchange}; its problem fails the test. */
    static JsonNode ask(Path root, List<String> specs, ObjectNode request) {
        Ran ran;
        try {
            ran = run(root, "exchange", specs, request.toString());
        } catch (IOException e) {
            throw new SpecFailure("`sdd exchange` failed: " + e.getMessage());
        }
        if (ran.status() != 0) {
            throw new SpecFailure("`sdd exchange` failed: exit status " + ran.status() + "\n" + ran.stderr().strip());
        }
        return read(ran.stdout());
    }

    /** An answer of sdd; its problem fails the test. */
    static JsonNode read(String text) {
        JsonNode answer;
        try {
            answer = Json.MAPPER.readTree(text);
        } catch (RuntimeException e) {
            throw new SpecFailure("cannot read the answer of sdd: " + e.getMessage());
        }
        if (!answer.path("ok").asBoolean(false)) {
            throw new SpecFailure(answer.path("problem").asString(""));
        }
        return answer;
    }

    private static String readAll(InputStream in) {
        try (in) {
            return new String(in.readAllBytes(), StandardCharsets.UTF_8);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }
}
