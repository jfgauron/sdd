# frozen_string_literal: true

# The interface guard on spec/fixtures/interfaces: a command, an event and a file.
RSpec.describe "the interface guard" do
  include Scenario

  interface_prelude = <<~RUBY
    require "json"
    require "tmpdir"
    require "sdd/rspec"

    HERE = { directory: #{File.join(Scenario::FIXTURES, 'interfaces').inspect} }.freeze

    Sdd::RSpec.setup(specs: ["spec/fixtures/interfaces"], strict: true, root: #{File.dirname(Scenario::LIB).inspect})
  RUBY

  roles = <<~RUBY
    Sdd.authorization("greet") do |role, ctx|
      ctx.interface("greet", **HERE, environment: { ROLE: role }).use(name: "Ada")
    end
  RUBY

  greetings = <<~RUBY
    Sdd.rule("BR-001") do |name:|
      seen = Sdd.context.interface("greet", **HERE).use(name: name).expect(0)
      { printed: seen.observation["stdout"].strip }
    end
  RUBY

  greets = <<~'RUBY'
    RSpec.describe "tool" do
      it "greets", spec: "FR-001" do
        greet = sdd_interface("greet", **HERE)
        seen = greet.use(name: "Ada", environment: { GREETING: "Hi" }).expect(0)
        expect(seen.observation["stdout"]).to eq("Hi, Ada!\n")
        expect(seen.exception).to be_nil
        expect(greet.use(name: "bad").expect("ERR-001").exception.code).to eq("BAD_WORD")
        greet.use.expect(2)
      end
    end
  RUBY

  takes_words = <<~RUBY
    RSpec.describe "tool" do
      it "takes words", spec: "FR-002" do
        Dir.mktmpdir do |dir|
          said = sdd_interface("word_said", directory: dir) do |delivery|
            word = delivery.payload["word"]
            raise Sdd::CatalogError, "BAD_WORD" if !word.is_a?(String) || word == "bad"

            File.write(File.join(dir, "words.json"), JSON.generate([word]))
          end
          said.use(payload: { word: "hi" }).expect("accepted")
          said.use(payload: { word: "bad" }).expect("ERR-001")
          said.use(payload: { word: 3 }).expect("ERR-001")
          sdd_interface("word_list", directory: dir).use.expect("written")
        end
      end
    end
  RUBY

  # Keeps a log, in the new directory that sdd makes for the test.
  define_method(:logs) do |log, check = ".expect(0)"|
    <<~RUBY
      RSpec.describe "tool" do
        it "logs", spec: "FR-003" do
          sdd_interface("greet").use(name: "Ada", environment: { LOG: #{log.inspect} })#{check}
        end
      end
    RUBY
  end

  define_method(:tool) { |*parts| run_scenario(*parts, prelude: interface_prelude) }

  it "uses and covers interfaces" do
    result = tool(roles, greetings, greets, takes_words, logs("1"))
    expect(result).to be_success, result.output
    expect(result.output).to include("tool: 11/11 spec items covered")
  end

  it "reports outcomes that no passing example saw" do
    result = tool(roles, <<~RUBY)
      RSpec.describe "tool" do
        it("works around", spec: "FR-001") {}
        it("fails", spec: "FR-002") { sdd_interface("greet", **HERE).use.expect(0) }
      end
    RUBY
    expect(result.failure("tool fails")).to include("`greet`: expected 0, got outcome 2: {")
    expect(result.output).to include(
      "unproven FR-001 Greet someone  (no passing test of it used `greet` through sdd)",
      "missing  outcome 2 of `greet`  (no passing test saw it)"
    )
    expect(result.output).not_to include("outcome 0 of `greet`")
  end

  it "lets an authorization binding raise the error" do
    result = tool(<<~RUBY)
      Sdd.authorization("greet") do |role, ctx|
        seen = ctx.interface("greet", **HERE, environment: { ROLE: role }).use(name: "Ada")
        raise seen.exception if seen.exception
      end
    RUBY
    expect(result.examples.map { |e| e["status"] }).to eq(%w[pending passed passed]), result.output
  end

  {
    "an undeclared outcome" => ['sdd_interface("greet", **HERE).use(name: "crash")',
                                "gave the outcome 3, which the contract does not declare"],
    "an outcome that is not as declared" => [
      'sdd_interface("greet", **HERE).use(name: "Ada", environment: { GREETING: "hi" })', "stdout does not match"
    ],
    "a missing receiver" => ['sdd_interface("word_said").use', "as a block"],
    "an error without a code" => ['sdd_interface("word_said") { raise "oops" }.use(payload: { word: "hi" })',
                                  "failed with RuntimeError: oops"]
  }.each do |name, (code, told)|
    it "fails #{name}" do
      result = tool("RSpec.describe('it') { it('breaks', spec: 'FR-001') { #{code} } }")
      expect(result.failure("it breaks")).to include(told)
    end

    it "fails #{name}, also when the test rescues the error" do
      test = "begin; #{code}; rescue StandardError; nil; end"
      result = tool("RSpec.describe('it') { it('breaks', spec: 'FR-001') { #{test} } }")
      expect(result.failure("it breaks")).to include(told)
    end
  end

  it "fails an interface that is used as a function" do
    result = tool("RSpec.describe('it') { it('breaks', spec: 'FR-001') { sdd_contract('greet') { 3 } } }")
    expect(result.failure("it breaks")).to include("is a cli interface")
  end

  it "keeps the failure of an expectation in the code that reads an event" do
    result = tool(<<~RUBY)
      RSpec.describe "tool" do
        it "takes words", spec: "FR-002" do
          sdd_interface("word_said") { |said| expect(said.payload["word"]).to eq("ho") }.use(payload: { word: "hi" })
        end
      end
    RUBY
    expect(result.failure("tool takes words")).to include('expected: "ho"')
  end

  it "sees the side effects of a refused call, not those of its setup" do
    binding = <<~RUBY
      Sdd.authorization("greet") do |role, ctx|
        Dir.mktmpdir do |dir|
          ctx.interface("greet", directory: dir).use(name: "Ada", environment: { LOG: "1" })
          ctx.interface("greet", directory: dir, environment: { ROLE: role }).use(name: "Ada")
        end
      end
    RUBY
    expect(tool(binding).example("tool::greet[as-guest]")["status"]).to eq("passed")
  end

  it "checks the side effects of an interface" do
    {
      logs("") => "expected created file `log/*.txt`, none",
      logs("1", "") => "`greet` was used, but its outcome was never checked: add .expect(...)"
    }.each { |test, told| expect(tool(roles, test).failure("tool logs")).to include(told) }
  end

  it "fails for a service that the wiring does not have" do
    result = tool('RSpec.describe("it") { it("pays", spec: "FR-001") { sdd_service("printer").address } }')
    expect(result.failure("it pays")).to include("printer")
  end

  # A spec document with one contract, `go`.
  define_method(:go_prelude) do |contract, rest|
    go = { kind: "cli", mode: "exchange", outcomes: [], raises: [], input: {}, **contract }
    spec = { feature: "x", title: "X", requirements: {}, contracts: { go: go },
             security: { authz: {}, denied_error: nil }, **rest }
    document = JSON.generate(sdd_ir: 4, specs: [{ source: "x", spec: spec }])
    <<~RUBY
      require "tmpdir"
      require "sdd/rspec"
      Sdd::RSpec.setup(strict: true, document: #{document.inspect})
    RUBY
  end

  it "does not take a failure of the guard for a denial" do
    prelude = go_prelude({ roles: true }, { security: { authz: { guest: [] }, denied_error: nil } })
    binding = 'Sdd.authorization("go") { |_, ctx| ctx.interface("go") { nil }.use }'
    expect(run_scenario(binding, prelude: prelude).failure("x::go[as-guest]")).to include("sdd uses the real one")
    binding = 'Sdd.authorization("go") { |_, ctx| ctx.interface("go").use }'
    result = run_scenario(binding, prelude: prelude, env: { "SDD_BIN" => "/nonexistent/sdd", "SDD_SESSION" => nil })
    expect(result.failure("x::go[as-guest]")).to include("`sdd exchange` failed")
  end
end
