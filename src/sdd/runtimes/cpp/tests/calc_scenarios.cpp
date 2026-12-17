// Runs the runner on tests/fixtures/calc.spec.yaml (or tests/fixtures/interfaces, for the
// scenarios of the interface guard) in one configuration (a "scenario"),
// then prints a summary of the report. GoogleTest runs once per process, so
// runtime_tests.cpp starts this program once per scenario.
//
//   calc_scenarios <scenario> [GoogleTest flags or test selectors]

#include <arpa/inet.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <unistd.h>

#include <atomic>
#include <csignal>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <map>
#include <string>
#include <thread>

#include "sdd/sdd.hpp"

namespace {

struct AddInput {
  long a;
  long b;
};
void to_json(sdd::json& j, const AddInput& in) { j = sdd::json{{"a", in.a}, {"b", in.b}}; }

/// A new directory, removed at the end of the scope.
struct TemporaryDirectory {
  std::string path = std::filesystem::temp_directory_path() / "sdd-test-XXXXXX";
  TemporaryDirectory() {
    if (!mkdtemp(path.data())) throw std::runtime_error("cannot make a temporary directory");
  }
  ~TemporaryDirectory() { std::filesystem::remove_all(path); }
};

/// Writes added.log in `directory`, if there is one.
sdd::Result<long> add(long a, long b, const std::string& directory, const std::string& role) {
  if (role != "user") return sdd::error("FORBIDDEN");
  if (a >= 1000 || b >= 1000) return sdd::error("TOO_BIG");
  if (!directory.empty()) std::ofstream(directory + "/added.log") << "x";
  return a + b;
}

sdd::Result<std::string> sign(long n) {
  if (n >= 1000) return sdd::error("TOO_BIG");
  if (n < 0) return std::string("negative");
  if (n == 0) return std::string("zero");
  return std::string("positive");
}

struct Door {
  bool allow_same = false;
  std::string start(const std::string& state) const { return state; }
  sdd::Result<void> apply(std::string& door, const std::string& target) const {
    if (door == target && !allow_same) return sdd::error("", "already there");
    door = target;
    return {};
  }
  std::string state_of(const std::string& door) const { return door; }
};

sdd::Runner& base(sdd::Runner& r) {
  return r.specs({"tests/fixtures/calc.spec.yaml"}).strict(true).perf_runs(5);
}

sdd::Runner& with_rule(sdd::Runner& r) {
  return r.rule("BR-001", [](const sdd::Row& row) -> sdd::Result<sdd::json> {
    auto s = sign(row.get<long>("n"));
    if (!s) return s.error();
    return sdd::json{{"sign", s.value()}};
  });
}

sdd::Runner& with_door(sdd::Runner& r) { return r.state_machine("door", Door{}); }

sdd::Runner& with_perf(sdd::Runner& r) {
  return r.performance("add", [] { return [] { (void)add(1, 2, "", "user"); }; });
}

using Directory = const std::string&;

/// Calls `f(directory)` through the contract of add, in a new directory.
long add_as(sdd::TestContext& ctx, const std::function<sdd::Result<long>(Directory)>& f) {
  TemporaryDirectory directory;
  return ctx.contract("add").directory(directory.path).call(AddInput{1, 2}, [&](const AddInput&) {
    return f(directory.path);
  });
}

sdd::Runner& with_authz(sdd::Runner& r) {
  return r.authorization("add", [](const std::string& role, sdd::TestContext& ctx) {
    add_as(ctx, [&](Directory directory) { return add(1, 2, directory, role); });
  });
}

void adds(sdd::TestContext& ctx) {
  long sum = add_as(ctx, [](Directory directory) { return add(1, 2, directory, "user"); });
  EXPECT_EQ(sum, 3);
}

sdd::Runner& with_test(sdd::Runner& r) { return r.test("FR-001", "add_numbers", adds); }

// Everything but the parts named in `without`.
sdd::Runner& complete(sdd::Runner& r, const std::string& without = "") {
  base(r);
  if (without.find("rule") == std::string::npos) with_rule(r);
  if (without.find("door") == std::string::npos) with_door(r);
  if (without.find("perf") == std::string::npos) with_perf(r);
  if (without.find("authz") == std::string::npos) with_authz(r);
  if (without.find("test") == std::string::npos) with_test(r);
  return r;
}

/// Everything, with this test of FR-001.
sdd::Runner& with_add(sdd::Runner& r, sdd::TestFn test) {
  return complete(r, "test").test("FR-001", "add", std::move(test));
}

/// Adds, when two processes are in this function at the same time.
sdd::Result<long> add_together(std::atomic<int>& inside, Directory directory) {
  ++inside;
  for (int i = 0; i < 2000 && inside < 2; ++i) {
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  if (inside < 2) return sdd::error("", "nobody else is here");
  return add(1, 2, directory, "user");
}

// --- interfaces: a command, an event and a file ---

const char* const HERE = "tests/fixtures/interfaces";

sdd::Runner& tool(sdd::Runner& r) { return r.specs({HERE}).strict(true); }

sdd::Runner& with_greetings(sdd::Runner& r) {
  return r.rule("BR-001", [](const sdd::Row& row) {
    auto greet = sdd::context().interface("greet").directory(HERE);
    std::string out = greet.use({{"name", row.get<std::string>("name")}}).expect(0).text("stdout");
    return sdd::json{{"printed", out.substr(0, out.find('\n'))}};
  });
}

sdd::Runner& with_roles(sdd::Runner& r) {
  return r.authorization("greet", [](const std::string& role, sdd::TestContext& ctx) {
    auto greet = ctx.interface("greet").directory(HERE).environment("ROLE", role);
    return greet.use({{"name", "Ada"}}).result();
  });
}

void greets(sdd::TestContext& ctx) {
  auto greet = ctx.interface("greet").directory(HERE);
  auto seen = greet.use({{"name", "Ada"}, {"environment", {{"GREETING", "Hi"}}}}).expect(0);
  EXPECT_EQ(seen.text("stdout"), "Hi, Ada!\n");
  greet.use({{"name", "bad"}}).expect("ERR-001");
  greet.use().expect("2");
  greet.use({}).expect(2);
}

/// Keeps a log if `log` is set, in the new directory that sdd makes for the test.
sdd::Answer log_greeting(sdd::TestContext& ctx, const std::string& log) {
  return ctx.interface("greet").use({{"name", "Ada"}, {"environment", {{"LOG", log}}}});
}

void takes_words(sdd::TestContext& ctx) {
  TemporaryDirectory temporary;
  const std::string& dir = temporary.path;
  auto said = ctx.interface("word_said")
                  .directory(dir)
                  .receive([&](const sdd::Delivery& d) -> sdd::Result<void> {
                    const sdd::json& word = d.payload.at("word");
                    if (!word.is_string() || word == "bad") return sdd::error("BAD_WORD");
                    std::ofstream(dir + "/words.json") << sdd::json::array({word});
                    return {};
                  });
  said.use({{"payload", {{"word", "hi"}}}}).expect("accepted");
  said.use({{"payload", {{"word", "bad"}}}}).expect("ERR-001");
  said.use({{"payload", {{"word", 3}}}}).expect("ERR-001");
  ctx.interface("word_list").directory(dir).use().expect("written");
}

/// Sends `POST /charges` to "http://127.0.0.1:port"; returns the first line of the answer.
std::string charge(const std::string& url) {
  sockaddr_in address{};
  address.sin_family = AF_INET;
  address.sin_port = htons(std::stoi(url.substr(url.rfind(':') + 1)));
  address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  int server = socket(AF_INET, SOCK_STREAM, 0);
  if (connect(server, reinterpret_cast<sockaddr*>(&address), sizeof address) != 0) return url;
  std::string request = "POST /charges HTTP/1.0\r\nContent-Length: 12\r\n\r\n{\"cents\": 5}";
  if (write(server, request.data(), request.size()) < 0) return "cannot write";
  char answer[4096] = "";
  if (read(server, answer, sizeof answer - 1) < 0) return "cannot read";
  close(server);
  return std::string(answer).substr(0, std::string(answer).find('\r'));
}

void configure(sdd::Runner& r, const std::string& scenario) {
  if (scenario == "complete") {
    complete(r);
  } else if (scenario == "wrong_rule_output") {
    complete(r, "rule").rule("BR-001", [](const sdd::Row& row) -> sdd::Result<sdd::json> {
      long n = row.get<long>("n");
      auto s = sign(n);
      if (!s) return s.error();
      return sdd::json{{"sign", n == 0 ? "positive" : s.value()}};
    });
  } else if (scenario == "rule_row_expecting_an_error") {
    complete(r, "rule").rule("BR-001", [](const sdd::Row&) {
      return sdd::json{{"sign", "positive"}};
    });
  } else if (scenario == "forbidden_transition_accepted") {
    complete(r, "door").state_machine("door", Door{true});
  } else if (scenario == "undeclared_side_effect") {
    with_add(r, [](sdd::TestContext& ctx) {
      add_as(ctx, [](Directory directory) {
        std::ofstream(directory + "/oops") << "x";
        return add(1, 2, directory, "user");
      });
    });
  } else if (scenario == "side_effect_that_does_not_happen") {
    with_add(r, [](sdd::TestContext& ctx) { add_as(ctx, [](Directory) { return 3; }); });
  } else if (scenario == "side_effect_before_an_exception") {
    with_add(r, [](sdd::TestContext& ctx) {
      adds(ctx);
      EXPECT_THROW(add_as(ctx,
                          [](Directory directory) -> sdd::Result<long> {
                            std::ofstream(directory + "/oops") << "x";
                            throw std::runtime_error("boom");
                          }),
                   std::runtime_error);
      adds(ctx);
    });
  } else if (scenario == "own_failure_is_kept") {
    with_add(r, [](sdd::TestContext& ctx) {
      add_as(ctx, [](Directory) { return 3; });
      EXPECT_EQ(1, 2) << "own failure";
    });
  } else if (scenario == "together") {
    void* memory = mmap(nullptr, sizeof(std::atomic<int>), PROT_READ | PROT_WRITE,
                        MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    auto* inside = new (memory) std::atomic<int>(0);
    complete(r);
    for (int i = 0; i < 2; ++i) {
      r.test("FR-001", "together_" + std::to_string(i), [inside](sdd::TestContext& ctx) {
        add_as(ctx, [&](Directory directory) { return add_together(*inside, directory); });
      });
    }
    for (int i = 0; i < 8; ++i) r.test("FR-001", "more_" + std::to_string(i), adds);
  } else if (scenario == "crash") {
    with_add(r, [](sdd::TestContext&) { std::raise(SIGKILL); });
  } else if (scenario == "contract_input_is_validated") {
    with_add(r, [](sdd::TestContext& ctx) {
      ctx.contract("add").call(sdd::json{{"a", 1}, {"b", "2"}}, [](const sdd::json&) { return 3; });
    });
  } else if (scenario == "contract_output_is_validated") {
    with_add(r, [](sdd::TestContext& ctx) {
      ctx.contract("add").call(AddInput{1, 2}, [](const AddInput&) { return std::string("3"); });
    });
  } else if (scenario == "undeclared_error") {
    with_add(r, [](sdd::TestContext& ctx) {
      add_as(ctx, [](Directory) { return sdd::error("UNUSED"); });
    });
  } else if (scenario == "thrown_coded_error") {
    with_add(r, [](sdd::TestContext& ctx) {
      ctx.contract("add").expect_error("ERR-001", AddInput{1000, 1}, [](const AddInput&) -> long {
        throw sdd::CodedError("TOO_BIG", "too big");
      });
      ctx.contract("add").call(AddInput{1, 2},
                               [](const AddInput&) -> long { throw sdd::CodedError("TOO_BIG"); });
    });
  } else if (scenario == "expected_error_helper") {
    with_add(r, [](sdd::TestContext& ctx) {
      auto guard = ctx.contract("add");
      auto call = [](const AddInput& in) { return add(in.a, in.b, "", "user"); };
      guard.expect_error("ERR-001", AddInput{1000, 1}, call);
      guard.expect_error("ERR-001", AddInput{1, 1}, call);
    });
  } else if (scenario == "forbidden_role_that_gets_through") {
    complete(r, "authz").authorization("add", [](const std::string&, sdd::TestContext& ctx) {
      adds(ctx);
    });
  } else if (scenario == "refused_call_with_side_effects") {
    complete(r, "authz").authorization("add", [](const std::string& role, sdd::TestContext& ctx) {
      add_as(ctx, [&](Directory directory) {
        std::ofstream(directory + "/audit") << "x";
        return add(1, 2, directory, role);
      });
    });
  } else if (scenario == "refused_call_that_nobody_saw") {
    complete(r, "authz").authorization("add", [](const std::string& role, sdd::TestContext&) {
      return add(1, 2, "", role);
    });
  } else if (scenario == "unknown_test_id") {
    base(r).test("FR-042", "nope", [](sdd::TestContext&) {});
  } else if (scenario == "binding_for_unknown_rule") {
    base(r).rule("BR-009", [](const sdd::Row&) { return sdd::json::object(); });
  } else if (scenario == "missing_requirement_test") {
    complete(r, "test");
  } else if (scenario == "missing_binding") {
    complete(r, "door");
  } else if (scenario == "interfaces") {
    with_greetings(with_roles(tool(r)))
        .test("FR-001", "greets", greets)
        .test("FR-002", "takes_words", takes_words)
        .test("FR-003", "logs", [](sdd::TestContext& ctx) { log_greeting(ctx, "1").expect(0); });
  } else if (scenario == "missing_file") {
    tool(r).test("FR-003", "logs", [](sdd::TestContext& ctx) { log_greeting(ctx, "").expect(0); });
  } else if (scenario == "unchecked_answer") {
    tool(r).test("FR-003", "logs", [](sdd::TestContext& ctx) { log_greeting(ctx, "1"); });
  } else if (scenario == "unknown_service") {
    tool(r).test("FR-001", "broken",
                 [](sdd::TestContext& ctx) { ctx.service("printer").address(); });
  } else if (scenario == "service") {
    tool(r).test("FR-001", "charges", [](sdd::TestContext& ctx) {
      auto billing = ctx.service("billing");
      EXPECT_TRUE(billing.received().empty());
      const std::string url = billing.address();
      billing.answer("charge", {{"status", 402}});
      EXPECT_EQ(charge(url).substr(8), " 402 Payment Required");
      billing.answer("charge", sdd::json::array({{{"status", 409}}, {{"status", 201}}}));
      EXPECT_EQ(charge(url).substr(8), " 409 Conflict");
      EXPECT_EQ(charge(url).substr(8), " 201 Created");
      auto received = billing.received();
      ASSERT_EQ(received.size(), 3u);
      EXPECT_EQ(received[0].operation, "charge");
      EXPECT_EQ(received[0].request, "POST /charges");
      EXPECT_EQ(received[0].body, sdd::json({{"cents", 5}})) << received[0].body;
    });
  } else if (scenario == "guard_failure_in_authorization") {
    r.ir_json(R"({"sdd_ir": 4, "specs": [{"source": "x", "spec": {"feature": "x", "title": "X",
      "contracts": {"go": {"kind": "cli", "mode": "exchange", "outcomes": ["0"], "roles": true}},
      "security": {"authz": {"guest": []}, "denied_error": null}}}]})")
        .authorization("go", [](const std::string&, sdd::TestContext& ctx) {
          return ctx.interface("go").receive([](const sdd::Delivery&) {}).use().result();
        });
  } else if (scenario == "unseen_outcomes") {
    with_roles(tool(r))
        .test("FR-001", "around", [](sdd::TestContext&) {})
        .test("FR-002", "fails", [](sdd::TestContext& ctx) {
          ctx.interface("greet").directory(HERE).use().expect(0);
        });
  } else if (scenario == "undeclared_outcome") {
    tool(r).test("FR-001", "broken", [](sdd::TestContext& ctx) {
      ctx.interface("greet").directory(HERE).use({{"name", "crash"}});
    });
  } else if (scenario == "swallowed_problem") {
    tool(r).test("FR-001", "broken", [](sdd::TestContext& ctx) {
      EXPECT_THROW(ctx.interface("greet").use({{"name", "crash"}}), sdd::Failure);
    });
  } else if (scenario == "outcome_not_as_declared") {
    tool(r).test("FR-001", "broken", [](sdd::TestContext& ctx) {
      ctx.interface("greet").use({{"name", "Ada"}, {"environment", {{"GREETING", "hi"}}}});
    });
  } else if (scenario == "interface_as_a_function") {
    tool(r).test("FR-001", "broken", [](sdd::TestContext& ctx) { ctx.contract("greet"); });
  } else if (scenario == "no_receiver") {
    tool(r).test("FR-001", "broken",
                 [](sdd::TestContext& ctx) { ctx.interface("word_said").use(); });
  } else if (scenario == "receiver_that_crashes") {
    tool(r).test("FR-002", "broken", [](sdd::TestContext& ctx) {
      ctx.interface("word_said")
          .receive([](const sdd::Delivery&) { throw std::runtime_error("boom"); })
          .use({{"payload", {{"word", "hi"}}}});
    });
  } else if (scenario == "function_as_an_interface") {
    base(r).test("FR-001", "broken", [](sdd::TestContext& ctx) { ctx.interface("add"); });
  } else {
    std::cerr << "unknown scenario " << scenario << "\n";
    std::exit(3);
  }
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: calc_scenarios <scenario> [args]\n";
    return 3;
  }
  std::string scenario = argv[1];
  argv[1] = argv[0];  // the remaining arguments go to the runner
  sdd::Runner runner;
  configure(runner, scenario);
  try {
    sdd::Report report = runner.execute(argc - 1, argv + 1);
    static const std::map<sdd::Outcome::Kind, const char*> kinds = {
        {sdd::Outcome::Passed, "passed"},
        {sdd::Outcome::Failed, "failed"},
        {sdd::Outcome::Skipped, "skipped"}};
    std::cout << "#report tests_failed=" << report.tests_failed
              << " strict_failed=" << report.strict_failed << " outcomes=" << report.outcomes.size()
              << "\n";
    for (const auto& [name, outcome] : report.outcomes) {
      std::cout << "#outcome " << name << " " << kinds.at(outcome.kind) << "\n";
    }
    for (const auto& line : report.coverage) {
      std::cout << "#coverage " << line.item << " | " << line.status << " | " << line.detail
                << "\n";
    }
    return report.exit_code();
  } catch (const sdd::ConfigError& e) {
    std::cout << "#config-error " << e.what() << "\n";
    return 2;
  }
}
