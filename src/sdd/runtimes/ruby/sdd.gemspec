# frozen_string_literal: true

Gem::Specification.new do |s|
  s.name = "sdd"
  s.version = "0.1.0"
  s.summary = "Ruby runtime for sdd specs: generated RSpec examples, effects recorder, " \
              "contract guard, coverage."
  s.authors = ["Jean-Frederic Gauron"]
  s.license = "MIT-0"
  s.files = Dir.chdir(__dir__) { Dir["lib/**/*.rb"] }
  s.require_paths = ["lib"]
  s.required_ruby_version = ">= 3.3"
  s.add_dependency "json_schemer", "~> 2.3"
  s.add_dependency "rspec-core", "~> 3.13"
  s.metadata["rubygems_mfa_required"] = "true"
end
