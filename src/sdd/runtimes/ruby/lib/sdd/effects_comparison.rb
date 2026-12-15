# frozen_string_literal: true

module Sdd
  # Compares a recording (Sdd::Effects) with a requirement's declared side effects
  # (behind Effects.compare). Each method returns a list of problems, empty if they match.
  module EffectsComparison
    module_function

    def problems(expected, recorded)
      record_problems(expected, recorded) + cache_problems(expected, recorded)
    end

    def record_problems(expected, recorded)
      compare_db(expected["db"] || {}, recorded.db_changes) +
        compare_events(expected["events"] || [], recorded.events) +
        compare_calls(expected["external_calls"] || [], recorded.calls)
    end

    def cache_problems(expected, recorded)
      compare_keys("cache write", expected["cache_set"] || [], recorded.cache_writes) +
        compare_keys("cache invalidation", expected["cache_invalidated"] || [], recorded.cache_invalidations)
    end

    # Declared changes are {table => row delta or word}; recorded ones [table, change].
    def compare_db(declared, recorded)
      by_table = recorded.group_by(&:first).transform_values { |changes| changes.map(&:last) }
      problems = declared.filter_map { |table, want| table_problem(table, want, by_table.delete(table)) }
      problems + by_table.map { |table, got| "undeclared change to `#{table}`: #{got.join(', ')}" }
    end

    def table_problem(table, want, got)
      return "expected a change to `#{table}` (#{want}), none recorded" if got.nil?
      return unless want.is_a?(Integer)

      delta = got.grep(Integer).sum
      return if delta == want

      format("`%<table>s`: expected %<want>+d rows, recorded %<delta>+d", table: table, want: want, delta: delta)
    end

    # Declared events are {"name", "count"}; a nil count means "at least once".
    def compare_events(declared, recorded)
      emitted = recorded.tally
      problems = declared.filter_map do |event|
        name = event["name"]
        count_problem("event `#{name}`", event["count"], emitted.fetch(name, 0), "emitted")
      end
      names = declared.map { |event| event["name"] }
      problems + (recorded.uniq - names).sort.map { |name| "undeclared event `#{name}`" }
    end

    def compare_calls(declared, recorded)
      made = recorded.tally
      counts = declared.to_h { |c| [[c["service"], c["operation"]], c["count"]] }
      problems = counts.sort.filter_map do |(service, operation), count|
        count_problem("external call `#{service}.#{operation}`", count, made.fetch([service, operation], 0), "made")
      end
      problems + undeclared_calls(recorded, counts.keys)
    end

    def undeclared_calls(recorded, declared)
      (recorded.uniq - declared).sort.map do |service, operation|
        "undeclared external call `#{service}.#{operation}`"
      end
    end

    def count_problem(what, want, got, verb)
      if got.zero?
        "expected #{what}, not #{verb}"
      elsif !want.nil? && got != want
        "#{what}: expected #{want}, #{verb} #{got}"
      end
    end

    # Declared cache keys may contain placeholders ("cart:{customer_id}").
    def compare_keys(label, declared, recorded)
      patterns = declared.map { |key| [key_pattern(key), key] }
      missing_keys(label, patterns, recorded) + undeclared_keys(label, patterns, recorded)
    end

    def missing_keys(label, patterns, recorded)
      missing = patterns.reject { |pattern, _| recorded.any? { |got| pattern.match?(got) } }
      missing.map { |_, key| "expected #{label} `#{key}`, none recorded" }
    end

    def undeclared_keys(label, patterns, recorded)
      undeclared = recorded.reject { |got| patterns.any? { |pattern, _| pattern.match?(got) } }
      undeclared.map { |key| "undeclared #{label} `#{key}`" }
    end

    # "cart:{customer_id}" matches "cart:42".
    def key_pattern(key)
      parts = key.split(/\{[^{}]+\}/, -1).map { |part| Regexp.escape(part) }
      /\A#{parts.join('.+?')}\z/
    end
  end
end
