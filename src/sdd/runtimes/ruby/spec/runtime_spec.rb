# frozen_string_literal: true

RSpec.describe "the sdd RSpec runtime" do
  include Scenario

  def without(*parts) = Scenario::ALL - parts

  it "passes and covers everything" do
    result = run_scenario(*Scenario::ALL)
    expect(result).to be_success, result.output
    expect(result.output).to include("calc: 6/6 spec items covered")
    # 2 tests + 4 rows + 2 states + 1 performance + 2 authorization cells
    expect(result.examples.size).to eq(11)
    expect(result.examples.map { |e| e["status"] }.uniq).to eq(["passed"])
    expect(result.examples.map { |e| e["full_description"] }).to include(
      "calc::BR-001[1]", "calc::door[closed]", "calc::door[open]", "calc::add[performance]",
      "calc::add[as-user]", "calc::add[as-guest]"
    )
  end

  it "reports a wrong rule output" do
    rule = 'Sdd.rule("BR-001") { |n:| { sign: n.zero? ? "positive" : sign(n) } }'
    message = run_scenario(rule, *without(Scenario::RULE)).failure("calc::BR-001[2]")
    expect(message).to include("BR-001 row 2 (n=0)")
    expect(message).to include('sign: expected "zero", got "positive"')
  end

  it "fails a row expecting an error that returns" do
    rule = 'Sdd.rule("BR-001") { |n:| { sign: "positive" } }'
    message = run_scenario(rule, *without(Scenario::RULE)).failure("calc::BR-001[4]")
    expect(message).to include("expected ERR-001, but it returned")
  end

  it "fails a forbidden transition that is accepted" do
    door = 'Sdd.state_machine("door", Door.new(allow_same: true))'
    message = run_scenario(door, *without(Scenario::DOOR)).failure("calc::door[closed]")
    expect(message).to include("closed -> closed is forbidden but was accepted")
  end

  it "fails undeclared side effects" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "records", spec: "FR-001" do
          sdd_effects.event("Added")
          sdd_effects.event("Oops")
          sdd_effects.verify
        end
      end
    RUBY
    message = run_scenario(test, *without(Scenario::TEST)).failure("add records")
    expect(message).to include("undeclared event `Oops`")
  end

  it "fails an event emitted more often than declared" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "emits twice", spec: "FR-001" do
          sdd_effects.event("Added").event("Added")
          sdd_effects.verify
        end
      end
    RUBY
    message = run_scenario(test, *without(Scenario::TEST)).failure("add emits twice")
    expect(message).to eq("side effects do not match FR-001:\n  - event `Added`: expected 1, emitted 2")
  end

  it "verifies a requirement test that does not verify when its effects match" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "adds", spec: "FR-001" do
          add(1, 2, events: sdd_effects)
        end
      end
    RUBY
    result = run_scenario(test, *without(Scenario::TEST))
    expect(result.example("add adds")["status"]).to eq("passed"), result.output
  end

  it "fails a requirement test that does not verify when its effects do not match" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "adds", spec: "FR-001" do
          sdd_effects.event("Oops")
        end
      end
    RUBY
    message = run_scenario(test, *without(Scenario::TEST)).failure("add adds")
    expect(message).to eq(
      "side effects do not match FR-001 (checked after the test, which did not call verify or " \
      "assert_none):\n  - expected event `Added`, not emitted\n  - undeclared event `Oops`"
    )
  end

  it "checks a requirement test that never uses sdd_effects" do
    test = 'RSpec.describe("add") { it("adds", spec: "FR-001") { add(1, 2) } }'
    message = run_scenario(test, *without(Scenario::TEST)).failure("add adds")
    expect(message).to include("FR-001 (checked after the test, which did not use sdd_effects)")
  end

  it "lets assert_none replace the automatic check" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "refuses", spec: "FR-001" do
          sdd_contract("add") { |i| add(i[:a], i[:b], events: sdd_effects) }.expect_error("ERR-001", a: 1000, b: 1)
          sdd_effects.assert_none
        end
      end
    RUBY
    result = run_scenario(test, *without(Scenario::TEST))
    expect(result.example("add refuses")["status"]).to eq("passed"), result.output
  end

  it "keeps the failure of a test that fails on its own" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "fails", spec: "FR-001" do
          sdd_effects.event("Oops")
          raise "boom"
        end
      end
    RUBY
    message = run_scenario(test, *without(Scenario::TEST)).failure("add fails")
    expect(message).to eq("boom")
  end

  it "does not check a requirement without side_effects" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "adds", spec: "FR-002" do
          sdd_effects.event("Anything")
        end
      end
    RUBY
    result = run_scenario(test, *Scenario::ALL)
    expect(result.example("add adds")["status"]).to eq("passed"), result.output
  end

  it "validates contract inputs" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "validates", spec: "FR-001" do
          sdd_contract("add") { 3 }.call(a: 1, b: "2")
        end
      end
    RUBY
    message = run_scenario(test, *without(Scenario::TEST)).failure("add validates")
    expect(message).to include("add input violates its schema")
    expect(message).to include("b:")
  end

  it "fails errors the contract does not declare" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "raises", spec: "FR-001" do
          sdd_contract("add") { raise CalcError, "UNUSED" }.call(a: 1, b: 2)
        end
      end
    RUBY
    message = run_scenario(test, *without(Scenario::TEST)).failure("add raises")
    expect(message).to include("which the contract does not declare in raises")
  end

  it "has an expected-error helper" do
    test = <<~RUBY
      RSpec.describe "add" do
        it "expects", spec: "FR-001" do
          guard = sdd_contract("add") { |i| add(i[:a], i[:b]) }
          guard.expect_error("ERR-001", a: 1000, b: 1)
          guard.expect_error("ERR-001", a: 1, b: 1)
        end
      end
    RUBY
    message = run_scenario(test, *without(Scenario::TEST)).failure("add expects")
    expect(message).to include("expected ERR-001 (TOO_BIG), but `add` succeeded")
  end

  it "fails a forbidden role that gets through" do
    authz = 'Sdd.authorization("add") { |_role, effects| add(1, 2, events: effects) }'
    message = run_scenario(authz, *without(Scenario::AUTHZ)).failure("calc::add[as-guest]")
    expect(message).to include(
      "role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))"
    )
  end

  it "fails a refused call with side effects" do
    authz = <<~RUBY
      Sdd.authorization("add") do |role, effects|
        effects.event("Audit")
        add(1, 2, role: role)
      end
    RUBY
    message = run_scenario(authz, *without(Scenario::AUTHZ)).failure("calc::add[as-guest]")
    expect(message).to include("refused call had side effects")
    expect(message).to include("undeclared event `Audit`")
  end

  it "rejects tags naming unknown spec items" do
    test = 'RSpec.describe("nope") { it("nope", spec: "FR-042") {} }'
    result = run_scenario(test, *Scenario::ALL)
    expect(result).not_to be_success
    expect(result.output).to include("unknown spec item 'FR-042'")
  end

  it "rejects bindings for unknown rules" do
    result = run_scenario('Sdd.rule("BR-009") { {} }', *Scenario::ALL)
    expect(result).not_to be_success
    expect(result.output).to include('Sdd.rule("BR-009")')
  end

  it "fails strict mode when a requirement has no test" do
    result = run_scenario(*without(Scenario::TEST))
    expect(result).not_to be_success
    expect(result.examples.map { |e| e["status"] }.uniq).to eq(["passed"])
    expect(result.output).to include("calc: 4/6 spec items covered")
    expect(result.output).to match(/^  missing  FR-001 Add numbers  \(no example tagged spec: "FR-001"\)$/)
    expect(result.output).to include("strict: some spec items are not covered by a passing test")
  end

  it "does not enforce strict mode on filtered runs" do
    result = run_scenario(*without(Scenario::TEST), args: ["-e", "BR-001"])
    expect(result).to be_success, result.output
    expect(result.examples.size).to eq(4)
    expect(result.output).to include("strict not enforced: examples were filtered")
  end

  it "skips examples without a binding and reports them" do
    result = run_scenario(*without(Scenario::DOOR))
    expect(result.example("calc::door[open]")["status"]).to eq("pending")
    expect(result.output).to include(
      'skipped  state machine `door`  (no binding: register one with Sdd.state_machine("door", ...))'
    )
    expect(result).not_to be_success
  end

  it "reports a missing sdd CLI" do
    result = run_scenario(*Scenario::ALL, env: { "SDD_BIN" => "/nonexistent/sdd" })
    expect(result).not_to be_success
    expect(result.output).to include("cannot run `/nonexistent/sdd export`")
  end
end

RSpec.describe Sdd::Effects do
  let(:expected) do
    {
      "db" => { "orders" => 1, "carts" => "emptied" },
      "events" => [{ "name" => "OrderPlaced", "count" => 1 }],
      "external_calls" => [{ "service" => "inventory", "operation" => "reserve", "count" => nil }],
      "cache_set" => [],
      "cache_invalidated" => ["cart:{customer_id}"]
    }
  end

  it "accepts matching effects" do
    effects = described_class.new
    effects.db("orders", 1).db("carts", "emptied").event("OrderPlaced")
    effects.call("inventory", "reserve").call("inventory", "reserve").cache_invalidated("cart:42")
    expect(described_class.compare(expected, effects)).to eq([])
  end

  it "reports missing, wrong and undeclared effects" do
    effects = described_class.new
    effects.db("orders", 2).db("audit", 1).call("mailer", "send")
    effects.cache_invalidated("cart:1").cache_invalidated("session:1")
    expect(described_class.compare(expected, effects)).to include(
      "`orders`: expected +1 rows, recorded +2",
      "expected a change to `carts` (emptied), none recorded",
      "undeclared change to `audit`: 1",
      "expected event `OrderPlaced`, not emitted",
      "expected external call `inventory.reserve`, not made",
      "undeclared external call `mailer.send`",
      "undeclared cache invalidation `session:1`"
    )
  end

  it "checks event and call counts" do
    declared = {
      "events" => [{ "name" => "Shipped", "count" => 2 }, { "name" => "Logged", "count" => nil }],
      "external_calls" => [
        { "service" => "mailer", "operation" => "send", "count" => 1 },
        { "service" => "billing", "operation" => "charge", "count" => 2 }
      ]
    }
    effects = described_class.new.event("Shipped").event("Shipped").event("Logged").event("Logged")
    effects.call("mailer", "send").call("billing", "charge").call("billing", "charge")
    expect(described_class.compare(declared, effects)).to eq([])

    effects = described_class.new.event("Shipped").event("Shipped").event("Shipped").event("Extra")
    effects.call("mailer", "send").call("mailer", "send").call("other", "op").call("other", "op")
    expect(described_class.compare(declared, effects)).to eq(
      [
        "event `Shipped`: expected 2, emitted 3",
        "expected event `Logged`, not emitted",
        "undeclared event `Extra`",
        "expected external call `billing.charge`, not made",
        "external call `mailer.send`: expected 1, made 2",
        "undeclared external call `other.op`"
      ]
    )
  end

  it "remembers that verify or assert_none was called, across clear" do
    effects = described_class.new
    expect(effects).not_to be_verified
    effects.assert_none
    effects.clear
    expect(effects).to be_verified
    expect { described_class.auto_verify(effects.event("Oops"), [["FR-001", {}]]) }.not_to raise_error
  end

  it "clears and asserts nothing was recorded" do
    effects = described_class.new.event("Seen")
    expect(effects).not_to be_empty
    expect { effects.assert_none }.to raise_error(Sdd::Failure, /undeclared event `Seen`/)
    effects.clear
    expect(effects.assert_none).to be(true)
  end

  it "needs a requirement to verify against" do
    expect { described_class.new.verify }.to raise_error(Sdd::Failure, /verify needs a requirement/)
  end
end

RSpec.describe Sdd::Index do
  it "rejects spec documents of another version" do
    expect { described_class.from_json('{"sdd_ir": 1, "specs": []}') }.to raise_error(
      Sdd::ConfigurationError, /spec document version 1 is not supported \(expected 2\)/
    )
  end
end
