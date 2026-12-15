//! Contract guard: validates inputs, outputs and errors against a spec contract.

use std::fmt::Debug;
use std::sync::Arc;

use serde::Serialize;
use serde_json::Value;

use crate::ir::{Contract, Spec};
use crate::{ErrorCode, Failure};

/// Calls an implementation and enforces its contract. Get one with `ctx.contract("name")`.
pub struct ContractGuard {
    name: String,
    contract: Contract,
    spec: Arc<Spec>,
}

impl ContractGuard {
    pub(crate) fn new(spec: Arc<Spec>, name: &str) -> Result<Self, Failure> {
        let contract = spec
            .contracts
            .get(name)
            .cloned()
            .ok_or_else(|| Failure(format!("unknown contract `{name}` in {}", spec.feature)))?;
        Ok(ContractGuard {
            name: name.to_owned(),
            contract,
            spec,
        })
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
        self.check_input(input)?;
        match f(input) {
            Ok(value) => {
                if let Some(schema) = &self.contract.output {
                    validate(
                        schema,
                        &to_json(&value, "output")?,
                        &format!("{} output", self.name),
                    )?;
                }
                Ok(value)
            }
            Err(error) => {
                let id = self.declared(&error)?;
                Err(Failure(format!(
                    "`{}` failed with {id} ({}): {error:?}",
                    self.name,
                    error.error_code()
                )))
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
            .ok_or_else(|| Failure(format!("unknown error {error_id}")))?;
        self.check_input(input)?;
        match f(input) {
            Ok(_) => Err(Failure(format!(
                "expected {error_id} ({}), but `{}` succeeded",
                expected.code, self.name
            ))),
            Err(error) => {
                let id = self.declared(&error)?;
                if id == error_id {
                    Ok(())
                } else {
                    Err(Failure(format!(
                        "expected {error_id} ({}), got {id} ({}): {error:?}",
                        expected.code,
                        error.error_code()
                    )))
                }
            }
        }
    }

    fn check_input<I: Serialize>(&self, input: &I) -> Result<(), Failure> {
        validate(
            &self.contract.input,
            &to_json(input, "input")?,
            &format!("{} input", self.name),
        )
    }

    fn declared<E: ErrorCode + Debug>(&self, error: &E) -> Result<String, Failure> {
        let code = error.error_code();
        let id = self.spec.error_id_for(code).ok_or_else(|| {
            Failure(format!(
                "`{}` returned error code {code:?} ({error:?}), which is not in the spec's error catalog",
                self.name
            ))
        })?;
        if !self.contract.raises.iter().any(|r| r == id) {
            return Err(Failure(format!(
                "`{}` returned {id} ({code}), which the contract does not declare in raises",
                self.name
            )));
        }
        Ok(id.to_owned())
    }
}

fn to_json<T: Serialize>(value: &T, what: &str) -> Result<Value, Failure> {
    serde_json::to_value(value).map_err(|e| Failure(format!("cannot serialize {what}: {e}")))
}

/// Validate `instance` against a JSON Schema (formats included).
pub fn validate(schema: &Value, instance: &Value, what: &str) -> Result<(), Failure> {
    let validator = jsonschema::options()
        .should_validate_formats(true)
        .build(schema)
        .map_err(|e| Failure(format!("{what}: invalid schema: {e}")))?;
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
    Err(Failure(format!(
        "{what} violates its schema:\n  - {}",
        problems.join("\n  - ")
    )))
}
