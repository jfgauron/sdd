//! The test runner: generated tests, registered tests, coverage and strict mode.

use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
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
use crate::gate::GATE;
use crate::interface::Interface;
use crate::ir::{Ir, Spec, StateMachineSpec, IR_VERSION};
use crate::pool::Pool;
use crate::session::{not_seen, number, Service, Talk};
use crate::{ErrorCode, StateMachine, TestResult};

/// The code of an error (empty for a problem that a guard found) and its debug text.
pub(crate) type Coded = (String, String);
type RuleFn = Arc<dyn Fn(&Row) -> Result<Value, Coded> + Send + Sync>;
type StateFn = Arc<dyn Fn(&str, &StateMachineSpec, &str) -> Result<(), String> + Send + Sync>;
type PerfFn = Arc<dyn Fn() -> Box<dyn FnMut()> + Send + Sync>;
type AuthzFn = Arc<dyn Fn(&str, &TestContext) -> Result<(), Coded> + Send + Sync>;
type TestFn = Arc<dyn Fn(&TestContext) -> TestResult + Send + Sync>;

/// (feature, kind, name); kind is requirement | outcome | rule | state | performance |
/// authorization
type CoverageKey = (String, &'static str, String);

/// Told of each use of a contract: the outcome, or `""` for a function.
pub(crate) type Used = Arc<dyn Fn(&str) + Send + Sync>;

/// One use of a contract by a test; `outcome` is empty for a function.
#[derive(PartialEq, Eq, PartialOrd, Ord)]
struct Use {
    test: String,
    feature: String,
    contract: String,
    outcome: String,
}

/// What all tests of a run share.
struct Shared {
    index: Index,
    spec_paths: Vec<String>,
    outcomes: Mutex<BTreeMap<String, Outcome>>,
    uses: Mutex<BTreeSet<Use>>,
    proven: Mutex<BTreeSet<Proof>>,
    unproven: Mutex<BTreeMap<Proof, String>>, // why
}

/// A test, and a requirement (`feature:FR-001`) that it shows.
type Proof = (String, String);

thread_local! {
    static RUNNING: RefCell<Option<TestContext>> = const { RefCell::new(None) };
}

/// What a test gets, for the bindings that get none. Use it inside a binding, on the thread
/// that calls the binding.
pub fn context() -> TestContext {
    RUNNING
        .with_borrow(Clone::clone)
        .expect("context: use it inside a binding, when the runner runs")
}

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

/// What a test gets: guards of contracts, and the services of `tests/wiring.yaml`.
#[derive(Clone)]
pub struct TestContext {
    shared: Arc<Shared>,
    test: String,
    feature: Option<usize>,
    talk: Arc<Talk>,
}

impl TestContext {
    /// A guard enforcing contract `name` (`"place_order"` or `"feature:place_order"`).
    pub fn contract(&self, name: &str) -> ContractGuard {
        let (spec, id, used) = self.find(name);
        ContractGuard::new(spec, &id, used, self.talk.clone()).unwrap_or_else(|e| panic!("{e}"))
    }

    /// A guard that uses a command, a server, an event or a file as its user does.
    pub fn interface(&self, name: &str) -> Interface<'static> {
        let (spec, id, used) = self.find(name);
        Interface::new(spec, &id, used, self.talk.clone()).unwrap_or_else(|e| panic!("{e}"))
    }

    /// A service of `tests/wiring.yaml`: its address, what it answers and what it got.
    pub fn service(&self, name: &str) -> Service {
        Service {
            name: name.to_owned(),
            talk: self.talk.clone(),
        }
    }

    /// The spec and the name of a contract, and what records its uses.
    fn find(&self, name: &str) -> (Arc<Spec>, String, Used) {
        let index = &self.shared.index;
        let (spec, id) = index
            .resolve_in(name, "contracts", self.feature)
            .unwrap_or_else(|e| panic!("{e}"));
        let spec = index.specs[spec].1.clone();
        let (shared, test) = (self.shared.clone(), self.test.clone());
        let (feature, contract) = (spec.feature.clone(), id.clone());
        let used = Arc::new(move |outcome: &str| {
            shared.uses.lock().unwrap().insert(Use {
                test: test.clone(),
                feature: feature.clone(),
                contract: contract.clone(),
                outcome: outcome.to_owned(),
            });
        });
        (spec, id, used)
    }

    fn uses(&self, feature: &str, contract: &str) -> bool {
        let uses = self.shared.uses.lock().unwrap();
        uses.iter()
            .any(|u| u.test == self.test && u.feature == feature && u.contract == contract)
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
        let f: RuleFn = Arc::new(move |row| f(row).map_err(coded));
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

    /// Bind the authorization matrix for a contract: `f(role, ctx)` uses it as `role`, with
    /// otherwise valid inputs. Use the contract through `ctx`: a refused call must have no
    /// side effects.
    pub fn authorization<E, F>(mut self, contract: &str, f: F) -> Self
    where
        E: ErrorCode + Debug,
        F: Fn(&str, &TestContext) -> Result<(), E> + Send + Sync + 'static,
    {
        let f: AuthzFn = Arc::new(move |role, ctx| f(role, ctx).map_err(coded));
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
    /// When it passes, sdd compares what left the program with the `side_effects` of its
    /// requirements, and requires that each answer of an interface was checked with `expect`.
    pub fn test_for<F>(mut self, ids: &[&str], name: &str, f: F) -> Self
    where
        F: Fn(&TestContext) -> TestResult + Send + Sync + 'static,
    {
        let ids = ids.iter().map(|id| id.to_string()).collect();
        self.tests.push((ids, name.to_owned(), Arc::new(f)));
        self
    }

    /// Run with the command-line arguments (`cargo test` filters work) and exit. Tests run in
    /// parallel, as many as `--test-threads` or `RUST_TEST_THREADS` says (default: one for
    /// each processor). Performance budgets are checked afterwards, one at a time.
    pub fn run(self) -> ExitCode {
        crate::observe::observe();
        match self.execute(Arguments::from_args()) {
            Ok(report) => report.exit_code(),
            Err(message) => {
                eprintln!("sdd: {message}");
                ExitCode::from(2)
            }
        }
    }

    /// Run and return the report (`Err` for configuration problems such as unknown IDs).
    pub fn execute(self, mut args: Arguments) -> Result<Report, String> {
        let threads = match args.test_threads {
            Some(threads) => threads,
            None => default_threads()?,
        };
        args.test_threads = Some(threads);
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
        let index = Index {
            specs: ir
                .specs
                .into_iter()
                .map(|e| (e.source, Arc::new(e.spec)))
                .collect(),
        };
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

        let shared = Arc::new(Shared {
            index,
            spec_paths: self.spec_paths,
            outcomes: Mutex::default(),
            uses: Mutex::default(),
            proven: Mutex::default(),
            unproven: Mutex::default(),
        });
        let index = &shared.index;
        let pool = Pool::new(threads);
        let mut covers: BTreeMap<String, Vec<CoverageKey>> = BTreeMap::new();
        let mut trials = Vec::new();
        let mut performance = Vec::new(); // these start last
        let mut add = |test: Test, body: Result<Body, String>| {
            covers.insert(test.name.clone(), test.keys.clone());
            let measures = test.keys.iter().any(|(_, kind, _)| *kind == "performance");
            let trial = match body {
                Ok(body) => trial(shared.clone(), test, body, measures, &pool),
                Err(reason) => {
                    let mut outcomes = shared.outcomes.lock().unwrap();
                    outcomes.insert(test.name.clone(), Outcome::Skipped(reason));
                    Trial::test(test.name, || Ok(())).with_ignored_flag(true)
                }
            };
            if measures {
                performance.push(trial);
            } else {
                trials.push(trial);
            }
        };

        for (spec_i, (_, spec)) in index.specs.iter().enumerate() {
            let feature = spec.feature.clone();
            for (rule_id, rule) in &spec.rules {
                let binding = rules.get(&(spec_i, rule_id.clone())).cloned();
                for row in 1..=rule.decision_table.len() {
                    let key = (feature.clone(), "rule", rule_id.clone());
                    let test = Test::generated(format!("{feature}::{rule_id}[{row}]"), key, spec_i);
                    let skip = missing_binding("rule", rule_id);
                    let (spec, rule_id) = (spec.clone(), rule_id.clone());
                    let body = binding.clone().map(|f| -> Body {
                        Box::new(move |_| check_rule_row(&spec, &rule_id, row, &f))
                    });
                    add(test, body.ok_or(skip));
                }
            }
            for (machine, transitions) in &spec.states {
                let binding = states.get(&(spec_i, machine.clone())).cloned();
                for source in transitions.transitions.keys() {
                    let key = (feature.clone(), "state", machine.clone());
                    let test =
                        Test::generated(format!("{feature}::{machine}[{source}]"), key, spec_i);
                    let (machine, transitions, source) =
                        (machine.clone(), transitions.clone(), source.clone());
                    let skip = missing_binding("state_machine", &machine);
                    let body = binding
                        .clone()
                        .map(|f| -> Body { Box::new(move |_| f(&machine, &transitions, &source)) });
                    add(test, body.ok_or(skip));
                }
            }
            for (contract, budget) in &spec.performance {
                let key = (feature.clone(), "performance", contract.clone());
                let test =
                    Test::generated(format!("{feature}::{contract}[performance]"), key, spec_i);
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
                    Box::new(move |_| check_performance(&contract_name, &budget, &f, runs))
                });
                add(test, body.ok_or(skip));
            }
            if !spec.security.authz.is_empty() {
                for (contract, _) in spec.contracts.iter().filter(|(_, c)| c.roles) {
                    let binding = authz.get(&(spec_i, contract.clone())).cloned();
                    for role in spec.security.authz.keys() {
                        let key = (feature.clone(), "authorization", contract.clone());
                        let test = Test::generated(
                            format!("{feature}::{contract}[as-{role}]"),
                            key,
                            spec_i,
                        );
                        let (spec, contract, role) = (spec.clone(), contract.clone(), role.clone());
                        let skip = missing_binding("authorization", &contract);
                        let body = binding.clone().map(|f| -> Body {
                            Box::new(move |ctx| {
                                check_authorization(&spec, &contract, &role, &f, ctx)
                            })
                        });
                        add(test, body.ok_or(skip));
                    }
                }
            }
        }

        for (ids, name, f) in self.tests {
            let mut test = Test {
                name,
                ..Test::default()
            };
            for id in &ids {
                match index.resolve(id) {
                    Ok((spec_i, item)) => {
                        let spec = &index.specs[spec_i].1;
                        test.feature = Some(spec_i);
                        if let Some(kind) = coverage_kind(spec, &item) {
                            test.keys.push((spec.feature.clone(), kind, item.clone()));
                        }
                        if spec.requirements.contains_key(&item) {
                            test.functions |= calls_function(spec, &item);
                            test.requirements.push(format!("{}:{item}", spec.feature));
                        }
                    }
                    Err(e) => problems.push(format!(".test({id:?}, {:?}): {e}", test.name)),
                }
            }
            let body: Body = Box::new(move |ctx| f(ctx).map_err(|e| e.to_string()));
            add(test, Ok(body));
        }
        trials.append(&mut performance);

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
            outcomes: shared.outcomes.lock().unwrap().clone(),
            tests_failed: conclusion.has_failed(),
            ..Report::default()
        };
        if list_only {
            return Ok(report);
        }
        report.coverage = coverage(&shared, &covers, &report.outcomes);
        let uncovered = report.coverage.iter().any(|line| line.status != "passed");
        report.strict_failed = self.strict && !partial && !report.tests_failed && uncovered;
        print_coverage(index, &report, self.strict && partial);
        Ok(report)
    }
}

type Body = Box<dyn FnOnce(&TestContext) -> Result<(), String> + Send>;

/// One test, and what it shows.
#[derive(Default)]
struct Test {
    name: String,
    keys: Vec<CoverageKey>,
    feature: Option<usize>,
    requirements: Vec<String>, // feature:FR-001
    /// One of its requirements is about code that runs in the test process.
    functions: bool,
}

impl Test {
    fn generated(name: String, key: CoverageKey, feature: usize) -> Self {
        Test {
            name,
            keys: vec![key],
            feature: Some(feature),
            ..Test::default()
        }
    }
}

/// Whether `sdd test` looks at the test process for this requirement.
fn calls_function(spec: &Spec, requirement: &str) -> bool {
    let contract = spec.requirements[requirement].contract.as_deref();
    let kind = contract.map_or("function", |name| &spec.contracts[name].kind);
    !matches!(kind, "cli" | "http" | "graphql" | "grpc")
}

fn trial(shared: Arc<Shared>, test: Test, body: Body, alone: bool, pool: &Pool) -> Trial {
    let pool = pool.clone();
    let name = test.name.clone();
    let run = move || {
        let ctx = TestContext {
            talk: Arc::new(Talk::new(
                &test.name,
                shared.spec_paths.clone(),
                test.requirements,
                test.functions,
            )),
            shared: shared.clone(),
            test: test.name.clone(),
            feature: test.feature,
        };
        let id = ctx.talk.id();
        let alone = alone.then(|| GATE.alone());
        if alone.is_none() {
            GATE.enter(id);
        }
        let result = run_test(&ctx, body);
        GATE.leave(id);
        drop(alone);
        let outcome = match &result {
            Ok(()) => Outcome::Passed,
            Err(message) => Outcome::Failed(message.clone()),
        };
        shared.outcomes.lock().unwrap().insert(test.name, outcome);
        result
    };
    Trial::test(name, move || pool.run(run).map_err(Failed::from))
}

/// Run one test, then ask sdd what it saw.
fn run_test(ctx: &TestContext, body: Body) -> Result<(), String> {
    RUNNING.set(Some(ctx.clone()));
    let result = catch_unwind(AssertUnwindSafe(|| body(ctx)))
        .unwrap_or_else(|panic| Err(panic_message(&panic)));
    RUNNING.set(None);
    let found = ctx.talk.finish();
    result?; // the test keeps its own failure
    let found = found.map_err(|e| e.to_string())?;
    let shown = |requirement| (ctx.test.clone(), requirement);
    let proven = found.proven.into_iter().map(shown);
    ctx.shared.proven.lock().unwrap().extend(proven);
    let unproven = found.unproven.into_iter().map(|(r, why)| (shown(r), why));
    ctx.shared.unproven.lock().unwrap().extend(unproven);
    let mut problems: Vec<String> = Vec::new();
    for problem in found.problems.into_iter().chain(ctx.talk.problems()) {
        if !problems.contains(&problem) {
            problems.push(problem);
        }
    }
    if problems.is_empty() {
        Ok(())
    } else {
        Err(problems.join("\n"))
    }
}

pub(crate) fn coded<E: ErrorCode + Debug>(error: E) -> Coded {
    (error.error_code().to_owned(), format!("{error:?}"))
}

pub(crate) fn panic_message(panic: &Box<dyn std::any::Any + Send>) -> String {
    if let Some(s) = panic.downcast_ref::<&str>() {
        format!("panicked: {s}")
    } else if let Some(s) = panic.downcast_ref::<String>() {
        format!("panicked: {s}")
    } else {
        "panicked".into()
    }
}

/// How many tests run at the same time, as libtest decides it.
fn default_threads() -> Result<usize, String> {
    let Some(value) = std::env::var_os("RUST_TEST_THREADS") else {
        return Ok(std::thread::available_parallelism().map_or(1, usize::from));
    };
    match value.to_str().and_then(|v| v.parse().ok()) {
        Some(threads) if threads > 0 => Ok(threads),
        _ => Err(format!(
            "RUST_TEST_THREADS is {value:?}, it must be a positive number"
        )),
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
        for (name, contract) in &spec.contracts {
            keys.extend(
                contract
                    .outcomes
                    .iter()
                    .map(|o| (f.clone(), "outcome", format!("{name}.{o}"))),
            );
        }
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
                    .iter()
                    .filter(|(_, c)| c.roles)
                    .map(|(k, _)| (f.clone(), "authorization", k.clone())),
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
        "outcome" => {
            let (contract, outcome) = name.split_once('.').expect("contract.outcome");
            format!("outcome {outcome} of `{contract}`")
        }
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
        "outcome" => "no passing test saw it".into(),
        "rule" => missing_binding("rule", name),
        "state" => missing_binding("state_machine", name),
        "authorization" => missing_binding("authorization", name),
        _ => missing_binding("performance", name),
    }
}

/// The contract of a requirement when none of its passing tests used it.
fn unused_contract<'a>(
    index: &'a Index,
    covers: &BTreeMap<String, Vec<CoverageKey>>,
    outcomes: &BTreeMap<String, Outcome>,
    uses: &BTreeSet<Use>,
    key: &CoverageKey,
) -> Option<&'a str> {
    let (feature, "requirement", name) = key else {
        return None;
    };
    let (_, spec) = index.specs.iter().find(|(_, s)| &s.feature == feature)?;
    let contract = spec.requirements[name].contract.as_deref()?;
    let used = uses.iter().any(|u| {
        &u.feature == feature
            && u.contract == contract
            && covers[&u.test].contains(key)
            && outcomes.get(&u.test) == Some(&Outcome::Passed)
    });
    (!used).then_some(contract)
}

/// Why nobody knows that the declared side effects are the real ones.
fn why_unproven(
    shared: &Shared,
    covers: &BTreeMap<String, Vec<CoverageKey>>,
    outcomes: &BTreeMap<String, Outcome>,
    key: &CoverageKey,
) -> Option<String> {
    let (feature, "requirement", name) = key else {
        return None;
    };
    let specs = &shared.index.specs;
    let (_, spec) = specs.iter().find(|(_, s)| &s.feature == feature)?;
    spec.requirements[name].side_effects.as_ref()?;
    let requirement = format!("{feature}:{name}");
    let (proven, unproven) = (
        shared.proven.lock().unwrap(),
        shared.unproven.lock().unwrap(),
    );
    let mut why = "no passing test of it used a contract".to_owned();
    for (test, keys) in covers {
        if !keys.contains(key) || outcomes.get(test) != Some(&Outcome::Passed) {
            continue;
        }
        let shown = (test.clone(), requirement.clone());
        if proven.contains(&shown) {
            return None;
        }
        if let Some(told) = unproven.get(&shown) {
            why = told.clone();
        }
    }
    let why = not_seen().unwrap_or(why);
    Some(format!("its side effects are not proven: {why}"))
}

fn coverage(
    shared: &Shared,
    covers: &BTreeMap<String, Vec<CoverageKey>>,
    outcomes: &BTreeMap<String, Outcome>,
) -> Vec<CoverageLine> {
    let index = &shared.index;
    let uses = &shared.uses.lock().unwrap();
    coverage_keys(index)
        .into_iter()
        .map(|key| {
            let mut results: Vec<&Outcome> = covers
                .iter()
                .filter(|(_, keys)| keys.contains(&key))
                .filter_map(|(test, _)| outcomes.get(test))
                .collect();
            if key.1 == "outcome" {
                results.extend(
                    uses.iter()
                        .filter(|u| u.feature == key.0)
                        .filter(|u| format!("{}.{}", u.contract, u.outcome) == key.2)
                        .filter_map(|u| outcomes.get(&u.test))
                        .filter(|o| **o == Outcome::Passed),
                );
            }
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
            } else if let (true, Some(contract)) = (
                passed > 0,
                unused_contract(index, covers, outcomes, uses, &key),
            ) {
                let detail = format!("no passing test of it used `{contract}` through sdd");
                ("unproven", detail)
            } else if let (true, Some(detail)) =
                (passed > 0, why_unproven(shared, covers, outcomes, &key))
            {
                ("unproven", detail)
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

pub(crate) fn sdd_bin() -> String {
    std::env::var("SDD_BIN").unwrap_or_else(|_| "sdd".into())
}

/// `sdd <command> <paths>`, in the crate root.
pub(crate) fn sdd_command(command: &str, paths: &[String]) -> Command {
    let mut sdd = Command::new(sdd_bin());
    sdd.arg(command).args(paths).current_dir(crate_root());
    sdd
}

pub(crate) fn crate_root() -> PathBuf {
    std::env::var_os("CARGO_MANIFEST_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

fn load_ir(paths: &[String]) -> Result<Ir, String> {
    let bin = sdd_bin();
    // Another runner of this process can be looking at a function now.
    let id = number();
    GATE.enter(id);
    let output = sdd_command("export", paths).output();
    GATE.leave(id);
    let output = output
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
        (Err((code, debug)), _) if code.is_empty() => Err(format!("{case}: {debug}")),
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

fn check_authorization(
    spec: &Spec,
    contract: &str,
    role: &str,
    f: &AuthzFn,
    ctx: &TestContext,
) -> Result<(), String> {
    let allowed = spec.security.authz[role].iter().any(|c| c == contract);
    let denied = spec.security.denied_error.as_deref();
    let denial = match denied {
        Some(id) => format!("{id} ({})", spec.errors[id].code),
        None => "an error".into(),
    };
    match f(role, ctx) {
        // A guard found a problem: that is not a denial.
        Err((code, debug)) if code.is_empty() => Err(debug),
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
            ctx.talk.deny();
            if not_seen().is_none() && !ctx.uses(&spec.feature, contract) {
                return Err(format!(
                    "nobody saw what the refused call of `{contract}` did: the binding must use \
                     the contract through its ctx"
                ));
            }
            Ok(())
        }
        Ok(()) if !allowed => Err(format!(
            "role `{role}` may not call `{contract}`, but the call succeeded (expected {denial})"
        )),
        Ok(()) => Ok(()),
    }
}
