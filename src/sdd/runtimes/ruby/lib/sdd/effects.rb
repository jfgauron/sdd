# frozen_string_literal: true

module Sdd
  # Records a test's side effects so they can be checked against the spec.
  #
  # Your test doubles report what they do: a fake repository calls
  # `effects.db("orders", 1)`, a fake event bus `effects.event("OrderPlaced")`. `verify`
  # then requires the recording to match the requirement's `side_effects` exactly:
  # everything declared happened (as many times as declared), and nothing undeclared
  # happened. A requirement example that calls neither `verify` nor `assert_none` is
  # verified automatically when it ends.
  class Effects
    attr_reader :db_changes, :events, :calls, :cache_writes, :cache_invalidations

    AUTO_VERIFIED = "checked after the test, which did not call verify or assert_none"
    NO_REQUIREMENT = "verify needs a requirement: tag the example with exactly one requirement " \
                     '(spec: "FR-001"), or call verify("FR-001")'

    # `resolver.call("FR-001")` -> [requirement id, side_effects Hash or nil].
    def initialize(resolver: nil, default: nil)
      @resolver = resolver
      @default = default
      @verified = false
      clear
    end

    # A change to a table/collection: a row delta (1, -1) or a word ("updated").
    def db(table, change = 1)
      @db_changes << [table.to_s, change.is_a?(Symbol) ? change.to_s : change]
      self
    end

    def event(name)
      @events << name.to_s
      self
    end

    def call(service, operation)
      @calls << [service.to_s, operation.to_s]
      self
    end

    def cache_set(key)
      @cache_writes << key.to_s
      self
    end

    def cache_invalidated(key)
      @cache_invalidations << key.to_s
      self
    end

    # Whether `verify` or `assert_none` was called (`clear` does not reset it).
    def verified?
      @verified
    end

    # Forget everything recorded so far (call it after a test's setup).
    def clear
      @db_changes = []
      @events = []
      @calls = []
      @cache_writes = []
      @cache_invalidations = []
      self
    end

    def empty?
      [@db_changes, @events, @calls, @cache_writes, @cache_invalidations].all?(&:empty?)
    end

    # Fail if anything at all was recorded.
    def assert_none
      @verified = true
      problems = Effects.compare({}, self)
      return true if problems.empty?

      raise Failure, "expected no side effects:\n  - #{problems.join("\n  - ")}"
    end

    # Check the recording against a requirement's side_effects (default: the single
    # requirement the example is tagged with).
    def verify(requirement = nil)
      @verified = true
      id, expected = declared_effects(requirement || @default)
      Effects.check(id, expected, self)
    end

    # After a passing requirement example that called neither `verify` nor `assert_none`:
    # check the recording against each `[id, side_effects]` that declares side effects, in
    # order. `why` replaces the note in the failure message.
    def self.auto_verify(effects, requirements, why = AUTO_VERIFIED)
      return if effects.verified?

      requirements.each do |id, expected|
        check(id, expected, effects, " (#{why})") unless expected.nil?
      end
      nil
    end

    # Fail unless the recording matches requirement `id`'s side effects.
    def self.check(id, expected, effects, note = "")
      problems = compare(expected, effects)
      return true if problems.empty?

      raise Failure, "side effects do not match #{id}#{note}:\n  - #{problems.join("\n  - ")}"
    end

    # "cart:{customer_id}" matches "cart:42".
    def self.key_pattern(key)
      EffectsComparison.key_pattern(key)
    end

    # Problems found comparing a recording with declared side effects (empty if they match).
    # `expected` is a requirement's side_effects Hash (as exported).
    def self.compare(expected, recorded)
      EffectsComparison.problems(expected || {}, recorded)
    end

    private

    # [requirement id, side_effects] of `ref` (verify's argument or the example's tag).
    def declared_effects(ref)
      raise Failure, NO_REQUIREMENT if ref.nil?
      raise Failure, "this Effects is not attached to a spec; use sdd_effects in spec examples" if @resolver.nil?

      id, expected = @resolver.call(ref.to_s)
      return [id, expected] unless expected.nil?

      raise Failure, "#{id} does not specify side effects. Add side_effects to the spec " \
                     "(use {} if there must be none)."
    end
  end
end
