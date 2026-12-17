# frozen_string_literal: true

require "json"
require "open3"

module Sdd
  IR_VERSION = 4

  # Lookups in one exported spec Hash (available as class methods of Sdd::Index).
  module SpecLookup
    def section(spec, name)
      spec[name] || {}
    end

    def ids(spec)
      %w[requirements contracts rules states errors].flat_map { |s| section(spec, s).keys }
    end

    # Coverage kind of an item a test can be linked to (nil for contracts and errors).
    def coverage_kind(spec, id)
      if section(spec, "requirements").key?(id) then "requirement"
      elsif section(spec, "rules").key?(id) then "rule"
      elsif section(spec, "states").key?(id) then "state"
      end
    end

    # Every item of `spec` that needs a passing test: [feature, kind, name].
    def coverage_keys_of(spec)
      items = { "requirement" => section(spec, "requirements").keys, "outcome" => outcomes(spec),
                "rule" => section(spec, "rules").keys, "state" => section(spec, "states").keys,
                "performance" => section(spec, "performance").keys, "authorization" => role_contracts(spec) }
      items.flat_map { |kind, names| names.map { |name| [spec["feature"], kind, name] } }
    end

    # "contract.outcome" of each outcome that tests must see.
    def outcomes(spec)
      section(spec, "contracts").flat_map { |name, contract| contract["outcomes"].map { |o| "#{name}.#{o}" } }
    end

    # The contracts that the authorization matrix applies to.
    def role_contracts(spec)
      authz?(spec) ? section(spec, "contracts").select { |_, contract| contract["roles"] }.keys : []
    end

    def authz?(spec)
      !(spec.dig("security", "authz") || {}).empty?
    end

    # The catalog ID for an error code ("CART_EMPTY") or an ID ("ERR-001").
    def error_id_for(spec, code)
      return nil if code.nil?

      code = code.to_s
      section(spec, "errors").find { |id, error| error["code"] == code || id == code }&.first
    end

    def error_matches?(spec, error_id, code)
      error = section(spec, "errors")[error_id]
      !error.nil? && !code.nil? && [error["code"], error_id].include?(code.to_s)
    end
  end

  # The specs exported by `sdd export`, with ID lookup across them.
  class Index
    extend SpecLookup

    SECTIONS = %w[requirements contracts rules states performance].freeze

    # Run `sdd export <paths>` in `root` (SDD_BIN overrides the executable).
    def self.load(paths, root: Dir.pwd)
      bin = ENV.fetch("SDD_BIN", "sdd")
      out, err, status = export(bin, paths, root)
      raise ConfigurationError, "`#{bin} export #{paths.join(' ')}` failed:\n#{err.strip}" unless status.success?

      from_json(out, what: "`#{bin} export` output")
    end

    def self.export(bin, paths, root)
      Open3.capture3(bin, "export", *paths, chdir: root)
    rescue SystemCallError => e
      raise ConfigurationError,
            "cannot run `#{bin} export`: #{e.message}. Install the sdd CLI " \
            "(pip install ./vendor/sdd) or set SDD_BIN."
    end
    private_class_method :export

    def self.from_json(text, what: "spec document")
      begin
        ir = JSON.parse(text)
      rescue JSON::ParserError => e
        raise ConfigurationError, "cannot read #{what}: #{e.message}"
      end
      check_version(ir["sdd_ir"])
      new(ir.fetch("specs").map { |entry| [entry["source"], entry["spec"]] })
    end

    def self.check_version(version)
      return if version == IR_VERSION

      raise ConfigurationError,
            "spec document version #{version.inspect} is not supported (expected " \
            "#{IR_VERSION}); use the sdd CLI that matches this gem"
    end
    private_class_method :check_version

    # [[source, spec Hash]]
    attr_reader :entries

    def initialize(entries)
      @entries = entries
    end

    def specs
      @entries.map(&:last)
    end

    def spec(index)
      @entries[index][1]
    end

    def feature_spec(feature)
      specs.find { |s| s["feature"] == feature }
    end

    # "FR-001" (unique across specs) or "feature:FR-001" -> [spec index, id].
    def resolve(reference)
      reference = reference.to_s
      return resolve_qualified(reference) if reference.include?(":")

      matches = specs.each_index.select { |i| Index.ids(specs[i]).include?(reference) }
      case matches.size
      when 0 then raise KeyError, "unknown spec item '#{reference}'"
      when 1 then [matches.first, reference]
      else raise KeyError, "'#{reference}' is ambiguous; write it as 'feature:#{reference}'"
      end
    end

    # Resolve and require the item to be in `section`. `prefer` breaks ties toward a spec.
    def resolve_in(reference, section, prefer = nil)
      reference = reference.to_s
      if prefer && !reference.include?(":") && Index.section(spec(prefer), section).key?(reference)
        return [prefer, reference]
      end

      i, id = resolve(reference)
      raise KeyError, "'#{reference}' is not in #{section}" unless Index.section(spec(i), section).key?(id)

      [i, id]
    end

    # Every spec item that needs a passing test: [feature, kind, name].
    def coverage_keys
      specs.flat_map { |s| Index.coverage_keys_of(s) }
    end

    def authz?(spec)
      Index.authz?(spec)
    end

    def label(key)
      feature, kind, name = key
      s = feature_spec(feature)
      case kind
      when "requirement" then "#{name} #{s['requirements'][name]['title']}"
      when "outcome" then "outcome #{name.partition('.').last} of `#{name.partition('.').first}`"
      when "rule" then "#{name} #{s['rules'][name]['title']}"
      when "state" then "state machine `#{name}`"
      when "authorization" then "authorization for `#{name}`"
      else "performance budget `#{name}`"
      end
    end

    # The requirement of a coverage key ({} for other items).
    def requirement_of(key)
      feature, kind, name = key
      kind == "requirement" ? feature_spec(feature)["requirements"][name] : {}
    end

    private

    # "feature:FR-001" -> [spec index, id].
    def resolve_qualified(reference)
      feature, id = reference.split(":", 2)
      i = specs.index { |s| s["feature"] == feature && Index.ids(s).include?(id) }
      raise KeyError, "unknown spec item '#{reference}'" if i.nil?

      [i, id]
    end
  end
end
