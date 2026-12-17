// Tests of the parts that need no run.

#include <gtest/gtest.h>

#include "sdd/sdd.hpp"

namespace {

TEST(Ir, SideEffectsAreDeclaredOrNot) {
  auto specs = sdd::ir::parse(R"({"sdd_ir": 4, "specs": [{"source": "x.spec.yaml", "spec": {
    "feature": "x", "requirements": {
      "FR-001": {"title": "T", "side_effects": {}},
      "FR-002": {"title": "T", "side_effects": null}}}}]})");
  EXPECT_TRUE(specs.at(0)->requirement("FR-001")->side_effects);
  EXPECT_FALSE(specs.at(0)->requirement("FR-002")->side_effects);
}

TEST(Ir, OtherVersionsAreRejected) {
  try {
    sdd::ir::parse(R"({"sdd_ir": 1, "specs": []})");
    FAIL() << "expected a configuration error";
  } catch (const sdd::ConfigError& e) {
    EXPECT_NE(std::string(e.what()).find("spec document version 1 is not supported (expected 4)"),
              std::string::npos)
        << e.what();
  }
}

TEST(Validate, SchemaViolationsListPaths) {
  sdd::json schema = {{"type", "object"},
                      {"required", {"when"}},
                      {"properties", {{"when", {{"type", "string"}, {"format", "date-time"}}}}}};
  EXPECT_NO_THROW(sdd::validate(schema, {{"when", "2024-01-02T03:04:05Z"}}, "x"));
  try {
    sdd::validate(schema, {{"when", "yesterday"}}, "thing input");
    FAIL() << "expected a failure";
  } catch (const sdd::Failure& e) {
    std::string message = e.what();
    EXPECT_NE(message.find("thing input violates its schema"), std::string::npos) << message;
    EXPECT_NE(message.find("when: "), std::string::npos) << message;
  }
}

}  // namespace
