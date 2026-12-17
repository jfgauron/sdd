# frozen_string_literal: true

module Sdd
  # The tests start again in a process that sdd sees from its start: `rspec` alone does what
  # `sdd test` does.
  module Observe
    module_function

    # Does not return when it started the tests again. When it cannot, the tests tell why.
    def start
      return if [ENV.fetch("SDD_SESSION", ""), ENV.fetch("SDD_UNSEEN", "")].any? { |value| value != "" }

      $stdout.flush
      exec(ENV.fetch("SDD_BIN", "sdd"), "test", "--", RbConfig.ruby, $PROGRAM_NAME, *ARGV)
    rescue SystemCallError
      nil
    end
  end
end
