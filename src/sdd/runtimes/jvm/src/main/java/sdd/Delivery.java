package sdd;

import java.nio.file.Path;

import tools.jackson.databind.JsonNode;

/**
 * What the code of the feature takes in: the {@code payload} and {@code headers} of a
 * consumed event, or the {@code path} of a file it reads.
 */
public record Delivery(Path path, JsonNode payload, JsonNode headers) {}
