// Unit tests of the effects recorder (same cases as the Rust runtime's).

#include <gtest/gtest.h>

#include <algorithm>

#include "sdd/sdd.hpp"

namespace {

sdd::ir::SideEffects expected() {
  sdd::ir::SideEffects e;
  e.db = {{"orders", 1}, {"carts", "emptied"}};
  e.events = {sdd::ir::EventEffect{"OrderPlaced"}};
  e.external_calls = {{"inventory", "reserve"}};
  e.cache_invalidated = {"cart:{customer_id}"};
  return e;
}

TEST(Effects, MatchingEffectsHaveNoProblems) {
  sdd::Effects effects;
  effects.db("orders", 1);
  effects.db("carts", "emptied");
  effects.event("OrderPlaced");
  effects.call("inventory", "reserve");
  effects.cache_invalidated("cart:42");
  EXPECT_EQ(sdd::compare(expected(), effects.recorded()), std::vector<std::string>{});
}

TEST(Effects, MissingWrongAndUndeclaredEffectsAreReported) {
  sdd::Effects effects;
  effects.db("orders", 2);
  effects.db("audit", 1);
  effects.call("mailer", "send");
  effects.cache_invalidated("cart:1");
  effects.cache_invalidated("session:1");
  auto problems = sdd::compare(expected(), effects.recorded());
  for (const char* wanted : {
           "`orders`: expected +1 rows, recorded +2",
           "expected a change to `carts` (emptied), none recorded",
           "undeclared change to `audit`: 1",
           "expected event `OrderPlaced`, not emitted",
           "expected external call `inventory.reserve`, not made",
           "undeclared external call `mailer.send`",
           "undeclared cache invalidation `session:1`",
       }) {
    EXPECT_NE(std::find(problems.begin(), problems.end(), wanted), problems.end())
        << "missing " << wanted;
  }
  EXPECT_EQ(std::find(problems.begin(), problems.end(), "undeclared cache invalidation `cart:1`"),
            problems.end());
}

sdd::ir::SideEffects counted() {
  sdd::ir::SideEffects e;
  e.events = {{"Shipped", 2}, {"Pinged", std::nullopt}, {"Placed"}};
  e.external_calls = {{"mailer", "send", 1}, {"audit", "log", std::nullopt}, {"bank", "charge", 3}};
  return e;
}

TEST(Effects, CountsAreChecked) {
  sdd::Effects effects;
  for (int i = 0; i < 3; ++i) effects.event("Shipped");
  for (int i = 0; i < 5; ++i) effects.event("Pinged");
  effects.event("Placed");
  effects.event("Placed");
  effects.event("Zeta");
  effects.event("Alpha");
  effects.event("Alpha");
  effects.call("mailer", "send");
  effects.call("mailer", "send");
  for (int i = 0; i < 4; ++i) effects.call("audit", "log");
  effects.call("zoo", "feed");
  effects.call("ant", "dig");
  effects.call("ant", "dig");
  EXPECT_EQ(sdd::compare(counted(), effects.recorded()),
            (std::vector<std::string>{
                "event `Shipped`: expected 2, emitted 3",
                "event `Placed`: expected 1, emitted 2",
                "undeclared event `Alpha`",
                "undeclared event `Zeta`",
                "expected external call `bank.charge`, not made",
                "external call `mailer.send`: expected 1, made 2",
                "undeclared external call `ant.dig`",
                "undeclared external call `zoo.feed`",
            }));
}

TEST(Effects, AnyCountMeansAtLeastOnce) {
  sdd::Effects effects;
  effects.event("Shipped");
  effects.event("Shipped");
  effects.event("Placed");
  effects.call("mailer", "send");
  for (int i = 0; i < 3; ++i) effects.call("bank", "charge");
  EXPECT_EQ(sdd::compare(counted(), effects.recorded()),
            (std::vector<std::string>{"expected event `Pinged`, not emitted",
                                      "expected external call `audit.log`, not made"}));
  effects.event("Pinged");
  effects.call("audit", "log");
  EXPECT_EQ(sdd::compare(counted(), effects.recorded()), std::vector<std::string>{});
}

TEST(Effects, VerifyAndAssertNoneMarkTheRecordingVerified) {
  sdd::Effects effects;
  EXPECT_FALSE(effects.verified());
  effects.event("Seen");
  EXPECT_THROW(effects.assert_none(), sdd::Failure);
  EXPECT_TRUE(effects.verified());
  effects.clear();
  EXPECT_TRUE(effects.verified());

  sdd::Effects other;
  EXPECT_THROW(other.verify(), sdd::Failure);
  EXPECT_TRUE(sdd::Effects(other).verified());
}

TEST(Effects, AssertNoneMessage) {
  sdd::Effects effects;
  effects.event("Seen");
  try {
    effects.assert_none();
    FAIL() << "expected a failure";
  } catch (const sdd::Failure& e) {
    EXPECT_EQ(std::string(e.what()), "expected no side effects:\n  - undeclared event `Seen`");
  }
}

TEST(Ir, CountsAreRead) {
  auto specs = sdd::ir::parse(R"({"sdd_ir": 2, "specs": [{"source": "x.spec.yaml", "spec": {
    "feature": "x", "requirements": {"FR-001": {"title": "T", "side_effects": {
      "events": [{"name": "A", "count": 2}, {"name": "B", "count": null}],
      "external_calls": [{"service": "s", "operation": "o", "count": null}]}}}}}]})");
  const auto& effects = *specs.at(0)->requirement("FR-001")->side_effects;
  ASSERT_EQ(effects.events.size(), 2u);
  EXPECT_EQ(effects.events[0].name, "A");
  EXPECT_EQ(effects.events[0].count, sdd::ir::Count(2));
  EXPECT_EQ(effects.events[1].count, std::nullopt);
  ASSERT_EQ(effects.external_calls.size(), 1u);
  EXPECT_EQ(effects.external_calls[0].count, std::nullopt);
}

TEST(Ir, OtherVersionsAreRejected) {
  try {
    sdd::ir::parse(R"({"sdd_ir": 1, "specs": []})");
    FAIL() << "expected a configuration error";
  } catch (const sdd::ConfigError& e) {
    EXPECT_NE(std::string(e.what()).find("spec document version 1 is not supported (expected 2)"),
              std::string::npos)
        << e.what();
  }
}

TEST(Effects, CopiesShareTheRecording) {
  sdd::Effects effects;
  sdd::Effects copy = effects;
  copy.event("Seen");
  EXPECT_FALSE(effects.is_empty());
  EXPECT_THROW(effects.assert_none(), sdd::Failure);
  effects.clear();
  EXPECT_NO_THROW(effects.assert_none());
}

TEST(Effects, VerifyNeedsASpec) {
  sdd::Effects effects;
  EXPECT_THROW(effects.verify(), sdd::Failure);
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
