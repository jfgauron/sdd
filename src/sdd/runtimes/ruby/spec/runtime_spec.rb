# frozen_string_literal: true

RSpec.describe "the sdd RSpec runtime" do
  include Scenario

  def without(*parts) = Scenario::ALL - parts

  it "passes and covers everything" do
    result = run_scenario(*Scenario::ALL)
    expect(result).to be_success, result.output
    expect(result.output).to include("calc: 5/5 spec items covered")
    # 1 test + 4 rows + 2 states + 1 performance + 2 authorization cells
    expect(result.examples.size).to eq(10)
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

  # Runs an example of FR-001 with this code.
  def run_adds(code, *more, **)
    test = "RSpec.describe('add') { it('adds', spec: 'FR-001') { #{code} } }"
    run_scenario(test, *more, *without(Scenario::TEST), **)
  end

  it "fails undeclared side effects" do
    message = run_adds(<<~RUBY).failure("add adds")
      add_in_directory(Sdd.context) do |a, b, dir|
        File.write(File.join(dir, "oops"), "x")
        add(a, b, directory: dir)
      end
    RUBY
    expect(message).to eq("side effects do not match FR-001:\n  - undeclared created file `oops`")
  end

  it "fails a declared side effect that does not happen" do
    message = run_adds("add_in_directory(Sdd.context) { 3 }").failure("add adds")
    expect(message).to include("expected created file `added.log`, none")
  end

  it "sees the side effects of a function that raises" do
    message = run_adds(<<~RUBY).failure("add adds")
      Dir.mktmpdir do |dir|
        guard = sdd_contract("add", directory: dir) do
          File.write(File.join(dir, "oops"), "x")
          raise CalcError, "TOO_BIG"
        end
        guard.expect_error("ERR-001", a: 1000, b: 1)
      end
    RUBY
    expect(message).to include("undeclared created file `oops`")
  end

  it "does not prove side effects without a session" do
    result = run_scenario(*Scenario::ALL, env: { "SDD_SESSION" => nil, "SDD_UNSEEN" => "nobody saw it" })
    expect(result).not_to be_success
    expect(result.examples.map { |e| e["status"] }.uniq).to eq(["passed"])
    expect(result.output).to include(
      "unproven FR-001 Add numbers  (its side effects are not proven: nobody saw it)"
    )
  end

  it "tells apart processes that run at the same time" do
    results = Array.new(6) { Thread.new { run_scenario(*Scenario::ALL) } }.map(&:value)
    results.each { |result| expect(result).to be_success, result.output }
  end

  it "knows the example of a context that another thread uses" do
    result = run_adds(<<~RUBY)
      ctx = Sdd.context
      Thread.new { add_in_directory(ctx) { |a, b, dir| add(a, b, directory: dir) } }.join
    RUBY
    expect(result).to be_success, result.output
  end

  it "asks nothing of sdd after the end of an example" do
    result = run_scenario(<<~RUBY, *Scenario::ALL)
      RSpec.describe "add" do
        around do |example|
          example.run
          add_in_directory(Sdd.context) { 3 }
        end
        it("adds", spec: "FR-001") { add_in_directory(Sdd.context) { |a, b, dir| add(a, b, directory: dir) } }
      end
    RUBY
    expect(result.failure("add adds")).to include("after the end of the test")
    expect(result.example("calc adds numbers")["status"]).to eq("passed")
  end

  it "starts again when an example runs again" do
    result = run_adds(<<~RUBY, <<~MORE)
      add_in_directory(Sdd.context) do |a, b, dir|
        File.write(File.join(dir, "oops"), "x") if ($runs += 1) == 1
        add(a, b, directory: dir)
      end
    RUBY
      $runs = 0
      RSpec.configure do |config|
        config.around do |example|
          example.run
          next unless example.exception && $runs == 1

          example.example.instance_variable_set(:@exception, nil)
          example.run
        end
      end
    MORE
    expect(result).to be_success, result.output
  end

  it "finishes its requests when the test is interrupted" do
    result = run_adds(<<~RUBY)
      require "timeout"
      200.times do |n|
        Timeout.timeout(0.0001 * ((n % 50) + 1)) { sdd_contract("add") { 3 }.call(a: 1, b: 2) }
      rescue Timeout::Error
        nil
      end
      add_in_directory(Sdd.context) { |a, b, dir| add(a, b, directory: dir) }
    RUBY
    expect(result).to be_success, result.output
    expect(Dir.glob(File.join(ENV.fetch("SDD_SESSION"), "*", "claimed"))).to be_empty
  end

  it "keeps the failure of a test that fails on its own" do
    message = run_adds('add_in_directory(Sdd.context) { 3 }; raise "boom"').failure("add adds")
    expect(message).to eq("boom")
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
    authz = 'Sdd.authorization("add") { |_role, ctx| add_in_directory(ctx) { |a, b| add(a, b) } }'
    message = run_scenario(authz, *without(Scenario::AUTHZ)).failure("calc::add[as-guest]")
    expect(message).to include(
      "role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))"
    )
  end

  it "fails a refused call with side effects" do
    authz = <<~RUBY
      Sdd.authorization("add") do |role, ctx|
        add_in_directory(ctx) do |a, b, dir|
          File.write(File.join(dir, "audit"), "x")
          add(a, b, directory: dir, role: role)
        end
      end
    RUBY
    message = run_scenario(authz, *without(Scenario::AUTHZ)).failure("calc::add[as-guest]")
    expect(message).to include("refused call had side effects")
    expect(message).to include("undeclared created file `audit`")
  end

  it "fails a refused call that nobody saw" do
    authz = 'Sdd.authorization("add") { |role| add(1, 2, role: role) }'
    message = run_scenario(authz, *without(Scenario::AUTHZ)).failure("calc::add[as-guest]")
    expect(message).to include("nobody saw what the refused call of `add` did")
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
    expect(result.output).to include("calc: 4/5 spec items covered")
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

RSpec.describe Sdd::Index do
  it "rejects spec documents of another version" do
    expect { described_class.from_json('{"sdd_ir": 1, "specs": []}') }.to raise_error(
      Sdd::ConfigurationError, /spec document version 1 is not supported \(expected 4\)/
    )
  end
end
