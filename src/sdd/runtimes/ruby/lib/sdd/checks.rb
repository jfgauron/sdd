# frozen_string_literal: true

module Sdd
  # The checks behind the generated examples. Each raises Sdd::Failure on a violation.
  module Checks
    module_function

    def fail!(message)
      raise Failure, message
    end

    # Call `binding` with the row's inputs: as keywords if it declares keywords, else as
    # one Hash (symbol keys).
    def call_with_inputs(binding, inputs)
      args = inputs.transform_keys(&:to_sym)
      params = binding.respond_to?(:parameters) ? binding.parameters : []
      if params.any? { |type, _| %i[key keyreq keyrest].include?(type) }
        binding.call(**args)
      else
        binding.call(args)
      end
    end

    def check_rule_row(spec, rule_id, row_number, binding)
      RuleRowCheck.new(spec, rule_id, row_number).run(binding)
    end

    def check_state(name, machine_spec, source, binding)
      StateCheck.new(name, machine_spec, source, binding).run
    end

    LATENCY = [["p50", 50, "p50_ms"], ["p95", 95, "p95_ms"], ["p99", 99, "p99_ms"]].freeze

    def latency_budget?(budget)
      LATENCY.any? { |_, _, key| !budget[key].nil? }
    end

    def check_performance(name, budget, factory, runs)
      samples = timings(factory.call, runs)
      problems = LATENCY.filter_map do |label, pct, key|
        latency_problem(label, percentile(samples, pct), budget[key])
      end
      fail!("`#{name}` over #{runs} runs:\n  - #{problems.join("\n  - ")}") unless problems.empty?
    end

    # Sorted durations (ms) of `runs` calls, after a few warm-up calls.
    def timings(callable, runs)
      [runs, 3].min.times { callable.call }
      Array.new(runs) do
        start = Process.clock_gettime(Process::CLOCK_MONOTONIC)
        callable.call
        (Process.clock_gettime(Process::CLOCK_MONOTONIC) - start) * 1000.0
      end.sort
    end

    def percentile(samples, pct)
      samples[[(pct / 100.0 * samples.size).ceil - 1, 0].max]
    end

    def latency_problem(label, got, limit)
      return if limit.nil? || got <= limit

      format("%<label>s %<got>.2f ms exceeds the budget of %<limit>s ms",
             label: label, got: got, limit: number(limit))
    end

    def number(value)
      value.is_a?(Float) && value == value.floor ? value.to_i.to_s : value.to_s
    end

    # One decision-table row of a business rule.
    class RuleRowCheck
      def initialize(spec, rule_id, row_number)
        @spec = spec
        @rule = spec["rules"][rule_id]
        @row = @rule["decision_table"][row_number - 1]
        @inputs = @rule["inputs"].select { |name| @row.key?(name) }.to_h { |name| [name, @row[name]] }
        @case = "#{rule_id} row #{row_number} (#{shown_inputs})"
        @expected_error = @row["error"]
      end

      def run(binding)
        begin
          result = Checks.call_with_inputs(binding, @inputs)
        rescue Failure
          raise
        rescue StandardError => e
          return check_error(e)
        end
        check_result(result)
      end

      private

      def shown_inputs
        @inputs.map { |name, value| "#{name}=#{Json.show(value)}" }.join(", ")
      end

      def check_error(error)
        code = Sdd.error_code_of(error)
        Checks.fail!("#{@case}: raised #{error.class}: #{error.message}") if @expected_error.nil?
        return if Index.error_matches?(@spec, @expected_error, code)

        Checks.fail!("#{@case}: expected #{@expected_error} (#{@spec['errors'][@expected_error]['code']}), " \
                     "got error code #{code.inspect}")
      end

      def check_result(result)
        Checks.fail!("#{@case}: expected #{@expected_error}, but it returned #{Json.show(result)}") if @expected_error
        outputs = Json.jsonable(result)
        unless outputs.is_a?(Hash)
          Checks.fail!("#{@case}: the binding must return a Hash of outputs, got #{Json.show(result)}")
        end

        mismatches = @rule["outputs"].filter_map { |name| mismatch(name, outputs) if @row.key?(name) }
        Checks.fail!("#{@case}:\n  #{mismatches.join("\n  ")}") unless mismatches.empty?
      end

      def mismatch(name, outputs)
        want = @row[name]
        if !outputs.key?(name)
          "#{name}: expected #{Json.show(want)}, got nothing"
        elsif outputs[name] != want
          "#{name}: expected #{Json.show(want)}, got #{Json.show(outputs[name])}"
        end
      end
    end

    # Every transition from one state of a state machine.
    class StateCheck
      def initialize(name, machine_spec, source, binding)
        @name = name
        @transitions = machine_spec["transitions"]
        @source = source
        @machine = binding.is_a?(Class) ? binding.new : binding
      end

      def run
        state = @machine.state_of(@machine.start(@source)).to_s
        Checks.fail!("start(#{@source.inspect}) returned an entity in state #{state.inspect}") if state != @source

        allowed = @transitions[@source] || []
        problems = @transitions.keys.filter_map { |target| problem(target, allowed.include?(target)) }
        return if problems.empty?

        Checks.fail!("state machine `#{@name}` from `#{@source}`:\n  - #{problems.join("\n  - ")}")
      end

      private

      def problem(target, allowed)
        entity = @machine.start(@source)
        begin
          @machine.apply(entity, target)
        rescue StandardError => e
          return refused(target, allowed, entity, e)
        end
        accepted(target, allowed, entity)
      end

      def refused(target, allowed, entity, error)
        return "#{@source} -> #{target} is allowed but raised #{error.inspect}" if allowed

        state = @machine.state_of(entity).to_s
        "#{@source} -> #{target} was refused but the state became #{state.inspect}" if state != @source
      end

      def accepted(target, allowed, entity)
        return "#{@source} -> #{target} is forbidden but was accepted" unless allowed

        state = @machine.state_of(entity).to_s
        "#{@source} -> #{target} succeeded but the state is #{state.inspect}" if state != target
      end
    end

    # One cell of the authorization matrix: a contract called as a role.
    class AuthorizationCheck
      def initialize(spec, contract, role, talk)
        @spec = spec
        @contract = contract
        @role = role
        @talk = talk
        @allowed = spec["security"]["authz"][role].include?(contract)
        @denied = spec["security"]["denied_error"]
        @denial = @denied ? "#{@denied} (#{spec['errors'][@denied]['code']})" : "an error"
      end

      def run(binding, context)
        begin
          call(binding, context)
        rescue Failure
          raise
        rescue StandardError => e
          return check_refusal(e)
        end
        return if @allowed

        Checks.fail!("role `#{@role}` may not call `#{@contract}`, but the call succeeded (expected #{@denial})")
      end

      private

      def call(binding, context)
        result = binding.arity == 1 ? binding.call(@role) : binding.call(@role, context)
        raise result.exception if result.is_a?(Answer) && result.exception
      end

      def check_refusal(error)
        check_denial(error)
        Checks.fail!("role `#{@role}` may call `#{@contract}`, but was denied") if @allowed
        @talk.denied
        return if Session.unseen || @talk.used?(@spec["feature"], @contract)

        Checks.fail!("nobody saw what the refused call of `#{@contract}` did: the binding must use the contract " \
                     "through its ctx")
      end

      # Fail unless `error` is the spec's denial error (any error if it declares none).
      def check_denial(error)
        code = Sdd.error_code_of(error)
        return if @denied.nil? || Index.error_matches?(@spec, @denied, code)

        Checks.fail!("calling `#{@contract}` as `#{@role}` raised #{error.class}: #{error.message} " \
                     "(code #{code.inspect}), which is not a denial (expected #{@denial} or success)")
      end
    end
  end
end
