//! The test runner: generated tests, registered tests, coverage and strict mode.

use std::collections::BTreeMap;
use std::fmt::Debug;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::PathBuf;
use std::process::{Command, ExitCode};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use libtest_mimic::{Arguments, Failed, Trial};
use serde::de::DeserializeOwned;
use serde_json::{Map, Value};

use crate::contract::ContractGuard;
use crate::effects::{auto_verify, compare, Effects};
use crate::ir::{Ir, SideEffects, Spec, StateMachineSpec, IR_VERSION};
use crate::{ErrorCode, StateMachine, TestResult};

type Coded = (String, String); // (error code, debug text)
type RuleFn = Arc<dyn Fn(&Row) -> Result<Value, Coded> + Send + Sync>;
type StateFn = Arc<dyn Fn(&str, &StateMachineSpec, &str) -> Result<(), String> + Send + Sync>;
type PerfFn = Arc<dyn Fn() -> Box<dyn FnMut()> + Send + Sync>;
type AuthzFn = Arc<dyn Fn(&str, &Effects) -> Result<(), Coded> + Send + Sync>;
type TestFn = Arc<dyn Fn(&TestContext) -> TestResult + Send + Sync>;

/// (feature, kind, name); kind is requirement | rule | state | performance | authorization
type CoverageKey = (String, &'static str, String);

/// One decision-table row's inputs.
pub struct Row {
    case: String,
    values: Map<String, Value>,
}

impl Row {
    /// The input `name`, converted to `T`. Panics (failing the test) if it does not fit.
    pub fn get<T: DeserializeOwned>(&self, name: &str) -> T {
        let value = self
            .values
            .get(name)
            .unwrap_or_else(|| panic!("{}: no input named `{name}`", self.case));
        serde_json::from_value(value.clone()).unwrap_or_else(|e| {
            panic!(
                "{}: input `{name}` = {value} has the wrong type: {e}",
                self.case
            )
        })
    }

    pub fn value(&self, name: &str) -> Option<&Value> {
        self.values.get(name)
    }
}

/// What a registered test gets: the effects recorder and contract guards.
pub struct TestContext {
    index: Arc<Index>,
    effects: Effects,
    feature: Option<usize>,
}

impl TestContext {
    /// The test's side-effect recorder (clones share one recording).
    pub fn effects(&self) -> Effects {
        self.effects.clone()
    }

    /// A guard enforcing contract `name` (`"place_order"` or `"feature:place_order"`).
    pub fn contract(&self, name: &str) -> ContractGuard {
        let (spec, id) = self
            .index
            .resolve_in(name, "contracts", self.feature)
            .unwrap_or_else(|e| panic!("{e}"));
        ContractGuard::new(self.index.specs[spec].1.clone(), &id).unwrap_or_else(|e| panic!("{e}"))
    }
}

/// Outcome of one test.
#[derive(Debug, Clone, PartialEq)]
pub enum Outcome {
    Passed,
    Failed(String),
    Skipped(String),
}

/// Coverage status of one spec item.
#[derive(Debug, Clone)]
pub struct CoverageLine {
    pub feature: String,
    pub item: String,
    pub status: &'static str,
    pub detail: String,
}

/// The result of a run.
#[derive(Debug, Clone, Default)]
pub struct Report {
    pub outcomes: BTreeMap<String, Outcome>,
    pub coverage: Vec<CoverageLine>,
    pub tests_failed: bool,
    pub strict_failed: bool,
}

impl Report {
    pub fn exit_code(&self) -> ExitCode {
        if self.tests_failed || self.strict_failed {
            ExitCode::from(101)
        } else {
            ExitCode::SUCCESS
        }
    }

    pub fn outcome(&self, test: &str) -> Option<&Outcome> {
        self.outcomes.get(test)
    }
}

/// Builds and runs the spec tests. Use it as the `main` of a `harness = false` test.
pub struct Runner {
    spec_paths: Vec<String>,
    strict: bool,
    perf_runs: usize,
    ir: Option<Ir>,
    rules: Vec<(String, RuleFn)>,
    states: Vec<(String, StateFn)>,
    performance: Vec<(String, PerfFn)>,
    authorization: Vec<(String, AuthzFn)>,
    tests: Vec<(Vec<String>, String, TestFn)>,
}

impl Default for Runner {
    fn default() -> Self {
        Self::new()
    }
}

impl Runner {
    pub fn new() -> Self {
        Runner {
            spec_paths: vec!["spec".into()],
            strict: false,
            perf_runs: 30,
            ir: None,
            rules: vec![],
            states: vec![],
            performance: vec![],
            authorization: vec![],
            tests: vec![],
        }
    }

    /// Spec files or directories, relative to the crate root (default: `["spec"]`).
    pub fn specs(mut self, paths: &[&str]) -> Self {
        self.spec_paths = paths.iter().map(|p| p.to_string()).collect();
        self
    }

    /// Use an already exported spec document instead of running `sdd export`.
    pub fn with_ir_json(mut self, json: &str) -> Result<Self, String> {
        self.ir =
            Some(serde_json::from_str(json).map_err(|e| format!("invalid spec document: {e}"))?);
        Ok(self)
    }

    /// Fail the run when a spec item has no passing test (not enforced on filtered runs).
    pub fn strict(mut self, strict: bool) -> Self {
        self.strict = strict;
        self
    }

    /// Timed runs per performance budget (default 30).
    pub fn perf_runs(mut self, runs: usize) -> Self {
        self.perf_runs = runs.max(1);
        self
    }

    /// Bind a business rule: called once per decision-table row with that row's inputs.
    /// Return `Ok(json!({...outputs}))`, or the error the row expects.
    pub fn rule<E, F>(mut self, id: &str, f: F) -> Self
    where
        E: ErrorCode + Debug,
        F: Fn(&Row) -> Result<Value, E> + Send + Sync + 'static,
    {
        let f: RuleFn =
            Arc::new(move |row| f(row).map_err(|e| (e.error_code().to_owned(), format!("{e:?}"))));
        self.rules.push((id.to_owned(), f));
        self
    }

    /// Bind a state machine: every (from, to) pair is tried.
    pub fn state_machine<M>(mut self, name: &str, machine: M) -> Self
    where
        M: StateMachine + Send + Sync + 'static,
    {
        let f: StateFn =
            Arc::new(move |name, spec, source| check_state(&machine, name, spec, source));
        self.states.push((name.to_owned(), f));
        self
    }

    /// Bind a performance budget: `factory` does the setup and returns the code to time.
    pub fn performance<F, W>(mut self, contract: &str, factory: F) -> Self
    where
        F: Fn() -> W + Send + Sync + 'static,
        W: FnMut() + 'static,
    {
        let f: PerfFn = Arc::new(move || Box::new(factory()) as Box<dyn FnMut()>);
        self.performance.push((contract.to_owned(), f));
        self
    }

    /// Bind the authorization matrix for a contract: `f(role, effects)` calls it as `role`
    /// with otherwise valid inputs. Wire `effects` into your test doubles: a refused call
    /// must leave it empty.
    pub fn authorization<E, F>(mut self, contract: &str, f: F) -> Self
    where
        E: ErrorCode + Debug,
        F: Fn(&str, &Effects) -> Result<(), E> + Send + Sync + 'static,
    {
        let f: AuthzFn = Arc::new(move |role, effects| {
            f(role, effects).map_err(|e| (e.error_code().to_owned(), format!("{e:?}")))
        });
        self.authorization.push((contract.to_owned(), f));
        self
    }

    /// Register a test that verifies one spec item (e.g. `"FR-001"`).
    pub fn test<F>(self, id: &str, name: &str, f: F) -> Self
    where
        F: Fn(&TestContext) -> TestResult + Send + Sync + 'static,
    {
        self.test_for(&[id], name, f)
    }

    /// Register a test that verifies several spec items.
    ///
    /// If it passes without calling `verify()` or `assert_none()` on its effects, the
    /// recording is checked against each of its requirements that declares side effects.
    pub fn test_for<F>(mut self, ids: &[&str], name: &str, f: F) -> Self
    where
        F: Fn(&TestContext) -> TestResult + Send + Sync + 'static,
    {
        let ids = ids.iter().map(|id| id.to_string()).collect();
        self.tests.push((ids, name.to_owned(), Arc::new(f)));
        self
    }

    /// Run with the command-line arguments (`cargo test` filters work) and exit.
    pub fn run(self) -> ExitCode {
        match self.execute(Arguments::from_args()) {
            Ok(report) => report.exit_code(),
            Err(message) => {
                eprintln!("sdd: {message}");
                ExitCode::from(2)
            }
        }
    }

    /// Run and return the report (`Err` for configuration problems such as unknown IDs).
    pub fn execute(self, args: Arguments) -> Result<Report, String> {
        let ir = match self.ir {
            Some(ir) => ir,
            None => load_ir(&self.spec_paths)?,
        };
        if ir.sdd_ir != IR_VERSION {
            return Err(format!(
                "spec document version {} is not supported (expected {IR_VERSION}); \
                 use the sdd CLI that matches this crate",
                ir.sdd_ir
            ));
        }
        let index = Arc::new(Index {
            specs: ir
                .specs
                .into_iter()
                .map(|e| (e.source, Arc::new(e.spec)))
                .collect(),
        });
        let mut problems = Vec::new();

        let mut rules = BTreeMap::new();
        for (id, f) in self.rules {
            match index.resolve_in(&id, "rules", None) {
                Ok(key) => drop(rules.insert(key, f)),
                Err(e) => problems.push(format!(".rule({id:?}): {e}")),
            }
        }
        let mut states = BTreeMap::new();
        for (name, f) in self.states {
            match index.resolve_in(&name, "states", None) {
                Ok(key) => drop(states.insert(key, f)),
                Err(e) => problems.push(format!(".state_machine({name:?}): {e}")),
            }
        }
        let mut perf = BTreeMap::new();
        for (name, f) in self.performance {
            match index.resolve_in(&name, "performance", None) {
                Ok(key) => drop(perf.insert(key, f)),
                Err(e) => problems.push(format!(".performance({name:?}): {e}")),
            }
        }
        let mut authz = BTreeMap::new();
        for (name, f) in self.authorization {
            match index.resolve_in(&name, "contracts", None) {
                Ok(key) => drop(authz.insert(key, f)),
                Err(e) => problems.push(format!(".authorization({name:?}): {e}")),
            }
        }

        let outcomes: Arc<Mutex<BTreeMap<String, Outcome>>> = Arc::default();
        let mut covers: BTreeMap<String, Vec<CoverageKey>> = BTreeMap::new();
        let mut trials = Vec::new();
        let mut add =
            |name: String, keys: Vec<CoverageKey>, body: Option<Body>, skip: Option<String>| {
                covers.insert(name.clone(), keys);
                trials.push(match (body, skip) {
                    (Some(body), _) => trial(name, body, outcomes.clone()),
                    (None, reason) => {
                        let reason = reason.unwrap_or_default();
                        outcomes
                            .lock()
                            .unwrap()
                            .insert(name.clone(), Outcome::Skipped(reason));
                        Trial::test(name, || Ok(())).with_ignored_flag(true)
                    }
                });
            };

        for (spec_i, (_, spec)) in index.specs.iter().enumerate() {
            let feature = spec.feature.clone();
            for (rule_id, rule) in &spec.rules {
                let binding = rules.get(&(spec_i, rule_id.clone())).cloned();
                for row in 1..=rule.decision_table.len() {
                    let key = (feature.clone(), "rule", rule_id.clone());
                    let name = format!("{feature}::{rule_id}[{row}]");
                    let skip = missing_binding("rule", rule_id);
                    let (spec, rule_id) = (spec.clone(), rule_id.clone());
                    let body = binding.clone().map(|f| -> Body {
                        Box::new(move || check_rule_row(&spec, &rule_id, row, &f))
                    });
                    add(name, vec![key], body, Some(skip));
                }
            }
            for (machine, transitions) in &spec.states {
                let binding = states.get(&(spec_i, machine.clone())).cloned();
                for source in transitions.transitions.keys() {
                    let key = (feature.clone(), "state", machine.clone());
                    let name = format!("{feature}::{machine}[{source}]");
                    let (machine, transitions, source) =
                        (machine.clone(), transitions.clone(), source.clone());
                    let skip = missing_binding("state_machine", &machine);
                    let body = binding
                        .clone()
                        .map(|f| -> Body { Box::new(move || f(&machine, &transitions, &source)) });
                    add(name, vec![key], body, Some(skip));
                }
            }
            for (contract, budget) in &spec.performance {
                let key = (feature.clone(), "performance", contract.clone());
                let name = format!("{feature}::{contract}[performance]");
                let latency = [budget.p50_ms, budget.p95_ms, budget.p99_ms]
                    .iter()
                    .any(Option::is_some);
                let binding = perf.get(&(spec_i, contract.clone())).cloned();
                let skip = if latency {
                    missing_binding("performance", contract)
                } else {
                    "throughput budgets need a load test; only latency is checked here".into()
                };
                let (budget, contract_name, runs) =
                    (budget.clone(), contract.clone(), self.perf_runs);
                let body = binding.filter(|_| latency).map(|f| -> Body {
                    Box::new(move || check_performance(&contract_name, &budget, &f, runs))
                });
                add(name, vec![key], body, Some(skip));
            }
            if !spec.security.authz.is_empty() {
                for contract in spec.contracts.keys() {
                    let binding = authz.get(&(spec_i, contract.clone())).cloned();
                    for role in spec.security.authz.keys() {
                        let key = (feature.clone(), "authorization", contract.clone());
                        let name = format!("{feature}::{contract}[as-{role}]");
                        let (spec, contract, role) = (spec.clone(), contract.clone(), role.clone());
                        let skip = missing_binding("authorization", &contract);
                        let body = binding.clone().map(|f| -> Body {
                            Box::new(move || check_authorization(&spec, &contract, &role, &f))
                        });
                        add(name, vec![key], body, Some(skip));
                    }
                }
            }
        }

        for (ids, name, f) in self.tests {
            let mut keys = Vec::new();
            let mut requirements = Vec::new();
            let mut declared = Vec::new();
            let mut feature = None;
            for id in &ids {
                match index.resolve(id) {
                    Ok((spec_i, item)) => {
                        let spec = &index.specs[spec_i].1;
                        feature = Some(spec_i);
                        if let Some(kind) = coverage_kind(spec, &item) {
                            keys.push((spec.feature.clone(), kind, item.clone()));
                        }
                        if let Some(requirement) = spec.requirements.get(&item) {
                            requirements.push(format!("{}:{item}", spec.feature));
                            declared.push((item.clone(), requirement.side_effects.clone()));
                        }
                    }
                    Err(e) => problems.push(format!(".test({id:?}, {name:?}): {e}")),
                }
            }
            let default = if requirements.len() == 1 {
                requirements.pop()
            } else {
                None
            };
            let index = index.clone();
            let body: Body = Box::new(move || {
                let resolver_index = index.clone();
                let resolver = Arc::new(
                    move |r: &str| -> Result<(String, Option<SideEffects>), String> {
                        let (spec_i, id) = resolver_index.resolve_in(r, "requirements", None)?;
                        let side_effects = resolver_index.specs[spec_i].1.requirements[&id]
                            .side_effects
                            .clone();
                        Ok((id, side_effects))
                    },
                );
                let ctx = TestContext {
                    index: index.clone(),
                    effects: Effects::for_test(resolver, default.clone()),
                    feature,
                };
                f(&ctx).map_err(|e| e.to_string())?;
                auto_verify(&ctx.effects, &declared).map_err(|e| e.to_string())
            });
            add(name, keys, Some(body), None);
        }
        drop(add);

        if !problems.is_empty() {
            return Err(format!(
                "invalid spec references:\n  {}",
                problems.join("\n  ")
            ));
        }

        let partial = args.filter.is_some() || !args.skip.is_empty() || args.ignored;
        let list_only = args.list;
        let conclusion = libtest_mimic::run(&args, trials);
        let mut report = Report {
            outcomes: outcomes.lock().unwrap().clone(),
            tests_failed: conclusion.has_failed(),
            ..Report::default()
        };
        if list_only {
            return Ok(report);
        }
        report.coverage = coverage(&index, &covers, &report.outcomes);
        let uncovered = report.coverage.iter().any(|line| line.status != "passed");
        report.strict_failed = self.strict && !partial && !report.tests_failed && uncovered;
        print_coverage(&index, &report, self.strict && partial);
        Ok(report)
    }
}

type Body = Box<dyn FnOnce() -> Result<(), String> + Send>;

fn trial(name: String, body: Body, outcomes: Arc<Mutex<BTreeMap<String, Outcome>>>) -> Trial {
    let key = name.clone();
    Trial::test(name, move || {
        let result = match catch_unwind(AssertUnwindSafe(body)) {
            Ok(result) => result,
            Err(panic) => Err(panic_message(&panic)),
        };
        let outcome = match &result {
            Ok(()) => Outcome::Passed,
            Err(message) => Outcome::Failed(message.clone()),
        };
        outcomes
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(key, outcome);
        result.map_err(Failed::from)
    })
}

fn panic_message(panic: &Box<dyn std::any::Any + Send>) -> String {
    if let Some(s) = panic.downcast_ref::<&str>() {
        format!("panicked: {s}")
    } else if let Some(s) = panic.downcast_ref::<String>() {
        format!("panicked: {s}")
    } else {
        "panicked".into()
    }
}

fn missing_binding(method: &str, name: &str) -> String {
    format!("no binding: register one with .{method}({name:?}, ...)")
}

fn coverage_kind(spec: &Spec, id: &str) -> Option<&'static str> {
    if spec.requirements.contains_key(id) {
        Some("requirement")
    } else if spec.rules.contains_key(id) {
        Some("rule")
    } else if spec.states.contains_key(id) {
        Some("state")
    } else {
        None
    }
}

fn coverage_keys(index: &Index) -> Vec<CoverageKey> {
    let mut keys = Vec::new();
    for (_, spec) in &index.specs {
        let f = &spec.feature;
        keys.extend(
            spec.requirements
                .keys()
                .map(|k| (f.clone(), "requirement", k.clone())),
        );
        keys.extend(spec.rules.keys().map(|k| (f.clone(), "rule", k.clone())));
        keys.extend(spec.states.keys().map(|k| (f.clone(), "state", k.clone())));
        keys.extend(
            spec.performance
                .keys()
                .map(|k| (f.clone(), "performance", k.clone())),
        );
        if !spec.security.authz.is_empty() {
            keys.extend(
                spec.contracts
                    .keys()
                    .map(|k| (f.clone(), "authorization", k.clone())),
            );
        }
    }
    keys
}

fn label(index: &Index, key: &CoverageKey) -> String {
    let (feature, kind, name) = key;
    let spec = &index
        .specs
        .iter()
        .find(|(_, s)| &s.feature == feature)
        .expect("feature")
        .1;
    match *kind {
        "requirement" => format!("{name} {}", spec.requirements[name].title),
        "rule" => format!("{name} {}", spec.rules[name].title),
        "state" => format!("state machine `{name}`"),
        "authorization" => format!("authorization for `{name}`"),
        _ => format!("performance budget `{name}`"),
    }
}

fn hint(key: &CoverageKey) -> String {
    let (_, kind, name) = key;
    match *kind {
        "requirement" => format!("no test registered with .test({name:?}, ...)"),
        "rule" => missing_binding("rule", name),
        "state" => missing_binding("state_machine", name),
        "authorization" => missing_binding("authorization", name),
        _ => missing_binding("performance", name),
    }
}

fn coverage(
    index: &Index,
    covers: &BTreeMap<String, Vec<CoverageKey>>,
    outcomes: &BTreeMap<String, Outcome>,
) -> Vec<CoverageLine> {
    coverage_keys(index)
        .into_iter()
        .map(|key| {
            let results: Vec<&Outcome> = covers
                .iter()
                .filter(|(_, keys)| keys.contains(&key))
                .filter_map(|(test, _)| outcomes.get(test))
                .collect();
            let failed = results
                .iter()
                .filter(|o| matches!(o, Outcome::Failed(_)))
                .count();
            let passed = results
                .iter()
                .filter(|o| matches!(o, Outcome::Passed))
                .count();
            let (status, detail) = if failed > 0 {
                ("failed", format!("{failed} failing test(s)"))
            } else if passed > 0 {
                ("passed", format!("{} test(s)", results.len()))
            } else if let Some(Outcome::Skipped(reason)) = results.first() {
                ("skipped", reason.clone())
            } else {
                ("missing", hint(&key))
            };
            CoverageLine {
                feature: key.0.clone(),
                item: label(index, &key),
                status,
                detail,
            }
        })
        .collect()
}

fn print_coverage(index: &Index, report: &Report, not_enforced: bool) {
    println!("\n----------------------------- sdd spec coverage -----------------------------");
    for (_, spec) in &index.specs {
        let lines: Vec<&CoverageLine> = report
            .coverage
            .iter()
            .filter(|l| l.feature == spec.feature)
            .collect();
        let covered = lines.iter().filter(|l| l.status == "passed").count();
        println!(
            "{}: {covered}/{} spec items covered",
            spec.feature,
            lines.len()
        );
        for line in lines.iter().filter(|l| l.status != "passed") {
            println!("  {:<8} {}  ({})", line.status, line.item, line.detail);
        }
    }
    if report.strict_failed {
        println!("strict: some spec items are not covered by a passing test");
    } else if not_enforced {
        println!("strict not enforced: tests were filtered");
    }
}

/// The loaded specs, with ID lookup across them.
pub(crate) struct Index {
    specs: Vec<(String, Arc<Spec>)>,
}

impl Index {
    fn ids(spec: &Spec) -> impl Iterator<Item = &String> {
        spec.requirements
            .keys()
            .chain(spec.contracts.keys())
            .chain(spec.rules.keys())
            .chain(spec.states.keys())
            .chain(spec.errors.keys())
    }

    /// `"FR-001"` (unique across specs) or `"feature:FR-001"` -> (spec index, id).
    fn resolve(&self, reference: &str) -> Result<(usize, String), String> {
        if let Some((feature, id)) = reference.split_once(':') {
            return self
                .specs
                .iter()
                .position(|(_, s)| s.feature == feature && Self::ids(s).any(|i| i == id))
                .map(|i| (i, id.to_owned()))
                .ok_or_else(|| format!("unknown spec item '{reference}'"));
        }
        let matches: Vec<usize> = (0..self.specs.len())
            .filter(|&i| Self::ids(&self.specs[i].1).any(|id| id == reference))
            .collect();
        match matches.as_slice() {
            [] => Err(format!("unknown spec item '{reference}'")),
            [i] => Ok((*i, reference.to_owned())),
            _ => Err(format!(
                "'{reference}' is ambiguous; write it as 'feature:{reference}'"
            )),
        }
    }

    /// Resolve and require the item to be in `section`. `prefer` breaks ties toward a spec.
    fn resolve_in(
        &self,
        reference: &str,
        section: &str,
        prefer: Option<usize>,
    ) -> Result<(usize, String), String> {
        let in_section = |spec: &Spec, id: &str| match section {
            "requirements" => spec.requirements.contains_key(id),
            "contracts" => spec.contracts.contains_key(id),
            "rules" => spec.rules.contains_key(id),
            "states" => spec.states.contains_key(id),
            "performance" => spec.performance.contains_key(id),
            _ => false,
        };
        if let (Some(i), false) = (prefer, reference.contains(':')) {
            if in_section(&self.specs[i].1, reference) {
                return Ok((i, reference.to_owned()));
            }
        }
        let (i, id) = self.resolve(reference)?;
        if in_section(&self.specs[i].1, &id) {
            Ok((i, id))
        } else {
            Err(format!("'{reference}' is not in {section}"))
        }
    }
}

fn load_ir(paths: &[String]) -> Result<Ir, String> {
    let dir = std::env::var_os("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."));
    let bin = std::env::var("SDD_BIN").unwrap_or_else(|_| "sdd".into());
    let output = Command::new(&bin)
        .arg("export")
        .args(paths)
        .current_dir(&dir)
        .output()
        .map_err(|e| {
            format!("cannot run `{bin} export`: {e}. Install the sdd CLI (pip install ./vendor/sdd) or set SDD_BIN.")
        })?;
    if !output.status.success() {
        return Err(format!(
            "`{bin} export {}` failed:\n{}",
            paths.join(" "),
            String::from_utf8_lossy(&output.stderr).trim()
        ));
    }
    serde_json::from_slice(&output.stdout)
        .map_err(|e| format!("cannot read `{bin} export` output: {e}"))
}

// --- checks ----------------------------------------------------------------------

fn check_rule_row(spec: &Spec, rule_id: &str, row_number: usize, f: &RuleFn) -> Result<(), String> {
    let rule = &spec.rules[rule_id];
    let row = &rule.decision_table[row_number - 1];
    let inputs: Map<String, Value> = rule
        .inputs
        .iter()
        .filter_map(|name| row.get(name).map(|v| (name.clone(), v.clone())))
        .collect();
    let shown: Vec<String> = inputs.iter().map(|(k, v)| format!("{k}={v}")).collect();
    let case = format!("{rule_id} row {row_number} ({})", shown.join(", "));
    let expected_error = row.get("error").and_then(Value::as_str);
    let result = f(&Row {
        case: case.clone(),
        values: inputs,
    });
    match (result, expected_error) {
        (Err((code, _)), Some(expected)) if spec.error_matches(expected, &code) => Ok(()),
        (Err((code, _)), Some(expected)) => Err(format!(
            "{case}: expected {expected} ({}), got error code {code:?}",
            spec.errors[expected].code
        )),
        (Err((code, debug)), None) => Err(format!("{case}: returned error {code}: {debug}")),
        (Ok(value), Some(expected)) => Err(format!(
            "{case}: expected {expected}, but it returned {value}"
        )),
        (Ok(value), None) => {
            let Some(outputs) = value.as_object() else {
                return Err(format!(
                    "{case}: the binding must return a JSON object of outputs, got {value}"
                ));
            };
            let mismatches: Vec<String> = rule
                .outputs
                .iter()
                .filter_map(|name| {
                    let want = row.get(name)?;
                    match outputs.get(name) {
                        Some(got) if got == want => None,
                        Some(got) => Some(format!("{name}: expected {want}, got {got}")),
                        None => Some(format!("{name}: expected {want}, got nothing")),
                    }
                })
                .collect();
            if mismatches.is_empty() {
                Ok(())
            } else {
                Err(format!("{case}:\n  {}", mismatches.join("\n  ")))
            }
        }
    }
}

fn check_state<M: StateMachine>(
    machine: &M,
    name: &str,
    spec: &StateMachineSpec,
    source: &str,
) -> Result<(), String> {
    let entity = machine.start(source);
    let state = machine.state_of(&entity);
    if state != source {
        return Err(format!(
            "start({source:?}) returned an entity in state {state:?}"
        ));
    }
    let allowed = &spec.transitions[source];
    let mut problems = Vec::new();
    for target in spec.transitions.keys() {
        let mut entity = machine.start(source);
        let is_allowed = allowed.contains(target);
        match machine.apply(&mut entity, target) {
            Err(error) if is_allowed => problems.push(format!(
                "{source} -> {target} is allowed but failed: {error:?}"
            )),
            Err(_) => {
                let state = machine.state_of(&entity);
                if state != source {
                    problems.push(format!(
                        "{source} -> {target} was refused but the state became {state:?}"
                    ));
                }
            }
            Ok(()) if !is_allowed => problems.push(format!(
                "{source} -> {target} is forbidden but was accepted"
            )),
            Ok(()) => {
                let state = machine.state_of(&entity);
                if &state != target {
                    problems.push(format!(
                        "{source} -> {target} succeeded but the state is {state:?}"
                    ));
                }
            }
        }
    }
    if problems.is_empty() {
        Ok(())
    } else {
        Err(format!(
            "state machine `{name}` from `{source}`:\n  - {}",
            problems.join("\n  - ")
        ))
    }
}

fn check_performance(
    name: &str,
    budget: &crate::ir::Budget,
    factory: &PerfFn,
    runs: usize,
) -> Result<(), String> {
    let mut f = factory();
    for _ in 0..runs.min(3) {
        f();
    }
    let mut samples: Vec<f64> = (0..runs)
        .map(|_| {
            let start = Instant::now();
            f();
            start.elapsed().as_secs_f64() * 1000.0
        })
        .collect();
    samples.sort_by(f64::total_cmp);
    let percentile = |p: f64| {
        let rank = ((p / 100.0) * samples.len() as f64).ceil() as usize;
        samples[rank.saturating_sub(1)]
    };
    let problems: Vec<String> = [
        ("p50", 50.0, budget.p50_ms),
        ("p95", 95.0, budget.p95_ms),
        ("p99", 99.0, budget.p99_ms),
    ]
    .into_iter()
    .filter_map(|(label, p, limit)| {
        let limit = limit?;
        let got = percentile(p);
        (got > limit).then(|| format!("{label} {got:.2} ms exceeds the budget of {limit} ms"))
    })
    .collect();
    if problems.is_empty() {
        Ok(())
    } else {
        Err(format!(
            "`{name}` over {runs} runs:\n  - {}",
            problems.join("\n  - ")
        ))
    }
}

fn check_authorization(spec: &Spec, contract: &str, role: &str, f: &AuthzFn) -> Result<(), String> {
    let allowed = spec.security.authz[role].iter().any(|c| c == contract);
    let denied = spec.security.denied_error.as_deref();
    let denial = match denied {
        Some(id) => format!("{id} ({})", spec.errors[id].code),
        None => "an error".into(),
    };
    let effects = Effects::new();
    match f(role, &effects) {
        Err((code, debug)) => {
            let is_denial = denied.is_none_or(|id| spec.error_matches(id, &code));
            if !is_denial {
                return Err(format!(
                    "calling `{contract}` as `{role}` returned error {code} ({debug}), which is not \
                     a denial (expected {denial} or success)"
                ));
            }
            if allowed {
                return Err(format!(
                    "role `{role}` may call `{contract}`, but was denied"
                ));
            }
            let problems = compare(&SideEffects::default(), &effects.recorded());
            if problems.is_empty() {
                Ok(())
            } else {
                Err(format!(
                    "role `{role}` was refused `{contract}`, but the refused call had side effects:\n  - {}",
                    problems.join("\n  - ")
                ))
            }
        }
        Ok(()) if !allowed => Err(format!(
            "role `{role}` may not call `{contract}`, but the call succeeded (expected {denial})"
        )),
        Ok(()) => Ok(()),
    }
}
