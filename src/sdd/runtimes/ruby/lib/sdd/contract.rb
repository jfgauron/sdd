# frozen_string_literal: true

require "json_schemer"

# Contracts: JSON Schema validation and the guard that enforces a contract.
module Sdd
  # Validate `instance` against a JSON Schema (draft 2020-12, formats included).
  def self.validate(schema, instance, what)
    problems = schema_problems(json_schemer(schema, what), instance)
    return true if problems.empty?

    raise Failure, "#{what} violates its schema:\n  - #{problems.sort.join("\n  - ")}"
  end

  def self.json_schemer(schema, what)
    JSONSchemer.schema(schema, meta_schema: "https://json-schema.org/draft/2020-12/schema", format: true)
  rescue StandardError => e
    raise Failure, "#{what}: invalid schema: #{e.message}"
  end

  def self.schema_problems(schemer, instance)
    schemer.validate(Json.jsonable(instance)).map do |error|
      path = error["data_pointer"].to_s.delete_prefix("/")
      "#{path.empty? ? '<root>' : path}: #{error['error']}"
    end
  end
  private_class_method :json_schemer, :schema_problems

  # Calls an implementation and enforces its contract. Get one with
  # `sdd_contract("name") { |input| ... }` in an example.
  #
  #   greet = sdd_contract("greet", directory: dir) { |input| Greeting.greet(input[:name], dir) }
  #   greet.call(name: "Ada")                    # validates input, output and errors
  #   greet.expect_error("ERR-001", name: " ")   # requires that error
  #
  # A block given to `call`/`expect_error` replaces the one given to `sdd_contract`.
  class ContractGuard
    NONE = Object.new.freeze
    private_constant :NONE

    attr_reader :name, :contract, :spec

    def initialize(spec, name, implementation = nil, talk:, directory: nil)
      @spec = spec
      @name = name
      @contract = Index.section(spec, "contracts")[name]
      raise Failure, "unknown contract `#{name}` in #{spec['feature']}" if @contract.nil?
      raise Failure, not_a_function unless @contract["mode"] == "call"

      @talk = talk
      @about = { contract: "#{spec['feature']}:#{name}",
                 options: directory ? { directory: File.absolute_path(directory) } : {} }
      @implementation = implementation
    end

    # Validate `input`, call the implementation with it, validate its output and return it.
    # An error it raises must be one the contract declares (it is re-raised).
    def call(input, &block)
      impl = implementation(block)
      begin
        result = Session.whole { run(impl, input) }
      rescue StandardError => e
        declared(e)
        raise
      end
      Sdd.validate(@contract["output"], result, "#{@name} output") unless @contract["output"].nil?
      result
    end

    # Validate `input`, call the implementation, and require it to fail with `error_id`.
    def expect_error(error_id, input, &block)
      expected = catalog_error(error_id)
      impl = implementation(block)
      begin
        Session.whole { run(impl, input) }
      rescue StandardError => e
        return expected_error(e, error_id, expected)
      end
      raise Failure, "expected #{error_id} (#{expected['code']}), but `#{@name}` succeeded"
    end

    private

    def implementation(block)
      impl = block || @implementation
      return impl unless impl.nil?

      raise ArgumentError, "give the implementation as a block (sdd_contract(\"#{@name}\") { |input| ... })"
    end

    def not_a_function
      "contract `#{@name}` is a #{@contract['kind']} interface, not a function: use sdd_interface(#{@name.inspect})"
    end

    # Call the implementation while sdd looks at what leaves the process.
    def run(impl, input)
      Sdd.validate(@contract["input"], input, "#{@name} input")
      @talk.used(@spec["feature"], @name)
      @talk.ask("begin", **@about)
      begin
        result = Session.feature { impl.call(input) }
        returned = true
        result
      ensure
        @talk.ask("end", **@about, failed: !returned)
      end
    end

    def catalog_error(error_id)
      error = Index.section(@spec, "errors")[error_id.to_s]
      raise Failure, "unknown error #{error_id}" if error.nil?

      error
    end

    # Require `error` (raised by the implementation) to be `error_id`.
    def expected_error(error, error_id, expected)
      id = declared(error)
      return true if id == error_id.to_s

      raise Failure,
            "expected #{error_id} (#{expected['code']}), got #{id} (#{Sdd.error_code_of(error)}): " \
            "#{error.class}: #{error.message}"
    end

    # The catalog ID of an error the implementation raised; fails unless the contract declares it.
    def declared(error)
      raise error if error.is_a?(Failure)

      code = Sdd.error_code_of(error)
      id = Index.error_id_for(@spec, code)
      raise Failure, not_in_catalog(error, code) if id.nil?
      return id if (@contract["raises"] || []).include?(id)

      raise Failure, "`#{@name}` raised #{id} (#{code}), which the contract does not declare in raises"
    end

    def not_in_catalog(error, code)
      "`#{@name}` raised #{error.class}: #{error.message} (code #{code.inspect}), " \
        "which is not in the spec's error catalog"
    end
  end
end
