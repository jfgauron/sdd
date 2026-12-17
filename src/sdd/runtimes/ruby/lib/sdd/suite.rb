# frozen_string_literal: true

module Sdd
  # The test-framework-independent part of a run: the examples generated from the specs,
  # binding and reference checks, and spec coverage. Sdd::RSpec turns it into examples.
  class Suite
    # One generated example. `body` gets the Context and the Talk of the example, and raises
    # Sdd::Failure on a violation; `skip_reason` returns why it cannot run (no binding), or nil.
    Case = Struct.new(:feature, :name, :covers, :body, :skip_reason, keyword_init: true) do
      def full_name
        "#{feature}::#{name}"
      end
    end

    SECTIONS = { rule: "rules", state_machine: "states", performance: "performance",
                 authorization: "contracts" }.freeze
    COVERAGE_KIND = { rule: "rule", state_machine: "state", performance: "performance",
                      authorization: "authorization" }.freeze
    REPORT_TITLE = "----------------------------- sdd spec coverage -----------------------------"

    attr_reader :index, :strict, :perf_runs

    def initialize(index, strict: false, perf_runs: 30)
      @index = index
      @strict = strict
      @perf_runs = [perf_runs.to_i, 1].max
    end

    def self.missing_binding(kind, name)
      call = kind == :state_machine ? "(#{name.inspect}, ...)" : "(#{name.inspect}) { ... }"
      "no binding: register one with Sdd.#{kind}#{call}"
    end

    # The binding registered for item `name` of spec `spec_i`, or nil.
    def binding(kind, spec_i, name)
      Sdd.bindings[kind].each do |ref, binding|
        resolved = begin
          @index.resolve_in(ref, SECTIONS[kind])
        rescue KeyError
          next
        end
        return binding if resolved == [spec_i, name]
      end
      nil
    end

    # Problems with the registered bindings (bindings for unknown items).
    def binding_problems
      Sdd.bindings.flat_map do |kind, registry|
        registry.keys.filter_map do |ref|
          @index.resolve_in(ref, SECTIONS[kind])
          nil
        rescue KeyError => e
          "Sdd.#{kind}(#{ref.inspect}): #{e.message}"
        end
      end
    end

    # Resolve the spec items an example is linked to: [coverage keys, requirement refs,
    # spec index, problems].
    def link(refs)
      resolved, problems = resolve_all(Array(refs))
      keys = resolved.filter_map { |spec_i, id| coverage_key(spec_i, id) }
      requirements = keys.filter_map { |feature, kind, id| "#{feature}:#{id}" if kind == "requirement" }
      [keys, requirements, resolved.last&.first, problems]
    end

    # Every generated example, grouped by feature (in spec order).
    def cases
      @index.specs.each_index.flat_map { |spec_i| CaseBuilder.new(self, spec_i).cases }
    end

    # Coverage from example results: `results` is a list of Coverage::Result. Returns [[key, label, status, detail]].
    def coverage(results)
      Coverage.lines(@index, results)
    end

    # The coverage report printed after the run.
    def report(coverage, strict_failed:, not_enforced:)
      lines = @index.specs.flat_map { |spec| Coverage.feature_lines(spec["feature"], coverage) }
      ["", REPORT_TITLE, *lines, Coverage.strict_note(strict_failed, not_enforced)].compact.join("\n")
    end

    private

    # [[spec index, id]] of the references that resolve, and the problems with the others.
    def resolve_all(refs)
      resolved = []
      problems = []
      refs.each do |ref|
        resolved << @index.resolve(ref)
      rescue KeyError => e
        problems << e.message
      end
      [resolved, problems]
    end

    # [feature, kind, id] for an item a test can cover, nil for contracts and errors.
    def coverage_key(spec_i, id)
      spec = @index.spec(spec_i)
      kind = Index.coverage_kind(spec, id)
      [spec["feature"], kind, id] if kind
    end
  end

  # The examples generated from one spec (Suite#cases).
  class CaseBuilder
    def initialize(suite, spec_i)
      @suite = suite
      @spec_i = spec_i
      @spec = suite.index.spec(spec_i)
    end

    def cases
      rule_cases + state_cases + performance_cases + authorization_cases
    end

    private

    def make_case(kind, item, name, &body)
      feature = @spec["feature"]
      Suite::Case.new(
        feature: feature, name: name, covers: [[feature, Suite::COVERAGE_KIND[kind], item]],
        body: ->(context, talk) { body.call(@suite.binding(kind, @spec_i, item), context, talk) },
        skip_reason: -> { @suite.binding(kind, @spec_i, item) ? nil : Suite.missing_binding(kind, item) }
      )
    end

    def rule_cases
      Index.section(@spec, "rules").flat_map do |rule_id, rule|
        (1..rule["decision_table"].size).map do |row|
          make_case(:rule, rule_id, "#{rule_id}[#{row}]") do |binding|
            Checks.check_rule_row(@spec, rule_id, row, binding)
          end
        end
      end
    end

    def state_cases
      Index.section(@spec, "states").flat_map do |machine, machine_spec|
        machine_spec["transitions"].keys.map do |source|
          make_case(:state_machine, machine, "#{machine}[#{source}]") do |binding|
            Checks.check_state(machine, machine_spec, source, binding)
          end
        end
      end
    end

    def performance_cases
      Index.section(@spec, "performance").map do |contract, budget|
        c = make_case(:performance, contract, "#{contract}[performance]") do |binding|
          Checks.check_performance(contract, budget, binding, @suite.perf_runs)
        end
        unless Checks.latency_budget?(budget)
          c.skip_reason = -> { "throughput budgets need a load test; only latency is checked here" }
        end
        c
      end
    end

    def authorization_cases
      Index.role_contracts(@spec).flat_map do |contract|
        @spec["security"]["authz"].keys.map do |role|
          make_case(:authorization, contract, "#{contract}[as-#{role}]") do |binding, context, talk|
            Checks::AuthorizationCheck.new(@spec, contract, role, talk).run(binding, context)
          end
        end
      end
    end
  end
end
