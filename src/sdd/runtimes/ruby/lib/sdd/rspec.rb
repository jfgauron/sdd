# frozen_string_literal: true

require_relative "observe"
Sdd::Observe.start

require "rspec/core"
require_relative "../sdd"

# The RSpec side of the runtime.
module Sdd
  # What the running example uses, for the bindings of a rule, which get none.
  def self.context
    Sdd::RSpec.context_of(::RSpec.current_example)
  end

  # RSpec integration: examples generated from the specs, `spec:` tags, the
  # `sdd_contract` / `sdd_interface` / `sdd_service` helpers, the coverage report and strict mode.
  #
  #   # spec/spec_helper.rb
  #   require "sdd/rspec"
  #   Sdd::RSpec.setup(specs: ["spec"], strict: true)
  #
  # Generated examples are named `{feature}::BR-001[1]`, `{feature}::{machine}[{state}]`,
  # `{feature}::{contract}[performance]` and `{feature}::{contract}[as-{role}]`
  # (`rspec -e "BR-001"` runs some of them).
  module RSpec
    # Available in every example (see Context).
    module Helpers
      def sdd_contract(name, **, &)
        Sdd.context.contract(name, **, &)
      end

      def sdd_interface(name, **, &)
        Sdd.context.interface(name, **, &)
      end

      def sdd_service(name)
        Sdd.context.service(name)
      end
    end

    # The Talk of one run of an example, and the Context that uses it.
    Running = Struct.new(:talk, :context)

    class << self
      attr_reader :suite

      # Load the specs (through `sdd export <specs>`, run in `root`) and generate their
      # examples. `strict: true` fails the run when a spec item has no passing example
      # (not enforced when examples are filtered). `document:` is an already exported document
      # (JSON), used instead of running `sdd export`.
      def setup(specs: ["spec"], strict: false, perf_runs: 30, root: Dir.pwd, document: nil)
        raise ConfigurationError, "Sdd::RSpec.setup was already called" if @suite

        @paths = Array(specs).map { |path| File.expand_path(path.to_s, root) }
        @suite = Suite.new(load_index(specs, root, document), strict: strict, perf_runs: perf_runs)
        @links = nil
        Examples.define(@suite, caller)
        configure_rspec
        @suite
      end

      def context_of(example)
        running(example).context
      end

      # What an example uses and says to `sdd test`, from its first hook to its last.
      def running(example)
        raise ConfigurationError, "sdd: use a contract or a service only while an example runs" if example.nil?

        example.metadata[:sdd_running] ||= start(example)
      end

      # An example that runs again (a retry) is a new test.
      def before_example(example)
        example.metadata.delete(:sdd_running) if example.metadata[:sdd_running]&.talk&.ended?
      end

      # Ask what sdd saw. An example that did not pass keeps its own outcome.
      def after_example(example)
        problems = running(example).talk.finish
        return if problems.empty? || example.exception || example.skipped?

        raise Failure, problems.join("\n"), example.metadata.values_at(:absolute_file_path, :line_number).join(":")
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

      def start(example)
        talk = Talk.new(test: example.id, specs: @paths, requirements: link_of(example)[1])
        Running.new(talk, Context.new(@suite.index, feature_of(example), talk))
      end

      # The index from `sdd export <specs>`, or from `document:` (an already exported document).
      def load_index(specs, root, document)
        document ? Index.from_json(document) : Index.load(Array(specs).map(&:to_s), root: root)
      end

      def configure_rspec
        ::RSpec.configure do |config|
          config.include Helpers
          config.backtrace_exclusion_patterns << /\A#{Regexp.escape(File.expand_path('..', __dir__))}/
          config.before(:suite) { Sdd::RSpec.before_suite }
          config.prepend_before(:example) { |example| Sdd::RSpec.before_example(example) }
          config.append_after(:example) { |example| Sdd::RSpec.after_example(example) }
        end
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
        refs = example.metadata[:spec]
        return [[], [], nil, []] if refs.nil?

        (@links && @links[example.id]) || @suite.link(refs)
      end

      def feature_of(example)
        link_of(example)[2] || example.metadata[:sdd_feature]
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
          Examples.run(example_case, Sdd::RSpec.running(::RSpec.current_example), location)
        end
        example.metadata[:full_description] = example_case.full_name
      end

      def run(example_case, running, location)
        example_case.body.call(running.context, running.talk)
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
        @run.map do |example|
          Coverage::Result.new(@covers.call(example), status_of(example), example.execution_result.pending_message,
                               example.metadata[:sdd_running]&.talk)
        end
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
