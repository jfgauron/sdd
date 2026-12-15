//! The spec document produced by `sdd export` (the "IR"). The Python core validates
//! specs; this side only reads what it needs.

use indexmap::IndexMap;
use serde::Deserialize;
use serde_json::{Map, Value};

pub const IR_VERSION: u32 = 2;

#[derive(Debug, Clone, Deserialize)]
pub struct Ir {
    pub sdd_ir: u32,
    pub specs: Vec<SpecEntry>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SpecEntry {
    pub source: String,
    pub spec: Spec,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Spec {
    pub feature: String,
    pub title: String,
    #[serde(default)]
    pub requirements: IndexMap<String, Requirement>,
    #[serde(default)]
    pub contracts: IndexMap<String, Contract>,
    #[serde(default)]
    pub rules: IndexMap<String, Rule>,
    #[serde(default)]
    pub states: IndexMap<String, StateMachineSpec>,
    #[serde(default)]
    pub errors: IndexMap<String, ErrorDef>,
    #[serde(default)]
    pub security: Security,
    #[serde(default)]
    pub performance: IndexMap<String, Budget>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Requirement {
    pub title: String,
    #[serde(default)]
    pub side_effects: Option<SideEffects>,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct SideEffects {
    #[serde(default)]
    pub db: IndexMap<String, Value>,
    #[serde(default)]
    pub events: Vec<EventEffect>,
    #[serde(default)]
    pub external_calls: Vec<ExternalCall>,
    #[serde(default)]
    pub cache_set: Vec<String>,
    #[serde(default)]
    pub cache_invalidated: Vec<String>,
}

/// How many times an event or call must happen: `Some(n)` exactly, `None` at least once
/// (the spec's `any`).
pub type Count = Option<u64>;

#[derive(Debug, Clone, Deserialize)]
pub struct EventEffect {
    pub name: String,
    pub count: Count,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ExternalCall {
    pub service: String,
    pub operation: String,
    pub count: Count,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Contract {
    pub input: Value,
    #[serde(default)]
    pub output: Option<Value>,
    #[serde(default)]
    pub raises: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Rule {
    pub title: String,
    pub inputs: Vec<String>,
    pub outputs: Vec<String>,
    pub decision_table: Vec<Map<String, Value>>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct StateMachineSpec {
    pub initial: Vec<String>,
    pub transitions: IndexMap<String, Vec<String>>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ErrorDef {
    pub title: String,
    pub code: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct Security {
    #[serde(default)]
    pub authz: IndexMap<String, Vec<String>>,
    #[serde(default)]
    pub denied_error: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Budget {
    #[serde(default)]
    pub p50_ms: Option<f64>,
    #[serde(default)]
    pub p95_ms: Option<f64>,
    #[serde(default)]
    pub p99_ms: Option<f64>,
    #[serde(default)]
    pub throughput_rps: Option<f64>,
}

impl Spec {
    /// The catalog ID for an error code (`"CART_EMPTY"`) or an ID (`"ERR-001"`).
    pub fn error_id_for(&self, code: &str) -> Option<&str> {
        self.errors
            .iter()
            .find(|(id, error)| error.code == code || id.as_str() == code)
            .map(|(id, _)| id.as_str())
    }

    pub fn error_matches(&self, error_id: &str, code: &str) -> bool {
        self.errors
            .get(error_id)
            .is_some_and(|error| error.code == code || error_id == code)
    }
}
