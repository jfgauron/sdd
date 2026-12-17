// Runs tests at the same time (`--jobs N`).
//
// GoogleTest runs one test at a time in a process, and sdd cannot tell apart two functions
// that run at the same time in one process. So the tests run in N copies of this process
// (fork). Each copy takes the next test that nobody has, and tells its result to the first
// process, whose GoogleTest reports it.
#pragma once

#include <sys/types.h>

#include <atomic>
#include <map>
#include <optional>
#include <string>
#include <vector>

#include "sdd/sdd.hpp"

namespace sdd::detail {

class Workers {
 public:
  /// Start `jobs` copies of this process for tests 0 to `tests` - 1. The constructor
  /// returns in each of them.
  Workers(int jobs, size_t tests);
  ~Workers();
  Workers(const Workers&) = delete;
  Workers& operator=(const Workers&) = delete;

  /// Whether this process is a copy.
  bool copy() const { return number_ > 0; }
  /// Take a test: false if another process has it.
  bool take(size_t test);

  /// In a copy: tell the result of a test that it took.
  void tell(size_t test, const json& result) const;

  /// In the first process: wait for the result of a test. A test that nobody took, because
  /// all copies ended, gives nothing. Throws a Failure if the process of the test ended.
  std::optional<json> result(size_t test);
  /// In the first process: wait until all copies ended.
  void wait();

 private:
  struct Copy {
    pid_t process;
    int pipe;  // its results, one line each; -1 after its end
    std::string partial;
    std::string ended;  // how
  };
  /// Read what the copies tell now; false if all ended.
  bool read_some();

  int number_ = 0;  // 1, 2... in a copy
  int output_ = -1;
  std::vector<Copy> copies_;
  std::map<size_t, json> results_;
  size_t tests_;
  std::atomic<int>* taken_;  // the copy that took each test, in memory that all share
};

}  // namespace sdd::detail
