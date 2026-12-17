// Contract guard: validates inputs, outputs and errors against a spec contract.

#include <algorithm>
#include <filesystem>
#include <valijson/adapters/nlohmann_json_adapter.hpp>
#include <valijson/schema.hpp>
#include <valijson/schema_parser.hpp>
#include <valijson/validator.hpp>

#include "session.hpp"

namespace sdd {

namespace detail {
std::string describe(const Error& error) {
  if (!error.detail.empty() && error.detail != error.code) return error.detail;
  return json(error.code).dump();
}
}  // namespace detail

static std::string join(const std::vector<std::string>& parts, const std::string& sep) {
  std::string out;
  for (size_t i = 0; i < parts.size(); ++i) out += (i ? sep : "") + parts[i];
  return out;
}

// valijson reports a path as ["<root>", "[a]", "[0]"]; show it as "a/0".
static std::string path_of(const std::vector<std::string>& context) {
  std::string path;
  for (const auto& part : context) {
    if (part == "<root>") continue;
    std::string name = part;
    if (name.size() >= 2 && name.front() == '[' && name.back() == ']') {
      name = name.substr(1, name.size() - 2);
    }
    if (name.size() >= 2 && name.front() == '"' && name.back() == '"') {
      name = name.substr(1, name.size() - 2);
    }
    path += (path.empty() ? "" : "/") + name;
  }
  return path.empty() ? "<root>" : path;
}

void validate(const json& schema, const json& instance, const std::string& what) {
  valijson::Schema compiled;
  try {
    valijson::SchemaParser parser;
    valijson::adapters::NlohmannJsonAdapter schema_adapter(schema);
    parser.populateSchema(schema_adapter, compiled);
  } catch (const std::exception& e) {
    throw Failure(what + ": invalid schema: " + e.what());
  }
  valijson::Validator validator;
  valijson::ValidationResults results;
  valijson::adapters::NlohmannJsonAdapter target(instance);
  if (validator.validate(compiled, target, &results)) return;
  std::vector<std::string> problems, summaries;
  valijson::ValidationResults::Error error;
  while (results.popError(error)) {
    // "Failed to validate against schema associated with property name 'b'" only
    // repeats a nested problem: keep it only when there is nothing more precise.
    bool summary = error.description.rfind("Failed to validate", 0) == 0;
    (summary ? summaries : problems).push_back(path_of(error.context) + ": " + error.description);
  }
  if (problems.empty()) problems = summaries;
  std::sort(problems.begin(), problems.end());
  problems.erase(std::unique(problems.begin(), problems.end()), problems.end());
  throw Failure(what + " violates its schema:\n  - " + join(problems, "\n  - "));
}

ContractGuard::ContractGuard(std::shared_ptr<const ir::Spec> spec, const std::string& name,
                             std::shared_ptr<detail::Talk> talk)
    : spec_(std::move(spec)), contract_(spec_->contract(name)), talk_(std::move(talk)) {
  if (!contract_) throw Failure("unknown contract `" + name + "` in " + spec_->feature);
  if (contract_->mode != "call") {
    throw Failure("contract `" + name + "` is a " + contract_->kind +
                  " interface, not a function: use interface(" + json(name).dump() + ")");
  }
}

ContractGuard& ContractGuard::directory(const std::string& path) {
  options_["directory"] = std::filesystem::absolute(path).string();
  return *this;
}

void ContractGuard::begin(const json& input) const {
  validate(contract_->input, input, contract_->name + " input");
  talk_->use(spec_->feature, contract_->name, "");
  talk_->ask("begin",
             {{"contract", spec_->feature + ":" + contract_->name}, {"options", options_}});
}

void ContractGuard::end(bool failed) const {
  talk_->ask("end", {{"contract", spec_->feature + ":" + contract_->name},
                     {"options", options_},
                     {"failed", failed}});
}

void ContractGuard::check_output(const json& output) const {
  if (contract_->output) validate(*contract_->output, output, contract_->name + " output");
}

std::string ContractGuard::declared(const Error& error) const {
  auto id = spec_->error_id_for(error.code);
  if (!id) {
    throw Failure("`" + contract_->name + "` returned error code " + json(error.code).dump() +
                  " (" + detail::describe(error) + "), which is not in the spec's error catalog");
  }
  const auto& raises = contract_->raises;
  if (std::find(raises.begin(), raises.end(), *id) == raises.end()) {
    throw Failure("`" + contract_->name + "` returned " + *id + " (" + error.code +
                  "), which the contract does not declare in raises");
  }
  return *id;
}

void ContractGuard::fail_with(const Error& error) const {
  std::string id = declared(error);
  throw CodedError(error.code, "`" + contract_->name + "` failed with " + id + " (" + error.code +
                                   "): " + detail::describe(error));
}

const ir::ErrorDef& ContractGuard::expected_error(const std::string& error_id) const {
  const ir::ErrorDef* expected = spec_->error(error_id);
  if (!expected) throw Failure("unknown error " + error_id);
  return *expected;
}

void ContractGuard::succeeded_unexpectedly(const ir::ErrorDef& expected) const {
  throw Failure("expected " + expected.id + " (" + expected.code + "), but `" + contract_->name +
                "` succeeded");
}

void ContractGuard::check_expected(const ir::ErrorDef& expected, const Error& got) const {
  std::string id = declared(got);
  if (id != expected.id) {
    throw Failure("expected " + expected.id + " (" + expected.code + "), got " + id + " (" +
                  got.code + "): " + detail::describe(got));
  }
}

}  // namespace sdd
