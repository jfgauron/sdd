#include "session.hpp"

#include <fcntl.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <thread>

extern char** environ;

namespace sdd {

namespace {

std::string variable(const char* name) {
  const char* value = std::getenv(name);
  return value ? value : "";
}

/// A file descriptor, closed at the end of the scope.
struct Descriptor {
  int fd;
  Descriptor(const std::string& path, int flags) {
    do {
      fd = open(path.c_str(), flags | O_CLOEXEC, 0600);
    } while (fd < 0 && errno == EINTR);
  }
  ~Descriptor() {
    if (fd >= 0) close(fd);
  }
  Descriptor(const Descriptor&) = delete;
  Descriptor& operator=(const Descriptor&) = delete;
};

[[noreturn]] void cannot_talk() {
  throw Failure(std::string("cannot talk to `sdd test`: ") + std::strerror(errno));
}

/// A free place of the session, given back at the end of the scope.
struct Place {
  std::string path;

  explicit Place(const std::string& session) {
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::minutes(10);
    while (std::chrono::steady_clock::now() < deadline) {
      for (int number = 0;; ++number) {
        path = session + "/" + std::to_string(number);
        Descriptor file(path + "/claimed", O_CREAT | O_EXCL | O_WRONLY);
        if (file.fd >= 0) return;
        if (errno == EEXIST) continue;
        if (errno == ENOENT && number > 0) break;  // that was the last place
        cannot_talk();
      }
      std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    throw Failure("`sdd test` does not answer");
  }
  ~Place() { std::remove((path + "/claimed").c_str()); }
  Place(const Place&) = delete;
  Place& operator=(const Place&) = delete;
};

/// Write one line to a free place of the session, and read one line.
std::string ask_session(const std::string& line) {
  Place place(variable("SDD_SESSION"));
  {
    Descriptor ask(place.path + "/ask", O_WRONLY);
    if (ask.fd < 0) cannot_talk();
    for (size_t sent = 0; sent < line.size();) {
      ssize_t n = write(ask.fd, line.data() + sent, line.size() - sent);
      if (n < 0 && errno != EINTR) cannot_talk();
      if (n > 0) sent += n;
    }
  }
  Descriptor answer(place.path + "/answer", O_RDONLY);
  if (answer.fd < 0) cannot_talk();
  std::string told;
  char buffer[65536];
  while (told.empty() || told.back() != '\n') {
    ssize_t n = read(answer.fd, buffer, sizeof buffer);
    if (n < 0 && errno != EINTR) cannot_talk();
    if (n == 0) throw Failure("`sdd test` gave no answer");
    if (n > 0) told.append(buffer, n);
  }
  return told;
}

/// The environment of this process. Text that is not UTF-8 cannot be sent as it is.
json environment() {
  json found = json::object();
  for (char** pair = environ; *pair; ++pair) {
    const char* equals = std::strchr(*pair, '=');
    if (!equals) continue;
    json both = {std::string(*pair, equals - *pair), std::string(equals + 1)};
    both = json::parse(both.dump(-1, ' ', false, json::error_handler_t::replace));
    found[both[0].get<std::string>()] = both[1];
  }
  return found;
}

std::string shell_quote(const std::string& text) {
  std::string out = "'";
  for (char c : text) out += c == '\'' ? std::string("'\\''") : std::string(1, c);
  return out + "'";
}

/// A temporary file, removed at the end of the scope.
struct TemporaryFile {
  char path[24] = "/tmp/sdd-run-XXXXXX";
  TemporaryFile() {
    int fd = mkstemp(path);
    if (fd < 0) throw ConfigError("cannot create a temporary file in /tmp");
    close(fd);
  }
  ~TemporaryFile() { std::remove(path); }
  TemporaryFile(const TemporaryFile&) = delete;
  TemporaryFile& operator=(const TemporaryFile&) = delete;
};

}  // namespace

namespace detail {

std::string not_seen() {
  if (!variable("SDD_SESSION").empty()) return "";
  std::string why = variable("SDD_UNSEEN");
  return why.empty() ? "run the tests with `sdd test`: nobody saw what this test did" : why;
}

std::string sdd_bin() {
  std::string bin = variable("SDD_BIN");
  return bin.empty() ? "sdd" : bin;
}

void observe() {
  if (!variable("SDD_SESSION").empty() || !variable("SDD_UNSEEN").empty()) return;
  // GoogleTest took its options out of argv.
  std::vector<std::string> words;
  std::ifstream arguments("/proc/self/cmdline", std::ios::binary);
  for (std::string word; std::getline(arguments, word, '\0');) words.push_back(word);
  if (words.empty()) return;
  for (const auto& word : words) {
    if (word == "--gtest_list_tests") return;
  }
  std::error_code none;
  words[0] = std::filesystem::read_symlink("/proc/self/exe", none).string();
  if (none) return;
  words.insert(words.begin(), {sdd_bin(), "test", "--"});
  std::vector<char*> given;
  for (auto& word : words) given.push_back(word.data());
  given.push_back(nullptr);
  execvp(given[0], given.data());
}

// Only stdout is a pipe (stdin and stderr are files), so nothing can block on another.
Process run_sdd(const std::string& root, const std::string& command,
                const std::vector<std::string>& paths, const std::string& input) {
  TemporaryFile errors, stdin_file;
  std::string line =
      "cd " + shell_quote(root) + " && " + shell_quote(sdd_bin()) + " " + shell_quote(command);
  for (const auto& p : paths) line += " " + shell_quote(p);
  line += " 2>" + shell_quote(errors.path);
  if (!input.empty()) {
    std::ofstream(stdin_file.path, std::ios::binary) << input;
    line += " <" + shell_quote(stdin_file.path);
  }
  Process run{-1, "", ""};
  if (FILE* pipe = popen(line.c_str(), "r")) {
    char buffer[65536];
    size_t n;
    while ((n = fread(buffer, 1, sizeof buffer, pipe)) > 0) run.output.append(buffer, n);
    int status = pclose(pipe);
    if (status != -1 && WIFEXITED(status)) run.status = WEXITSTATUS(status);
  }
  std::ifstream file(errors.path);
  run.errors.assign(std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>());
  while (!run.errors.empty() && std::isspace(static_cast<unsigned char>(run.errors.back())))
    run.errors.pop_back();
  return run;
}

Talk::Talk(std::string test, std::string root, std::vector<std::string> specs,
           std::vector<std::string> requirements)
    : test_(std::move(test)),
      root_(std::move(root)),
      specs_(std::move(specs)),
      requirements_(std::move(requirements)) {}

json Talk::ask(const std::string& step, json request) {
  std::string why = not_seen();
  if (!why.empty()) {
    if (step == "begin" || step == "end") return json::object();
    if (step == "service") {
      throw problem("a test uses the service `" + request.at("service").get<std::string>() +
                    "`: " + why);
    }
  } else {
    std::lock_guard<std::mutex> hold(lock_);
    asked_ = true;
  }
  try {
    return send(step, std::move(request));
  } catch (const Failure& e) {
    throw problem(e.what());
  } catch (const json::exception& e) {
    throw problem(std::string("cannot exchange JSON with sdd: ") + e.what());
  }
}

json Talk::send(const std::string& step, json request) const {
  std::string told;
  if (not_seen().empty()) {
    request["do"] = step;
    request["test"] = test_;
    request["requirements"] = requirements_;
    request["specs"] = json::array();
    for (const auto& path : specs_) {
      request["specs"].push_back(
          (std::filesystem::absolute(root_) / path).lexically_normal().string());
    }
    if (step == "exchange" || step == "prepare") request["environ"] = environment();
    told = ask_session(request.dump() + "\n");
  } else {
    request["step"] = step;
    Process run = run_sdd(root_, "exchange", specs_, request.dump());
    if (run.status != 0) {
      throw Failure("`sdd exchange` failed: exit status " + std::to_string(run.status) + "\n" +
                    run.errors);
    }
    told = run.output;
  }
  json answer = json::parse(told);
  if (!answer.value("ok", false)) throw Failure(answer.value("problem", ""));
  return answer;
}

Failure Talk::problem(const std::string& message) {
  std::lock_guard<std::mutex> hold(lock_);
  problems_.push_back(message);
  return Failure(message);
}

void Talk::use(const std::string& feature, const std::string& contract,
               const std::string& outcome) {
  std::lock_guard<std::mutex> hold(lock_);
  shown_.uses.insert({feature, contract, outcome});
}

size_t Talk::unchecked(const std::string& contract) {
  std::lock_guard<std::mutex> hold(lock_);
  unchecked_[++answers_] = contract;
  return answers_;
}

void Talk::checked(size_t answer) {
  std::lock_guard<std::mutex> hold(lock_);
  unchecked_.erase(answer);
}

bool Talk::asked() const {
  std::lock_guard<std::mutex> hold(lock_);
  return asked_;
}

void Talk::deny() {
  std::lock_guard<std::mutex> hold(lock_);
  denied_ = true;
}

std::vector<std::string> Talk::finish() {
  if (asked()) {
    try {
      json found = ask("finish", {{"denied", denied_}});
      for (const auto& one : found.at("problems")) problem(one.get<std::string>());
      found.at("proven").get_to(shown_.proven);
      found.at("unproven").get_to(shown_.unproven);
    } catch (const Failure&) {  // it is in problems_
    } catch (const json::exception& e) {
      problem(std::string("cannot read the answer of sdd: ") + e.what());
    }
  }
  if (!requirements_.empty()) {
    for (const auto& [_, contract] : std::map<size_t, std::string>(unchecked_)) {
      problem("`" + contract + "` was used, but its outcome was never checked: add .expect(...)");
    }
  }
  std::vector<std::string> once;
  for (const auto& one : problems_) {
    if (std::find(once.begin(), once.end(), one) == once.end()) once.push_back(one);
  }
  return once;
}

}  // namespace detail

// --- services ---------------------------------------------------------------------------

Service::Service(std::string name, std::shared_ptr<detail::Talk> talk)
    : name_(std::move(name)), talk_(std::move(talk)) {}

std::string Service::address() const {
  return talk_->ask("service", {{"service", name_}}).at("address").get<std::string>();
}

void Service::answer(const std::string& operation, const json& answers) const {
  talk_->ask("service", {{"service", name_},
                         {"operation", operation},
                         {"answers", answers.is_array() ? answers : json::array({answers})}});
}

std::vector<Received> Service::received() const {
  json answer = talk_->ask("service", {{"service", name_}, {"received", true}});
  auto text = [](const json& one, const char* name) {
    return one.contains(name) && one[name].is_string() ? one[name].get<std::string>() : "";
  };
  std::vector<Received> found;
  for (const auto& one : answer.at("received")) {
    found.push_back({text(one, "operation"), text(one, "request"), text(one, "event"),
                     one.value("body", json())});
  }
  return found;
}

}  // namespace sdd
