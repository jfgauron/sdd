//! Interface guard: uses a command, a server, a message or a file the way its user does.
//! sdd does the work, so that every language uses interfaces in the same way.

use std::fmt::{self, Debug};
use std::panic::{catch_unwind, resume_unwind, AssertUnwindSafe};
use std::path::Path;
use std::rc::Rc;
use std::sync::Arc;
use std::time::Duration;

use serde::Deserialize;
use serde_json::{json, Map, Value};

use crate::contract::absolute;
use crate::ir::{Contract, Spec};
use crate::runner::{coded, panic_message, Coded, Used};
use crate::session::{Talk, Told};
use crate::{ErrorCode, Failure};

/// What the code of the feature takes in: a consumed event (`payload`, `headers`) or a
/// file it reads (`path`).
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Delivery {
    pub path: String,
    pub payload: Value,
    pub headers: Map<String, Value>,
}

/// What an interface answered. Check it with [`expect`](Answer::expect).
#[derive(Clone)]
pub struct Answer {
    /// An exit code, an HTTP or gRPC status, `"data"`, `"accepted"`...
    pub outcome: String,
    /// The catalog ID of the error, if any.
    pub error: Option<String>,
    /// What came back: `"stdout"`, `"body"`, `"response"`, `"content"`...
    pub observation: Value,
    name: String,
    spec: Arc<Spec>,
    talk: Arc<Talk>,
    number: u64,
    /// The interface was not used, or it broke its contract.
    problem: Option<Failure>,
}

impl Answer {
    /// Require an outcome (`"409"`, `"NOT_FOUND"`) or an error of the catalog (`"ERR-002"`).
    pub fn expect(self, wanted: &str) -> Result<Self, Failure> {
        self.talk.checked(self.number);
        if let Some(problem) = self.problem {
            return Err(problem);
        }
        let got = if self.spec.errors.contains_key(wanted) {
            self.error.as_deref()
        } else {
            Some(self.outcome.as_str())
        };
        if got == Some(wanted) {
            return Ok(self);
        }
        Err(Failure::new(format!(
            "`{}`: expected {wanted}, got {self:?}",
            self.name
        )))
    }

    /// `Ok`, or the error of the catalog that the interface answered with. Return it from an
    /// authorization binding.
    pub fn result(&self) -> Result<(), Failure> {
        if let Some(problem) = &self.problem {
            return Err(problem.clone());
        }
        match &self.error {
            Some(id) => Err(Failure {
                message: format!("`{}`: got {self:?}", self.name),
                code: self.spec.errors[id].code.clone(),
            }),
            None => Ok(()),
        }
    }

    /// A text of the observation, such as `"stdout"` (empty if there is none).
    pub fn text(&self, name: &str) -> &str {
        self.observation[name].as_str().unwrap_or_default()
    }
}

impl Debug for Answer {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if let Some(problem) = &self.problem {
            return write!(f, "{problem}");
        }
        write!(f, "outcome {}", self.outcome)?;
        if let Some(id) = &self.error {
            write!(f, " ({id})")?;
        }
        write!(f, ": {}", self.observation)
    }
}

type Receiver<'a> = Rc<dyn Fn(&Delivery) -> Result<(), Coded> + 'a>;

/// Uses an interface and enforces its contract. Get one with `ctx.interface("name")`.
#[derive(Clone)]
pub struct Interface<'a> {
    name: String,
    contract: Contract,
    spec: Arc<Spec>,
    options: Map<String, Value>,
    receive: Option<Receiver<'a>>,
    used: Used,
    talk: Arc<Talk>,
}

impl<'a> Interface<'a> {
    pub(crate) fn new(
        spec: Arc<Spec>,
        name: &str,
        used: Used,
        talk: Arc<Talk>,
    ) -> Result<Self, String> {
        let contract = spec.contracts[name].clone();
        if contract.mode == "call" {
            return Err(format!(
                "contract `{name}` is a function: use contract({name:?})"
            ));
        }
        Ok(Interface {
            name: name.to_owned(),
            contract,
            spec,
            options: Map::new(),
            receive: None,
            used,
            talk,
        })
    }

    /// A server that the test started: `"http://host:port"`, or `"host:port"` for gRPC.
    /// Without it, sdd starts the server as `tests/wiring.yaml` says.
    pub fn base_url(self, url: &str) -> Self {
        self.option("base_url", json!(url))
    }

    /// Where the program works (default: a new directory for each test). For a file, it
    /// stands for the project directory, `~` and `/`.
    pub fn directory(self, path: impl AsRef<Path>) -> Self {
        self.option("directory", absolute(path.as_ref()))
    }

    /// Set a variable in the environment of a command.
    pub fn env(self, name: &str, value: &str) -> Self {
        self.variable(name, json!(value))
    }

    /// Remove a variable from the environment of a command.
    pub fn env_remove(self, name: &str) -> Self {
        self.variable(name, Value::Null)
    }

    /// How long to wait for the command or the server (default 60 seconds).
    pub fn timeout(self, limit: Duration) -> Self {
        self.option("timeout", json!(limit.as_secs_f64()))
    }

    /// Set the code that takes in what the feature reads: a consumed event or a file. An
    /// error is the outcome `"rejected"`.
    pub fn receive<E, F>(mut self, f: F) -> Self
    where
        E: ErrorCode + Debug,
        F: Fn(&Delivery) -> Result<(), E> + 'a,
    {
        self.receive = Some(Rc::new(move |delivery| f(delivery).map_err(coded)));
        self
    }

    /// Use the interface once. `input` is what the user gives: the arguments and options of
    /// a command, or the `path`, `query`, `headers` and `body` of a request... An outcome
    /// that the contract does not declare, or one that is not as declared, fails the test.
    /// Check the answer: `ctx.interface("greet").call(input).expect("0")?`.
    #[must_use = "check it with .expect(...)"]
    pub fn call(&self, input: Value) -> Answer {
        let (told, problem) = match self.try_call(input) {
            Ok(told) => (told, None),
            Err(problem) => (Told::default(), Some(problem)),
        };
        let number = match problem {
            None => {
                (self.used)(&told.outcome);
                self.talk.answered(&self.name)
            }
            Some(_) => 0, // the test fails already
        };
        Answer {
            outcome: told.outcome,
            error: told.error,
            observation: told.observation,
            name: self.name.clone(),
            spec: self.spec.clone(),
            talk: self.talk.clone(),
            number,
            problem,
        }
    }

    fn try_call(&self, input: Value) -> Result<Told, Failure> {
        let input = if input.is_null() { json!({}) } else { input };
        let kind = &self.contract.kind;
        match (&self.receive, self.contract.mode.as_str()) {
            (Some(receive), "deliver") => {
                let alone = self.talk.alone();
                let prepared = self.ask("prepare", json!({ "input": input }))?;
                let result = catch_unwind(AssertUnwindSafe(|| receive(&prepared.given)));
                let mut judged = json!({ "refused": prepared.refused });
                match &result {
                    Ok(Ok(())) => {}
                    Ok(Err((code, message))) => {
                        if !code.is_empty() {
                            judged["error"] = code.as_str().into();
                        }
                        judged["message"] = message.as_str().into();
                    }
                    Err(panic) => judged["message"] = panic_message(panic).into(),
                }
                let told = self.ask("judge", judged);
                drop(alone);
                if let Err(panic) = result {
                    resume_unwind(panic);
                }
                told
            }
            (None, "deliver") => Err(self.talk.problem(format!(
                "`{}`: give the code that reads the {kind} with receive",
                self.name
            ))),
            (Some(_), _) => Err(self.talk.problem(format!(
                "`{}` is a {kind} interface: sdd uses the real one, not a function",
                self.name
            ))),
            (None, _) => self.ask("exchange", json!({ "input": input })),
        }
    }

    fn option(mut self, name: &str, value: Value) -> Self {
        self.options.insert(name.to_owned(), value);
        self
    }

    fn variable(mut self, name: &str, value: Value) -> Self {
        self.options
            .entry("environment")
            .or_insert_with(|| json!({}))[name] = value;
        self
    }

    fn ask(&self, step: &str, mut request: Value) -> Result<Told, Failure> {
        request["contract"] = format!("{}:{}", self.spec.feature, self.name).into();
        request["options"] = self.options.clone().into();
        self.talk.ask(step, request)
    }
}
