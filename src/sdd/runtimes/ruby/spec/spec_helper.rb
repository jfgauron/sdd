# frozen_string_literal: true

# The runtime's own tests. Most scenarios run RSpec in a subprocess on a generated
# spec file that uses the runtime on spec/fixtures/calc.spec.yaml (read through
# `sdd export`, so the sdd CLI must be installed).

require "fileutils"
require "json"
require "open3"
require "tmpdir"
require "sdd"

module Scenario
  LIB = File.expand_path("../lib", __dir__)
  FIXTURES = File.expand_path("fixtures", __dir__)

  PRELUDE = <<~RUBY.freeze
    require "sdd/rspec"

    class CalcError < StandardError
      attr_reader :code

      def initialize(code)
        super(code)
        @code = code
      end
    end

    def add(a, b, events: nil, role: "user")
      raise CalcError, "FORBIDDEN" unless role == "user"
      raise CalcError, "TOO_BIG" if a >= 1000 || b >= 1000

      events&.event("Added")
      a + b
    end

    def sign(n)
      raise CalcError, "TOO_BIG" if n >= 1000
      return "negative" if n.negative?

      n.zero? ? "zero" : "positive"
    end

    class Door
      def initialize(allow_same: false)
        @allow_same = allow_same
      end

      def start(state) = { state: state }

      def apply(door, target)
        raise "already there" if door[:state] == target && !@allow_same

        door[:state] = target
      end

      def state_of(door) = door[:state]
    end

    Sdd::RSpec.setup(specs: [#{FIXTURES.inspect}], strict: true, perf_runs: 5)
  RUBY

  RULE = 'Sdd.rule("BR-001") { |n:| { sign: sign(n) } }'
  DOOR = 'Sdd.state_machine("door", Door.new)'
  PERF = 'Sdd.performance("add") { -> { add(1, 2) } }'
  AUTHZ = 'Sdd.authorization("add") { |role, effects| add(1, 2, events: effects, role: role) }'
  TEST = <<~RUBY
    RSpec.describe "calc" do
      it "adds numbers", spec: "FR-001" do
        sum = sdd_contract("add") { |i| add(i[:a], i[:b], events: sdd_effects) }.call(a: 1, b: 2)
        raise "wrong sum" unless sum == 3

        sdd_effects.verify
      end

      it "adds without declared effects", spec: "FR-002" do
        raise "wrong sum" unless add(2, 2, events: sdd_effects) == 4
      end
    end
  RUBY
  ALL = [RULE, DOOR, PERF, AUTHZ, TEST].freeze

  Result = Struct.new(:status, :output, :examples) do
    def success? = status.success?

    def example(name)
      examples.find { |e| e["full_description"] == name } or
        raise "no example #{name.inspect} in #{examples.map { |e| e['full_description'] }}"
    end

    def failure(name)
      e = example(name)
      raise "expected #{name} to fail, got #{e['status']}\n#{output}" unless e["status"] == "failed"

      e.dig("exception", "message")
    end
  end

  # Run RSpec on the prelude plus `parts` (bindings and tests).
  def run_scenario(*parts, args: [], env: {})
    Dir.mktmpdir do |dir|
      FileUtils.mkdir_p(File.join(dir, "t"))
      File.write(File.join(dir, "t", "scenario_spec.rb"), [PRELUDE, *parts].join("\n"))
      out_json = File.join(dir, "out.json")
      command = [Gem.ruby, "-I", LIB, Gem.bin_path("rspec-core", "rspec"), "--default-path", "t",
                 "--format", "progress", "--format", "json", "--out", out_json, *args]
      output, status = Open3.capture2e(env, *command, chdir: dir)
      examples = File.exist?(out_json) ? JSON.parse(File.read(out_json))["examples"] : []
      Result.new(status, output, examples)
    end
  end
end

RSpec.configure do |config|
  config.include Scenario
  config.disable_monkey_patching!
end
