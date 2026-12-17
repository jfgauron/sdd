//! Contract guard: validates inputs, outputs and errors against a spec contract.

use std::fmt::Debug;
use std::panic::{catch_unwind, resume_unwind, AssertUnwindSafe};
use std::path::Path;
use std::sync::Arc;

use serde::Serialize;
use serde_json::{json, Map, Value};

use crate::ir::{Contract, Spec};
use crate::runner::Used;
use crate::session::Talk;
use crate::{ErrorCode, Failure};

/// Calls an implementation and enforces its contract. Get one with `ctx.contract("name")`.
pub struct ContractGuard {
    name: String,
    contract: Contract,
    spec: Arc<Spec>,
    options: Map<String, Value>,
    used: Used,
    talk: Arc<Talk>,
}

impl ContractGuard {
    pub(crate) fn new(
        spec: Arc<Spec>,
        name: &str,
        used: Used,
        talk: Arc<Talk>,
    ) -> Result<Self, String> {
        let contract = spec.contracts[name].clone();
        if contract.mode != "call" {
            return Err(format!(
                "contract `{name}` is a {} interface, not a function: use interface({name:?})",
                contract.kind
            ));
        }
        Ok(ContractGuard {
            name: name.to_owned(),
            contract,
            spec,
            options: Map::new(),
            used,
            talk,
        })
    }

    /// The directory that the code works in: its files are compared with the spec by their
    /// names there. The default is a new directory of sdd.
    pub fn directory(mut self, path: impl AsRef<Path>) -> Self {
        self.options
            .insert("directory".into(), absolute(path.as_ref()));
        self
    }

    /// Validate `input`, call `f(&input)`, validate its output. An error result fails
    /// the test (use `expect_error` when an error is expected).
    pub fn call<I, T, E, F>(&self, input: &I, f: F) -> Result<T, Failure>
    where
        I: Serialize,
        T: Serialize,
        E: ErrorCode + Debug,
        F: FnOnce(&I) -> Result<T, E>,
    {
        match self.run(input, f)? {
            Ok(value) => {
                if let Some(schema) = &self.contract.output {
                    self.validate(schema, &value, "output")?;
                }
                Ok(value)
            }
            Err(error) => {
                let id = self.declared(&error)?;
                let code = error.error_code();
                Err(Failure {
                    message: format!("`{}` failed with {id} ({code}): {error:?}", self.name),
                    code: code.to_owned(),
                })
            }
        }
    }

    /// Validate `input`, call `f(&input)`, and require it to fail with `error_id`.
    pub fn expect_error<I, T, E, F>(&self, error_id: &str, input: &I, f: F) -> Result<(), Failure>
    where
        I: Serialize,
        E: ErrorCode + Debug,
        F: FnOnce(&I) -> Result<T, E>,
    {
        let expected = self
            .spec
            .errors
            .get(error_id)
            .ok_or_else(|| Failure::new(format!("unknown error {error_id}")))?;
        match self.run(input, f)? {
            Ok(_) => Err(Failure::new(format!(
                "expected {error_id} ({}), but `{}` succeeded",
                expected.code, self.name
            ))),
            Err(error) => {
                let id = self.declared(&error)?;
                if id == error_id {
                    Ok(())
                } else {
                    Err(Failure::new(format!(
                        "expected {error_id} ({}), got {id} ({}): {error:?}",
                        expected.code,
                        error.error_code()
                    )))
                }
            }
        }
    }

    /// Call `f` while sdd looks at what leaves the process.
    fn run<I, T, E, F>(&self, input: &I, f: F) -> Result<Result<T, E>, Failure>
    where
        I: Serialize,
        F: FnOnce(&I) -> Result<T, E>,
    {
        self.validate(&self.contract.input, input, "input")?;
        (self.used)("");
        let contract = format!("{}:{}", self.spec.feature, self.name);
        let asked = json!({ "contract": contract, "options": self.options });
        let mut end = asked.clone();
        let alone = self.talk.alone();
        self.talk.ask("begin", asked)?;
        let result = catch_unwind(AssertUnwindSafe(|| f(input)));
        end["failed"] = (!matches!(result, Ok(Ok(_)))).into();
        let ended = self.talk.ask("end", end);
        drop(alone);
        let result = result.unwrap_or_else(|panic| resume_unwind(panic));
        ended?;
        Ok(result)
    }

    fn validate<T: Serialize>(&self, schema: &Value, value: &T, what: &str) -> Result<(), Failure> {
        serde_json::to_value(value)
            .map_err(|e| format!("cannot serialize {what}: {e}"))
            .and_then(|value| validate(schema, &value, &format!("{} {what}", self.name)))
            .map_err(|problem| self.talk.problem(problem))
    }

    fn declared<E: ErrorCode + Debug>(&self, error: &E) -> Result<String, Failure> {
        let code = error.error_code();
        let id = self.spec.error_id_for(code).ok_or_else(|| {
            self.talk.problem(format!(
                "`{}` returned error code {code:?} ({error:?}), which is not in the spec's error catalog",
                self.name
            ))
        })?;
        if !self.contract.raises.iter().any(|r| r == id) {
            return Err(self.talk.problem(format!(
                "`{}` returned {id} ({code}), which the contract does not declare in raises",
                self.name
            )));
        }
        Ok(id.to_owned())
    }
}

/// The option `directory`.
pub(crate) fn absolute(path: &Path) -> Value {
    let path = std::path::absolute(path).unwrap_or_else(|e| panic!("directory {path:?}: {e}"));
    json!(path)
}

/// Validate `instance` against a JSON Schema (formats included).
fn validate(schema: &Value, instance: &Value, what: &str) -> Result<(), String> {
    let validator = jsonschema::options()
        .should_validate_formats(true)
        .build(schema)
        .map_err(|e| format!("{what}: invalid schema: {e}"))?;
    let mut problems: Vec<String> = validator
        .iter_errors(instance)
        .map(|e| {
            let path = e.instance_path().to_string();
            let path = path.trim_start_matches('/');
            format!("{}: {e}", if path.is_empty() { "<root>" } else { path })
        })
        .collect();
    if problems.is_empty() {
        return Ok(());
    }
    problems.sort();
    Err(format!(
        "{what} violates its schema:\n  - {}",
        problems.join("\n  - ")
    ))
}
