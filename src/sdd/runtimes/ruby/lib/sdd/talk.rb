# frozen_string_literal: true

module Sdd
  # What one test says to the session, and what sdd told about it.
  class Talk
    # The contracts that the test used: [feature, contract, outcome or nil].
    attr_reader :uses
    # What the test proved ("feature:FR-001"), and why it did not prove others.
    attr_reader :proven, :unproven

    # `specs` are absolute paths; `requirements` are those that the test shows.
    def initialize(test:, specs:, requirements:)
      @about = { test: test, specs: specs, requirements: requirements }
      @lock = Mutex.new
      @uses = Set.new
      @proven = []
      @unproven = {}
      @problems = []
      @unchecked = []
      @asked = @denied = @ended = false
    end

    # Send one request. Without a session, interfaces work, and nobody sees side effects.
    def ask(step, **request)
      raise Failure, "a contract or a service was used after the end of the test" if @ended
      return ask_alone(step, request) if Session.unseen

      @asked = true
      request[:environ] = environ if %w[exchange prepare].include?(step)
      Session.ask({ do: step, **@about, **request })
    rescue Failure => e
      problem(e.message)
      raise
    end

    # The test ended: ask what it proved, and give its problems.
    def finish
      found = finished
      @proven = found["proven"] || []
      @unproven = found["unproven"] || {}
      @lock.synchronize { [*found["problems"], *@problems, *unchecked] }.uniq
    ensure
      @ended = true
    end

    def ended?
      @ended
    end

    # A problem fails the test, also if the test rescues the error.
    def problem(message)
      @lock.synchronize { @problems << message }
    end

    def used(feature, contract, outcome = nil)
      @lock.synchronize { @uses << [feature, contract, outcome] }
    end

    def used?(feature, contract)
      @uses.any? { |used_in, used, _| [used_in, used] == [feature, contract] }
    end

    # The test is of a role that was refused.
    def denied
      @denied = true
    end

    def answered(answer)
      @lock.synchronize { @unchecked << answer }
      answer
    end

    def checked(answer)
      @lock.synchronize { @unchecked.delete(answer) }
    end

    private

    def ask_alone(step, request)
      case step
      when "begin", "end" then {}
      when "service" then raise Failure, "a test uses the service `#{request[:service]}`: #{Session.unseen}"
      else Cli.exchange({ step: step, **request }, @about[:specs])
      end
    end

    def finished
      @asked ? ask("finish", denied: @denied) : {}
    rescue Failure
      {} # it is in the problems now
    end

    def unchecked
      return [] if @about[:requirements].empty?

      @unchecked.map do |answer|
        "`#{answer.name}` was used, but its outcome was never checked: add .expect(...)"
      end
    end

    def environ
      ENV.to_h.transform_values { |value| value.dup.force_encoding(Encoding::UTF_8).scrub }
    end
  end
end
