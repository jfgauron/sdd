# frozen_string_literal: true

# Ruby runtime for sdd specs.
#
# Specs are written in YAML and validated by the `sdd` CLI; this gem reads them (through
# `sdd export`) and turns them into RSpec examples. In spec/spec_helper.rb:
#
#   require "sdd/rspec"
#
#   Sdd::RSpec.setup(specs: ["spec"], strict: true)
#
#   # Bindings: how the examples generated from the spec call the code.
#   Sdd.rule("BR-001") { |total_cents:| { status: approve(total_cents) } }   # or raise the row's error
#   Sdd.state_machine("order", OrderLifecycle.new)   # start(state), apply(entity, target), state_of(entity)
#   Sdd.performance("place_order") { svc = setup; -> { svc.place_order(...) } }
#   Sdd.authorization("place_order") do |role, ctx|
#     ctx.interface("place_order").use(headers: { "X-Role": role }, body: { item: "tea" })
#   end
#
# Requirement tests are ordinary examples tagged with what they verify:
#
#   it "places an order", spec: "FR-001" do
#     sdd_interface("place_order").use(body: { item: "tea" }).expect(201)
#   end
#
#   it "writes a report", spec: "FR-002" do
#     report = sdd_contract("report", directory: dir) { |input| Report.write(input[:day], dir) }
#     report.call(day: "2026-01-31")
#   end
#
# `sdd test` runs them: it sees what leaves the program, and compares that with the
# side_effects of the requirement.
#
# Errors are matched to the spec's error catalog by code: an exception's `code` (e.g.
# "CART_EMPTY") must equal an error's `code` or ID ("ERR-001"). Register
# `Sdd.error_code { |exception| ... }` to read codes some other way.
module Sdd
  # A spec violation found by a guard, `sdd test` or a generated example.
  class Failure < StandardError; end

  # A problem with the configuration (unknown IDs, bindings for unknown items...).
  class ConfigurationError < StandardError; end

  BINDING_KINDS = %i[rule state_machine performance authorization].freeze

  class << self
    # Bind a business rule: called once per decision-table row with that row's inputs
    # (as keyword arguments if the block declares keywords, else as one Hash). Return a
    # Hash of outputs, or raise the error the row expects.
    def rule(id, callable = nil, &block)
      register(:rule, id, callable || block)
    end

    # Bind a state machine: an object (or class) with start(state), apply(entity, target)
    # (raise if the transition is refused) and state_of(entity). Every (from, to) pair is tried.
    def state_machine(name, machine)
      register(:state_machine, name, machine)
    end

    # Bind a performance budget: the block does the setup and returns the callable to time.
    def performance(contract, callable = nil, &block)
      register(:performance, contract, callable || block)
    end

    # Bind the authorization matrix for a contract: the block calls it as `role` with
    # otherwise valid inputs, through the Context that it gets (a refused call must have no
    # side effects). It raises if the call is refused, or returns the Answer of an interface.
    def authorization(contract, callable = nil, &block)
      register(:authorization, contract, callable || block)
    end

    # How to read an error code from an exception (default: its `code`).
    def error_code(&block)
      @error_code = block
    end

    def error_code_of(error)
      return error.code if error.is_a?(CatalogError)
      return @error_code.call(error) if @error_code

      error.respond_to?(:code) ? error.code : nil
    end

    def bindings
      @bindings ||= BINDING_KINDS.to_h { |kind| [kind, {}] }
    end

    def clear_bindings
      @bindings = nil
      @error_code = nil
    end

    private

    def register(kind, ref, binding)
      raise ArgumentError, "Sdd.#{kind}(#{ref.inspect}) needs a binding" if binding.nil?

      bindings[kind][ref.to_s] = binding
    end
  end
end

require_relative "sdd/json"
require_relative "sdd/index"
require_relative "sdd/session"
require_relative "sdd/cli"
require_relative "sdd/talk"
require_relative "sdd/contract"
require_relative "sdd/interface"
require_relative "sdd/context"
require_relative "sdd/checks"
require_relative "sdd/coverage"
require_relative "sdd/suite"
