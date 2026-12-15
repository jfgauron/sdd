# frozen_string_literal: true

require "rspec/core"
require_relative "../sdd"

module Sdd
  # RSpec integration: examples generated from the specs, `spec:` tags, the
  # `sdd_effects` / `sdd_contract` helpers, the coverage report and strict mode.
  #
  #   # spec/spec_helper.rb
  #   require "sdd/rspec"
  #   Sdd::RSpec.setup(specs: ["spec"], strict: true)
  #
  # Generated examples are named `{feature}::BR-001[1]`, `{feature}::{machine}[{state}]`,
  # `{feature}::{contract}[performance]` and `{feature}::{contract}[as-{role}]`
  # (`rspec -e "BR-001"` runs some of them).
  module RSpec
    NO_EFFECTS = "checked after the test, which did not use sdd_effects"

    # Available in every example.
    module Helpers
      # The example's side-effect recorder; `verify` checks it against the requirement
      # the example is tagged with.
      def sdd_effects
        @sdd_effects ||= Sdd::RSpec.effects_for(::RSpec.current_example)
      end

      # A guard enforcing contract `name` ("greet" or "feature:greet"); the block is the
      # implementation, called with the input.
      def sdd_contract(name, &implementation)
        Sdd::RSpec.contract_for(::RSpec.current_example, name, implementation)
      end
    end

    class << self
      attr_reader :suite

      # Load the specs (through `sdd export <specs>`, run in `root`) and generate their
      # examples. `strict: true` fails the run when a spec item has no passing example
      # (not enforced when examples are filtered). `document:` is an already exported document
      # (JSON), used instead of running `sdd export`.
      def setup(specs: ["spec"], strict: false, perf_runs: 30, root: Dir.pwd, document: nil)
        raise ConfigurationError, "Sdd::RSpec.setup was already called" if @suite

        @suite = Suite.new(load_index(specs, root, document), strict: strict, perf_runs: perf_runs)
        @links = nil
        Examples.define(@suite, caller)
        configure_rspec
        @suite
      end

      def effects_for(example)
        _, requirements, = link_of(example)
        default = requirements.size == 1 ? requirements.first : nil
        Effects.new(resolver: @suite.requirement_resolver, default: default)
      end

      def contract_for(example, name, implementation)
        _, _, feature, = link_of(example)
        feature ||= example&.metadata&.dig(:sdd_feature)
        @suite.contract(name, feature, implementation)
      end

      # After a requirement example that passed without calling `verify` or `assert_none`:
      # check its side effects against each of its requirements that declares them.
      def after_example(example, effects)
        return unless passed_requirement_example?(example)

        resolve = @suite.requirement_resolver
        requirements = link_of(example)[1].map { |ref| resolve.call(ref) }
        return if requirements.all? { |_, expected| expected.nil? }

        if effects.nil?
          Effects.auto_verify(Effects.new, requirements, NO_EFFECTS)
        else
          Effects.auto_verify(effects, requirements)
        end
      end

      # Check references, then watch the run (called before the suite).
      def before_suite
        @links = {}
        problems = @suite.binding_problems + all_examples.flat_map { |example| link_example(example) }
        unless problems.empty?
          @links = nil
          raise ConfigurationError, "sdd: invalid spec references:\n  #{problems.join("\n  ")}"
        end
        ::RSpec.configuration.reporter.register_listener(self, :close)
      end

      # Reporter notification at the very end of the run: coverage and strict mode.
      def close(_notification)
        return if @links.nil? || ::RSpec.configuration.dry_run?

        RunReport.new(@suite, all_examples, method(:covers_of)).finish
      end

      private

      # The index from `sdd export <specs>`, or from `document:` (an already exported document).
      def load_index(specs, root, document)
        document ? Index.from_json(document) : Index.load(Array(specs).map(&:to_s), root: root)
      end

      def configure_rspec
        ::RSpec.configure do |config|
          config.include Helpers
          config.backtrace_exclusion_patterns << /\A#{Regexp.escape(File.expand_path('..', __dir__))}/
          config.before(:suite) { Sdd::RSpec.before_suite }
          config.after(:example) { |example| Sdd::RSpec.after_example(example, @sdd_effects) }
        end
      end

      def passed_requirement_example?(example)
        !example.metadata[:spec].nil? && !(example.exception || example.skipped? || example.pending?)
      end

      # Link a tagged example to its spec items; returns the problems found.
      def link_example(example)
        refs = example.metadata[:spec]
        return [] if refs.nil?

        link = @links[example.id] = @suite.link(refs)
        link[3].map { |problem| "#{example.location} (#{example.full_description}): #{problem}" }
      end

      def all_examples
        ::RSpec.world.example_groups.flat_map(&:descendants).flat_map(&:examples)
      end

      def link_of(example)
        return [[], [], nil, []] if example.nil?

        refs = example.metadata[:spec]
        return [[], [], nil, []] if refs.nil?

        (@links && @links[example.id]) || @suite.link(refs)
      end

      def covers_of(example)
        link_of(example)[0] + (example.metadata[:sdd_covers] || [])
      end
    end

    # Defines the examples generated from the specs.
    module Examples
      module_function

      def define(suite, location)
        suite.cases.group_by(&:feature).each do |feature, cases|
          spec_i = suite.index.specs.index { |s| s["feature"] == feature }
          group = ::RSpec.describe(feature, sdd: true, sdd_feature: spec_i, caller: location)
          cases.each { |example_case| define_example(group, example_case, location) }
        end
      end

      def define_example(group, example_case, location)
        example = group.it(example_case.name, sdd_covers: example_case.covers, caller: location) do
          reason = example_case.skip_reason.call
          skip(reason) if reason
          Examples.run(example_case, location)
        end
        example.metadata[:full_description] = example_case.full_name
      end

      def run(example_case, location)
        example_case.body.call
      rescue Failure => e
        # Point at the setup call rather than inside the runtime.
        e.set_backtrace(location)
        raise
      end
    end

    # The end of a run: spec coverage from the examples' results, and strict mode.
    class RunReport
      def initialize(suite, examples, covers)
        @suite = suite
        @examples = examples
        @covers = covers
        @run = examples.reject { |e| e.execution_result.status.nil? }
      end

      # Print the coverage report; in strict mode, fail the run if a spec item is not
      # covered by a passing example.
      def finish
        coverage = @suite.coverage(results)
        partial = partial_run?
        strict_failed = @suite.strict && !partial && !tests_failed? && uncovered?(coverage)
        $stdout.puts @suite.report(coverage, strict_failed: strict_failed, not_enforced: @suite.strict && partial)
        ::RSpec.world.non_example_failure = true if strict_failed
      end

      private

      def results
        @run.map { |example| [@covers.call(example), status_of(example), example.execution_result.pending_message] }
      end

      def status_of(example)
        status = example.execution_result.status
        %i[passed failed].include?(status) ? status : :skipped
      end

      def tests_failed?
        ::RSpec.world.non_example_failure || @run.any? { |e| e.execution_result.status == :failed }
      end

      def uncovered?(coverage)
        coverage.any? { |_, _, status, _| status != "passed" }
      end

      # Strict mode is not enforced when only some examples ran (filters, file
      # arguments, --fail-fast...).
      def partial_run?
        world = ::RSpec.world
        filtered = world.example_groups.flat_map(&:descendants).sum { |g| world.filtered_examples[g].size }
        filtered < @examples.size || @run.size < filtered || !all_files?
      end

      # Whether every file under the default path ran (no file arguments narrowed the run).
      def all_files?
        config = ::RSpec.configuration
        config.files_to_run.sort == config.send(:get_files_to_run, [config.default_path]).sort
      rescue StandardError
        true
      end
    end
  end
end
