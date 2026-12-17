# frozen_string_literal: true

# The runtime's own tests. Most scenarios run RSpec in a subprocess on a generated
# spec file that uses the runtime on spec/fixtures/calc.spec.yaml (read through
# `sdd export`, so the sdd CLI must be installed). Run them with `sdd test -- bundle exec rspec`.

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
    require "tmpdir"

    class CalcError < StandardError
      attr_reader :code

      def initialize(code)
        super(code)
        @code = code
      end
    end

    # Writes added.log in `directory`, if there is one.
    def add(a, b, directory: nil, role: "user")
      raise CalcError, "FORBIDDEN" unless role == "user"
      raise CalcError, "TOO_BIG" if a >= 1000 || b >= 1000

      File.write(File.join(directory, "added.log"), "x") if directory
      a + b
    end

    # Calls the block through the contract `add`, in a new directory.
    def add_in_directory(ctx)
      Dir.mktmpdir do |dir|
        ctx.contract("add", directory: dir) { |i| yield i[:a], i[:b], dir }.call(a: 1, b: 2)
      end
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

    Sdd::RSpec.setup(specs: [#{File.join(FIXTURES, 'calc.spec.yaml').inspect}], strict: true, perf_runs: 5)
  RUBY

  RULE = 'Sdd.rule("BR-001") { |n:| { sign: sign(n) } }'
  DOOR = 'Sdd.state_machine("door", Door.new)'
  PERF = 'Sdd.performance("add") { -> { add(1, 2) } }'
  AUTHZ = <<~RUBY
    Sdd.authorization("add") do |role, ctx|
      add_in_directory(ctx) { |a, b, dir| add(a, b, directory: dir, role: role) }
    end
  RUBY
  TEST = <<~RUBY
    RSpec.describe "calc" do
      it "adds numbers", spec: "FR-001" do
        Dir.mktmpdir do |dir|
          sum = sdd_contract("add", directory: dir) { |i| add(i[:a], i[:b], directory: dir) }.call(a: 1, b: 2)
          raise "wrong sum" unless sum == 3
        end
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
  def run_scenario(*parts, args: [], env: {}, prelude: PRELUDE)
    Dir.mktmpdir do |dir|
      FileUtils.mkdir_p(File.join(dir, "t"))
      File.write(File.join(dir, "t", "scenario_spec.rb"), [prelude, *parts].join("\n"))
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
