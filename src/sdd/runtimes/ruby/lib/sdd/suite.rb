# frozen_string_literal: true

module Sdd
  # The test-framework-independent part of a run: the examples generated from the specs,
  # binding and reference checks, and spec coverage. Sdd::RSpec turns it into examples.
  class Suite
    # One generated example. `body` raises Sdd::Failure on a violation; `skip_reason`
    # returns why it cannot run (no binding), or nil.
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

    def self.hint(key)
      _, kind, name = key
      return "no example tagged spec: #{name.inspect}" if kind == "requirement"

      missing_binding(COVERAGE_KIND.key(kind), name)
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

    # "FR-001" -> [id, side_effects] for Effects#verify.
    def requirement_resolver
      lambda do |ref|
        spec_i, id = @index.resolve_in(ref, "requirements")
        [id, @index.spec(spec_i)["requirements"][id]["side_effects"]]
      rescue KeyError => e
        raise Failure, e.message
      end
    end

    # A contract guard for `name` ("greet" or "feature:greet"), preferring spec `prefer`.
    def contract(name, prefer = nil, implementation = nil)
      spec_i, id = @index.resolve_in(name, "contracts", prefer)
      ContractGuard.new(@index.spec(spec_i), id, implementation)
    rescue KeyError => e
      raise Failure, e.message
    end

    # Every generated example, grouped by feature (in spec order).
    def cases
      @index.specs.each_index.flat_map { |spec_i| CaseBuilder.new(self, spec_i).cases }
    end

    # Coverage from example results: `results` is [[coverage keys, status, skip reason]],
    # status :passed | :failed | :skipped. Returns [[key, label, status, detail]].
    def coverage(results)
      @index.coverage_keys.map do |key|
        status, detail = Coverage.status(key, results.select { |keys, _, _| keys.include?(key) })
        [key, @index.label(key), status, detail]
      end
    end

    # The coverage report printed after the run.
    def report(coverage, strict_failed:, not_enforced:)
      lines = @index.specs.flat_map { |spec| Coverage.feature_lines(spec["feature"], coverage) }
      ["", REPORT_TITLE, *lines, Coverage.strict_note(strict_failed, not_enforced)].compact.join("\n")
    end

    # Coverage statuses and the report lines (behind Suite#coverage and Suite#report).
    module Coverage
      module_function

      # [status, detail] of a coverage key from the results of the examples covering it.
      def status(key, results)
        statuses = results.map { |_, status, _| status }
        failed = statuses.count(:failed)
        if failed.positive? then ["failed", "#{failed} failing test(s)"]
        elsif statuses.include?(:passed) then ["passed", "#{statuses.size} test(s)"]
        elsif !results.empty? then ["skipped", skip_reason(results)]
        else ["missing", Suite.hint(key)]
        end
      end

      def skip_reason(results)
        results.map { |_, _, reason| reason }.compact.first || "all tests skipped"
      end

      # The report lines of one feature.
      def feature_lines(feature, coverage)
        mine = coverage.select { |key, _, _, _| key[0] == feature }
        uncovered = mine.reject { |_, _, status, _| status == "passed" }
        ["#{feature}: #{mine.size - uncovered.size}/#{mine.size} spec items covered"] +
          uncovered.map do |_, label, status, detail|
            format("  %<status>-8s %<label>s  (%<detail>s)", status: status, label: label, detail: detail)
          end
      end

      def strict_note(strict_failed, not_enforced)
        if strict_failed then "strict: some spec items are not covered by a passing test"
        elsif not_enforced then "strict not enforced: examples were filtered"
        end
      end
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
        body: -> { body.call(@suite.binding(kind, @spec_i, item)) },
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
      return [] unless Index.authz?(@spec)

      Index.section(@spec, "contracts").keys.flat_map do |contract|
        @spec["security"]["authz"].keys.map do |role|
          make_case(:authorization, contract, "#{contract}[as-#{role}]") do |binding|
            Checks.check_authorization(@spec, contract, role, binding)
          end
        end
      end
    end
  end
end
