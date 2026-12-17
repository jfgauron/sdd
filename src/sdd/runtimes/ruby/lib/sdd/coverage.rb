# frozen_string_literal: true

module Sdd
  # Coverage statuses and the report lines (behind Suite#coverage and Suite#report).
  module Coverage
    # What an example gives: the coverage keys it is linked to, its status (:passed, :failed or
    # :skipped), why it was skipped, and its Talk (or nil).
    Result = Struct.new(:keys, :status, :reason, :talk) do
      def covers?(key)
        keys.include?(key) || (status == :passed && saw?(key))
      end

      def saw?(key)
        (talk&.uses || []).any? do |feature, contract, outcome|
          outcome && key == [feature, "outcome", "#{contract}.#{outcome}"]
        end
      end
    end

    module_function

    # [[key, label, status, detail]] of each spec item (see Suite#coverage).
    def lines(index, results)
      index.coverage_keys.map do |key|
        mine = results.select { |result| result.covers?(key) }
        [key, index.label(key), *status(index, key, mine)]
      end
    end

    # [status, detail] of a coverage key from the results of the examples covering it.
    def status(index, key, results)
      failed = results.count { |result| result.status == :failed }
      passing = results.select { |result| result.status == :passed }
      if failed.positive? then ["failed", "#{failed} failing test(s)"]
      elsif !passing.empty? then passed(index, key, passing, results.size)
      elsif !results.empty? then ["skipped", skip_reason(results)]
      else ["missing", hint(key)]
      end
    end

    def passed(index, key, passing, count)
      problem = unproven(index, key, passing)
      problem ? ["unproven", problem] : ["passed", "#{count} test(s)"]
    end

    # Why the passing examples of a requirement do not prove it, or nil: they did not use its
    # contract, or nobody knows that the declared side effects are the real ones.
    def unproven(index, key, passing)
      requirement = index.requirement_of(key)
      contract = requirement["contract"]
      talks = passing.filter_map(&:talk)
      if contract && talks.none? { |talk| talk.used?(key[0], contract) }
        return "no passing test of it used `#{contract}` through sdd"
      end

      why = unseen("#{key[0]}:#{key[2]}", talks) unless requirement["side_effects"].nil?
      why && "its side effects are not proven: #{why}"
    end

    # Why no test proved the side effects of `requirement` ("feature:FR-001"), or nil.
    def unseen(requirement, talks)
      return if talks.any? { |talk| talk.proven.include?(requirement) }

      Session.unseen || talks.filter_map { |talk| talk.unproven[requirement] }.first ||
        "no passing test of it used a contract"
    end

    def skip_reason(results)
      results.filter_map(&:reason).first || "all tests skipped"
    end

    def hint(key)
      _, kind, name = key
      return "no example tagged spec: #{name.inspect}" if kind == "requirement"
      return "no passing test saw it" if kind == "outcome"

      Suite.missing_binding(Suite::COVERAGE_KIND.key(kind), name)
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
end
