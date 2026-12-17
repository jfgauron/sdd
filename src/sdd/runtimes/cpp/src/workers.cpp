#include "workers.hpp"

#include <fcntl.h>
#include <poll.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

#include <cerrno>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <new>

namespace sdd::detail {

static_assert(std::atomic<int>::is_always_lock_free, "processes share it");

Workers::Workers(int jobs, size_t tests) : tests_(tests) {
  void* memory = mmap(nullptr, (tests + 1) * sizeof(std::atomic<int>), PROT_READ | PROT_WRITE,
                      MAP_SHARED | MAP_ANONYMOUS, -1, 0);
  if (memory == MAP_FAILED) throw ConfigError("--jobs: cannot share memory");
  taken_ = static_cast<std::atomic<int>*>(memory);
  for (size_t i = 0; i <= tests; ++i) new (&taken_[i]) std::atomic<int>(0);
  // What waits to be written must not be written by each copy.
  std::cout.flush();
  std::fflush(nullptr);
  for (int number = 1; number <= jobs; ++number) {
    int ends[2];
    if (pipe2(ends, O_CLOEXEC) != 0) throw ConfigError("--jobs: cannot make a pipe");
    pid_t process = fork();
    if (process < 0) throw ConfigError("--jobs: cannot start a process");
    if (process == 0) {
      close(ends[0]);
      for (const Copy& other : copies_) close(other.pipe);
      copies_.clear();
      number_ = number;
      output_ = ends[1];
      return;
    }
    close(ends[1]);
    copies_.push_back({process, ends[0], "", ""});
  }
}

Workers::~Workers() {
  if (!copy()) wait();
  if (output_ >= 0) close(output_);
  munmap(taken_, (tests_ + 1) * sizeof(std::atomic<int>));
}

bool Workers::take(size_t test) {
  int nobody = 0;
  // The first process is -1.
  return taken_[test].compare_exchange_strong(nobody, copy() ? number_ : -1);
}

void Workers::tell(size_t test, const json& result) const {
  std::string line =
      json::array({test, result}).dump(-1, ' ', false, json::error_handler_t::replace) + "\n";
  for (size_t sent = 0; sent < line.size();) {
    ssize_t n = write(output_, line.data() + sent, line.size() - sent);
    if (n < 0 && errno != EINTR) _exit(1);  // the first process ended
    if (n > 0) sent += n;
  }
}

bool Workers::read_some() {
  std::vector<pollfd> open;
  for (const Copy& copy : copies_) {
    if (copy.pipe >= 0) open.push_back({copy.pipe, POLLIN, 0});
  }
  if (open.empty()) return false;
  if (poll(open.data(), open.size(), -1) < 0) return true;
  for (const pollfd& ready : open) {
    if (!ready.revents) continue;
    for (Copy& copy : copies_) {
      if (copy.pipe != ready.fd) continue;
      char buffer[65536];
      ssize_t n = read(copy.pipe, buffer, sizeof buffer);
      if (n < 0) continue;
      if (n == 0) {
        close(copy.pipe);
        copy.pipe = -1;
        int status = 0;
        while (waitpid(copy.process, &status, 0) < 0 && errno == EINTR) {
        }
        copy.ended = WIFSIGNALED(status) ? std::string("signal ") + strsignal(WTERMSIG(status))
                                         : "exit status " + std::to_string(WEXITSTATUS(status));
        continue;
      }
      copy.partial.append(buffer, n);
      for (size_t end; (end = copy.partial.find('\n')) != std::string::npos;) {
        json told = json::parse(copy.partial.substr(0, end));
        copy.partial.erase(0, end + 1);
        results_[told[0].get<size_t>()] = told[1];
      }
    }
  }
  return true;
}

std::optional<json> Workers::result(size_t test) {
  while (true) {
    auto it = results_.find(test);
    if (it != results_.end()) return it->second;
    int taker = taken_[test];
    if (taker > 0 && copies_[taker - 1].pipe < 0) {
      throw Failure("the process of this test ended before the test: " + copies_[taker - 1].ended);
    }
    if (!read_some() && taken_[test] <= 0) return std::nullopt;
  }
}

void Workers::wait() {
  while (read_some()) {
  }
}

}  // namespace sdd::detail
