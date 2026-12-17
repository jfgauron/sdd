# frozen_string_literal: true

module Sdd
  # What a test uses: guards of contracts, and the services of tests/wiring.yaml. Examples have
  # `sdd_contract`, `sdd_interface` and `sdd_service`; an authorization binding gets a Context.
  class Context
    # `feature` is the index of the spec that the test belongs to, or nil.
    def initialize(index, feature, talk)
      @index = index
      @feature = feature
      @talk = talk
    end

    # A guard enforcing contract `name` ("greet" or "feature:greet"); the block is the
    # implementation, called with the input. `directory` is where it works: its files are
    # compared with the spec by their names there (default: a new directory of sdd).
    def contract(name, directory: nil, &implementation)
      spec, id = find(name)
      ContractGuard.new(spec, id, implementation, talk: @talk, directory: directory)
    end

    # A guard that uses a command, a server, an event or a file as its user does. Options:
    # `base_url:`, `directory:`, `environment:` and `timeout:`. The block takes in what the
    # feature reads (see InterfaceGuard).
    def interface(name, **options, &)
      spec, id = find(name)
      InterfaceGuard.new(spec, id, talk: @talk, options: options, &)
    end

    # A service of tests/wiring.yaml.
    def service(name)
      Service.new(name.to_s, @talk)
    end

    private

    # [spec Hash, contract name]
    def find(name)
      spec_i, id = @index.resolve_in(name, "contracts", @feature)
      [@index.spec(spec_i), id]
    rescue KeyError => e
      raise Failure, e.message
    end
  end

  # A service of tests/wiring.yaml. What a test does there is its setup, not a side effect.
  class Service
    def initialize(name, talk)
      @name = name
      @talk = talk
    end

    # Where the test can prepare or read it.
    def address
      @talk.ask("service", service: @name)["address"]
    end

    # What a fake answers in this test: `answer("charge", status: 402)`. With several, each
    # request gets the next one; the last one is for all that follow.
    def answer(operation, *answers)
      @talk.ask("service", service: @name, operation: operation, answers: answers)
      nil
    end

    # What arrived in this test: a call has "operation", "request" and "body"; an event has
    # "event" and "body".
    def received
      @talk.ask("service", service: @name, received: true)["received"]
    end
  end
end
