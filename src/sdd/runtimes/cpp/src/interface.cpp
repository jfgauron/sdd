// Interface guard: uses a command, a server, a message or a file the way its user does.
// The sdd command does the work, so that every language uses interfaces in the same way.

#include <filesystem>

#include "session.hpp"

namespace sdd {

// --- answers ----------------------------------------------------------------------------

Answer Answer::expect(const std::string& wanted) const {
  talk_->checked(number_);
  std::string got = spec_->error(wanted) ? error.value_or("") : outcome;
  if (got != wanted) {
    throw Failure("`" + name_ + "`: expected " + wanted + ", got outcome " + outcome +
                  (error ? " (" + *error + ")" : "") + ": " + observation.dump());
  }
  return *this;
}

Result<void> Answer::result() const {
  if (!error) return {};
  return Error{spec_->error(*error)->code, {}};
}

std::string Answer::text(const std::string& name) const {
  auto it = observation.find(name);
  return it != observation.end() && it->is_string() ? it->get<std::string>() : std::string();
}

// --- the guard --------------------------------------------------------------------------

Interface::Interface(std::shared_ptr<const ir::Spec> spec, const std::string& name,
                     std::shared_ptr<detail::Talk> talk)
    : spec_(std::move(spec)), contract_(spec_->contract(name)), talk_(std::move(talk)) {
  if (!contract_) throw Failure("unknown contract `" + name + "` in " + spec_->feature);
  if (contract_->mode == "call") {
    throw Failure("contract `" + name + "` is a function: use contract(" + json(name).dump() + ")");
  }
}

Interface& Interface::base_url(const std::string& url) {
  options_["base_url"] = url;
  return *this;
}

Interface& Interface::directory(const std::string& path) {
  options_["directory"] = std::filesystem::absolute(path).string();
  return *this;
}

Interface& Interface::environment(const std::string& name,
                                  const std::optional<std::string>& value) {
  options_["environment"][name] = value ? json(*value) : json();
  return *this;
}

Interface& Interface::timeout(std::chrono::duration<double> limit) {
  options_["timeout"] = limit.count();
  return *this;
}

Answer Interface::use(const json& input) const {
  // `{}` reaches us as null: the input is always an object.
  json told = exchange(input.empty() ? json::object() : input);
  Answer answer;
  answer.outcome = told.at("outcome").get<std::string>();
  answer.observation = told.at("observation");
  if (told.at("error").is_string()) answer.error = told["error"].get<std::string>();
  answer.spec_ = spec_;
  answer.name_ = contract_->name;
  answer.talk_ = talk_;
  answer.number_ = talk_->unchecked(contract_->name);
  talk_->use(spec_->feature, contract_->name, answer.outcome);
  return answer;
}

json Interface::exchange(const json& input) const {
  if (contract_->mode != "deliver") {
    if (receive_) {
      throw talk_->problem("`" + contract_->name + "` is a " + contract_->kind +
                           " interface: sdd uses the real one, not a function");
    }
    return ask("exchange", {{"input", input}});
  }
  if (!receive_) {
    throw talk_->problem("`" + contract_->name + "`: give the code that reads the " +
                         contract_->kind + " with receive");
  }
  json prepared = ask("prepare", {{"input", input}});
  const json& given = prepared.at("given");
  Delivery delivery{given.value("path", ""), given.value("payload", json()),
                    given.value("headers", json::object())};
  Result<void> received;
  try {
    received = receive_(delivery);
  } catch (const std::exception& e) {
    received = Error{"", e.what()};
  } catch (...) {
    received = Error{"", "unknown exception"};
  }
  json judged = {{"refused", prepared.at("refused")}};
  if (!received.ok()) {
    const Error& error = received.error();
    // Without a code it is a crash, not a refusal.
    if (!error.code.empty() || error.detail.empty()) judged["error"] = error.code;
    judged["message"] = error.detail;
  }
  return ask("judge", judged);
}

json Interface::ask(const std::string& step, json request) const {
  request["contract"] = spec_->feature + ":" + contract_->name;
  request["options"] = options_;
  return talk_->ask(step, std::move(request));
}

}  // namespace sdd
