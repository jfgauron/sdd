# frozen_string_literal: true

require "open3"

module Sdd
  # `sdd exchange`: uses an interface when there is no session.
  module Cli
    module_function

    # Send one request (a Hash); sdd knows the specs in `paths`.
    def exchange(request, paths)
      Session.read(run(Json.line(request), paths), "`sdd exchange`")
    end

    def run(input, paths)
      bin = ENV.fetch("SDD_BIN", "sdd")
      out, err, status = Open3.capture3(bin, "exchange", *paths, stdin_data: input)
      return out.force_encoding(Encoding::UTF_8) if status.success?

      raise Failure, "`sdd exchange` failed: exit status #{status.exitstatus}\n#{err.strip}"
    rescue SystemCallError => e
      raise Failure, "`sdd exchange` failed: #{e.message}"
    end
  end
end
