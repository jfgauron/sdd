// What a test says to `sdd test`, which sees everything that leaves the program. See
// "The session protocol" in docs/development.md of sdd.
#pragma once

#include <array>
#include <map>
#include <mutex>
#include <set>
#include <string>
#include <vector>

#include "sdd/sdd.hpp"

namespace sdd::detail {

/// Why side effects cannot be proven in this run, or "".
std::string not_seen();

/// What a run of the sdd CLI gave; status is -1 if it did not exit normally.
struct Process {
  int status;
  std::string output;
  std::string errors;
};
std::string sdd_bin();
/// Start the tests again in a process that sdd sees from its start, if nobody sees this one.
/// Returns when it did not: the tests tell why.
void observe();
/// Run `sdd <command> <paths>` in `root`, with `input` (if any) as its standard input.
Process run_sdd(const std::string& root, const std::string& command,
                const std::vector<std::string>& paths, const std::string& input = {});

/// What a test that passed shows.
struct Shown {
  /// Feature, contract and outcome ("" for a function) of each use of a contract.
  std::set<std::array<std::string, 3>> uses;
  std::set<std::string> proven;                 // feature:FR-001
  std::map<std::string, std::string> unproven;  // feature:FR-001 -> why
};

/// What one test says to the session.
class Talk {
 public:
  Talk(std::string test, std::string root, std::vector<std::string> specs,
       std::vector<std::string> requirements);

  /// Send one request and return its answer; a problem throws a Failure. Without a session,
  /// interfaces work, and nobody sees side effects.
  json ask(const std::string& step, json request);
  /// A problem that fails the test, also if the test catches the exception: throw it.
  Failure problem(const std::string& message);

  void use(const std::string& feature, const std::string& contract, const std::string& outcome);
  /// Add an answer that `expect` must check; returns its number.
  size_t unchecked(const std::string& contract);
  void checked(size_t answer);

  /// Whether the session was asked something.
  bool asked() const;
  /// The role of this test was refused.
  void deny();

  /// The test ended. Returns the problems that it did not tell itself.
  std::vector<std::string> finish();
  const Shown& shown() const { return shown_; }

 private:
  json send(const std::string& step, json request) const;

  const std::string test_;
  const std::string root_;
  const std::vector<std::string> specs_;
  const std::vector<std::string> requirements_;  // feature:FR-001

  mutable std::mutex lock_;
  bool asked_ = false;
  bool denied_ = false;
  std::vector<std::string> problems_;
  std::map<size_t, std::string> unchecked_;
  size_t answers_ = 0;
  Shown shown_;
};

}  // namespace sdd::detail
