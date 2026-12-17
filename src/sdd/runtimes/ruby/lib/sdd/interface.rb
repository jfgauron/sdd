# frozen_string_literal: true

# Interfaces: uses a command, a server, a message or a file the way its user does.
# sdd does the work, so that every language uses interfaces in the same way.
module Sdd
  # What the code of the feature takes in: `path` for a file, `payload` and `headers` for
  # an event (parsed JSON: String keys).
  Delivery = Struct.new(:path, :payload, :headers)

  # An error of the catalog that an interface answered with.
  class CatalogError < StandardError
    attr_reader :code

    def initialize(code)
      super
      @code = code
    end
  end

  # What an interface answered. Check it with `expect`.
  class Answer
    attr_reader :name

    # `outcome` is an exit code, a status, "data", "accepted"... `error` is the catalog ID, or
    # nil. `observation` is a Hash of what came back: "stdout", "body", "response"...
    attr_reader :outcome, :error, :observation

    def initialize(name, errors, told, talk)
      @name = name
      @errors = errors
      @outcome, @error, @observation = told.values_at("outcome", "error", "observation")
      @talk = talk
    end

    # Require an outcome (409, "NOT_FOUND") or an error of the catalog ("ERR-002").
    def expect(wanted)
      @talk.checked(self)
      got = @errors.key?(wanted.to_s) ? @error : @outcome
      return self if got == wanted.to_s

      shown = @error ? "#{@outcome} (#{@error})" : @outcome
      raise Failure, "`#{@name}`: expected #{wanted}, got outcome #{shown}: #{Json.show(@observation)}"
    end

    # The error of the catalog to raise from a binding, or nil.
    def exception
      CatalogError.new(@errors[@error]["code"]) if @error
    end
  end

  # Uses an interface and enforces its contract. Get one with `sdd_interface("name")` in an
  # example, or with `Sdd.context.interface("name")` in a binding. Use it, then check the answer:
  #
  #   init = sdd_interface("init", directory: dir)
  #   init.use("--language": "ruby").expect(0).observation["stdout"]
  #   init.use("--language": "x").expect("ERR-001")
  #
  # For what the feature reads (a consumed event or a file), the block takes in the Delivery;
  # an error that it raises is the outcome "rejected".
  class InterfaceGuard
    # Where the interface is. `environment` is added to the environment of a command (nil
    # removes a variable); `timeout` is in seconds.
    Options = Struct.new(:base_url, :directory, :environment, :timeout, keyword_init: true)

    attr_reader :name, :contract, :spec

    def initialize(spec, name, talk:, options: {}, &receiver)
      @spec = spec
      @name = name
      @contract = Index.section(spec, "contracts")[name]
      if @contract["mode"] == "call"
        raise Failure, "contract `#{name}` is a function: use sdd_contract(#{name.inspect})"
      end

      @talk = talk
      @options = Options.new(**options).to_h.compact
      @options[:directory] = File.absolute_path(@options[:directory]) if @options[:directory]
      @receiver = receiver
    end

    # Use the interface once. An outcome that the contract does not declare, or one that is
    # not as declared, fails the test.
    def use(input = {})
      told = deliver? ? deliver(input) : exchange(input)
      @talk.used(@spec["feature"], @name, told["outcome"])
      @talk.answered(Answer.new(@name, Index.section(@spec, "errors"), told, @talk))
    end

    private

    def deliver?
      @contract["mode"] == "deliver"
    end

    def exchange(input)
      return ask("exchange", input: input) if @receiver.nil?

      wrong "`#{@name}` is a #{@contract['kind']} interface: sdd uses the real one, not a function"
    end

    def deliver(input)
      if @receiver.nil?
        wrong "`#{@name}`: give the code that reads the #{@contract['kind']} as a block " \
              "(sdd_interface(#{@name.inspect}) { |delivery| ... })"
      end

      Session.whole do
        prepared = ask("prepare", input: input)
        ask("judge", refused: prepared["refused"], **receive(prepared["given"]))
      end
    end

    # The error the feature gave, if any (without an error, the outcome is "accepted").
    def receive(given)
      error = nil
      Session.feature { @receiver.call(Delivery.new(*given.values_at("path", "payload", "headers"))) }
      error = {}
    rescue StandardError => e
      message = "#{e.class}: #{e.message}"
      error = { error: Sdd.error_code_of(e) || message, message: message }
    ensure
      ask("end", failed: true) if error.nil? # for example, a failed `expect` of RSpec
    end

    def ask(step, **request)
      @talk.ask(step, contract: "#{@spec['feature']}:#{@name}", options: @options, **request)
    end

    # A wrong use fails the test, also if the test rescues the error.
    def wrong(message)
      @talk.problem(message)
      raise Failure, message
    end
  end
end
