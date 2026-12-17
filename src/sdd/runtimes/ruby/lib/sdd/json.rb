# frozen_string_literal: true

require "json"
require "date"

module Sdd
  # Conversions between Ruby values and the JSON the specs speak.
  module Json
    module_function

    # Hashes, Structs, Data, Symbols, Times... as JSON-like data (string keys).
    def jsonable(value)
      case value
      when nil, true, false, Integer, Float, String then value
      when Symbol then value.to_s
      when Hash, Array, Set then jsonable_collection(value)
      when Time, Date then value.iso8601
      else jsonable_object(value)
      end
    end

    def jsonable_collection(value)
      return value.to_h { |k, v| [k.to_s, jsonable(v)] } if value.is_a?(Hash)

      value.map { |v| jsonable(v) }
    end

    # Other objects: through as_json or to_h if they have one, else as a string.
    def jsonable_object(value)
      if value.respond_to?(:as_json) then jsonable(value.as_json)
      elsif defined?(BigDecimal) && value.is_a?(BigDecimal) then value.to_f
      elsif value.respond_to?(:to_h) then jsonable(value.to_h)
      else value.to_s
      end
    end

    # A request to sdd.
    def line(value)
      JSON.generate(jsonable(value))
    rescue JSON::GeneratorError, EncodingError => e
      raise Failure, "cannot send the input to sdd: #{e.message}"
    end

    # A value as compact JSON (how values are shown in failure messages).
    def show(value)
      JSON.generate(jsonable(value))
    rescue StandardError
      value.inspect
    end
  end
end
