//! Rust runtime for sdd specs.
//!
//! Specs are written in YAML and validated by the `sdd` CLI; this crate reads them
//! (through `sdd export`) and turns them into tests. Use it as the `main` of a test
//! target with `harness = false`:
//!
//! ```toml
//! [[test]]
//! name = "spec"
//! path = "tests/spec.rs"
//! harness = false
//! ```
//!
//! ```ignore
//! fn main() -> std::process::ExitCode {
//!     sdd::Runner::new()
//!         .specs(&["spec"])
//!         .strict(true)
//!         .rule("BR-001", |row| approve(row.get("total_cents")).map(|s| sdd::json!({ "status": s })))
//!         .state_machine("order", OrderLifecycle)
//!         .performance("place_order", || { let svc = setup(); move || { svc.place_order(..); } })
//!         .authorization("place_order", |role, ctx| place_as(role, ctx))
//!         .test("FR-001", "place_order_for_in_stock_items", place_order_for_in_stock_items)
//!         .run()
//! }
//! ```
//!
//! Errors are matched to the spec's error catalog by code: return `Result<_, &str>`
//! holding the error's `code` (e.g. `"CART_EMPTY"`), or implement [`ErrorCode`].

mod contract;
mod gate;
mod interface;
pub mod ir;
mod observe;
mod pool;
mod runner;
mod session;

use std::fmt;

pub use contract::ContractGuard;
pub use interface::{Answer, Delivery, Interface};
pub use libtest_mimic::Arguments;
pub use runner::{context, CoverageLine, Outcome, Report, Row, Runner, TestContext};
pub use serde_json::{json, Value};
pub use session::{Received, Service};

/// What registered tests return; `?` works with [`Failure`] and other errors.
pub type TestResult = Result<(), Box<dyn std::error::Error>>;

/// A spec violation found by a guard, or an error of the catalog that a guard passes on.
#[derive(Clone, PartialEq)]
pub struct Failure {
    message: String,
    code: String, // empty for a violation
}

impl Failure {
    pub(crate) fn new(message: impl Into<String>) -> Self {
        Failure {
            message: message.into(),
            code: String::new(),
        }
    }
}

impl fmt::Display for Failure {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

/// The message as it is, for `unwrap`.
impl fmt::Debug for Failure {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

impl ErrorCode for Failure {
    fn error_code(&self) -> &str {
        &self.code
    }
}

impl std::error::Error for Failure {}

/// How an error maps to the spec's error catalog: its `code` (e.g. `"CART_EMPTY"`) or
/// ID (`"ERR-001"`). Implemented for `&str` and `String`, so `.map_err(|e| e.code())`
/// is enough when your error type has a `code()` method.
pub trait ErrorCode {
    fn error_code(&self) -> &str;
}

impl ErrorCode for &str {
    fn error_code(&self) -> &str {
        self
    }
}

impl ErrorCode for String {
    fn error_code(&self) -> &str {
        self
    }
}

/// Binds a spec state machine to your code. Every (from, to) pair is tried: allowed
/// transitions must succeed, all others must fail without changing the state.
pub trait StateMachine {
    type Entity;
    type Error: fmt::Debug;

    /// An entity in `state`.
    fn start(&self, state: &str) -> Self::Entity;
    /// Attempt the transition; return an error if it is refused.
    fn apply(&self, entity: &mut Self::Entity, target: &str) -> Result<(), Self::Error>;
    /// The entity's current state.
    fn state_of(&self, entity: &Self::Entity) -> String;
}
