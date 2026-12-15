package sdd;

import java.util.Map;

import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

/** One decision-table row's inputs. */
public final class Row {
    private final String caseName;
    private final ObjectNode values;

    Row(String caseName, ObjectNode values) {
        this.caseName = caseName;
        this.values = values;
    }

    /** The input {@code name}, converted to {@code type}. Fails the test if it does not fit. */
    public <T> T get(String name, Class<T> type) {
        JsonNode value = value(name);
        try {
            return Json.MAPPER.treeToValue(value, type);
        } catch (RuntimeException e) {
            throw new SpecFailure(caseName + ": input `" + name + "` = " + value + " has the wrong type: "
                    + e.getMessage(), e);
        }
    }

    public <T> T get(String name, TypeReference<T> type) {
        JsonNode value = value(name);
        try {
            return Json.MAPPER.convertValue(value, type);
        } catch (RuntimeException e) {
            throw new SpecFailure(caseName + ": input `" + name + "` = " + value + " has the wrong type: "
                    + e.getMessage(), e);
        }
    }

    public String getString(String name) {
        return get(name, String.class);
    }

    public long getLong(String name) {
        return get(name, Long.class);
    }

    public int getInt(String name) {
        return get(name, Integer.class);
    }

    public double getDouble(String name) {
        return get(name, Double.class);
    }

    public boolean getBoolean(String name) {
        return get(name, Boolean.class);
    }

    /** The raw JSON value of input {@code name}. */
    public JsonNode value(String name) {
        JsonNode value = values.get(name);
        if (value == null) {
            throw new SpecFailure(caseName + ": no input named `" + name + "`");
        }
        return value;
    }

    public boolean has(String name) {
        return values.has(name);
    }

    /** All the inputs. */
    public Map<String, Object> asMap() {
        return Json.MAPPER.convertValue(values, new TypeReference<Map<String, Object>>() {});
    }

    @Override
    public String toString() {
        return caseName;
    }
}
