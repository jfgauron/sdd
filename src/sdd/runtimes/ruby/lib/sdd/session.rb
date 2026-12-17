# frozen_string_literal: true

require "json"

module Sdd
  # What a test says to `sdd test`, which sees everything that leaves the program. See
  # "The session protocol" in docs/development.md of sdd.
  module Session
    NOBODY = "run the tests with `sdd test`: nobody saw what this test did"
    CLAIM_SECONDS = 600

    module_function

    # Why side effects cannot be proven in this run, or nil.
    def unseen
      return unless directory.empty?

      why = ENV["SDD_UNSEEN"].to_s
      why.empty? ? NOBODY : why
    end

    def directory
      ENV["SDD_SESSION"].to_s
    end

    # Send one request (a Hash), and give the answer.
    def ask(request)
      line = "#{Json.line(request)}\n"
      read(whole { exchange(line) }, "`sdd test`")
    rescue SystemCallError, IOError => e
      raise Failure, "cannot talk to `sdd test`: #{e.message}"
    end

    # Timeout.timeout cannot stop the block halfway, only the part of it in `feature`: else the
    # next request gets the answer of this one, or sdd never hears that a function ended.
    def whole(&)
      Thread.handle_interrupt(Object => :never, &)
    end

    # The code of the project.
    def feature(&)
      Thread.handle_interrupt(Object => :immediate, &)
    end

    # The answer of sdd, a line of JSON.
    def read(text, from)
      answer = JSON.parse(text.to_s)
      answer["ok"] ? answer : raise(Failure, answer["problem"])
    rescue JSON::ParserError => e
      raise Failure, "cannot read the answer of #{from}: #{e.message}"
    end

    # Take a free place of the session.
    def claim
      places = Dir.children(directory).grep(/\A\d+\z/).map { |name| File.join(directory, name) }
      deadline = now + CLAIM_SECONDS
      while now < deadline
        free = places.find { |place| claim?(place) }
        return free if free

        sleep 0.01
      end
      raise Failure, "`sdd test` does not answer"
    end

    def claim?(place)
      File.open(File.join(place, "claimed"), File::WRONLY | File::CREAT | File::EXCL, 0o600, &:close)
      true
    rescue Errno::EEXIST
      false
    end

    def exchange(line)
      place = claim
      begin
        File.open(File.join(place, "ask"), File::WRONLY) { |ask| ask.write(line) }
        File.open(File.join(place, "answer"), "r:UTF-8", &:gets)
      ensure
        File.delete(File.join(place, "claimed"))
      end
    end

    def now
      Process.clock_gettime(Process::CLOCK_MONOTONIC)
    end
  end
end
