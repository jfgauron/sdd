//! Side-effect recorder, checked against a requirement's `side_effects`.

use std::collections::BTreeMap;
use std::fmt;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use regex::Regex;
use serde_json::Value;

use crate::ir::{Count, SideEffects};
use crate::Failure;

/// A change to a table/collection: a row delta (`+1`) or a word (`"updated"`).
#[derive(Debug, Clone, PartialEq)]
pub enum DbChange {
    Rows(i64),
    Word(String),
}

impl fmt::Display for DbChange {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            DbChange::Rows(n) => write!(f, "{n}"),
            DbChange::Word(w) => write!(f, "{w}"),
        }
    }
}

impl From<i64> for DbChange {
    fn from(n: i64) -> Self {
        DbChange::Rows(n)
    }
}
impl From<i32> for DbChange {
    fn from(n: i32) -> Self {
        DbChange::Rows(n.into())
    }
}
impl From<usize> for DbChange {
    fn from(n: usize) -> Self {
        DbChange::Rows(n as i64)
    }
}
impl From<&str> for DbChange {
    fn from(word: &str) -> Self {
        DbChange::Word(word.to_owned())
    }
}
impl From<String> for DbChange {
    fn from(word: String) -> Self {
        DbChange::Word(word)
    }
}

/// Everything recorded so far.
#[derive(Debug, Clone, Default)]
pub struct Recorded {
    pub db: Vec<(String, DbChange)>,
    pub events: Vec<String>,
    pub calls: Vec<(String, String)>,
    pub cache_writes: Vec<String>,
    pub cache_invalidations: Vec<String>,
}

type Resolver = Arc<dyn Fn(&str) -> Result<(String, Option<SideEffects>), String> + Send + Sync>;

/// Records a test's side effects. Clones share the same recording, so hand one clone to
/// each test double: `effects.db("orders", 1)`, `effects.event("OrderPlaced")`, ...
///
/// A registered requirement test that calls neither `verify()` nor `assert_none()` is
/// verified automatically when it ends.
#[derive(Clone, Default)]
pub struct Effects {
    recorded: Arc<Mutex<Recorded>>,
    verified: Arc<AtomicBool>,
    resolver: Option<Resolver>,
    default: Option<String>,
}

impl fmt::Debug for Effects {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Effects")
            .field("recorded", &self.recorded())
            .finish()
    }
}

impl Effects {
    pub fn new() -> Self {
        Self::default()
    }

    pub(crate) fn for_test(resolver: Resolver, default: Option<String>) -> Self {
        Effects {
            recorded: Arc::default(),
            verified: Arc::default(),
            resolver: Some(resolver),
            default,
        }
    }

    fn with<R>(&self, f: impl FnOnce(&mut Recorded) -> R) -> R {
        f(&mut self.recorded.lock().unwrap_or_else(|e| e.into_inner()))
    }

    pub fn db(&self, table: &str, change: impl Into<DbChange>) {
        let change = change.into();
        self.with(|r| r.db.push((table.to_owned(), change)));
    }

    pub fn event(&self, name: &str) {
        self.with(|r| r.events.push(name.to_owned()));
    }

    pub fn call(&self, service: &str, operation: &str) {
        self.with(|r| r.calls.push((service.to_owned(), operation.to_owned())));
    }

    pub fn cache_set(&self, key: &str) {
        self.with(|r| r.cache_writes.push(key.to_owned()));
    }

    pub fn cache_invalidated(&self, key: &str) {
        self.with(|r| r.cache_invalidations.push(key.to_owned()));
    }

    /// Forget everything recorded so far (call it after a test's setup). Whether the test
    /// already checked the recording is kept.
    pub fn clear(&self) {
        self.with(|r| *r = Recorded::default());
    }

    pub fn recorded(&self) -> Recorded {
        self.with(|r| r.clone())
    }

    /// Whether `verify()`, `verify_for()` or `assert_none()` was called (on any clone).
    pub fn verified(&self) -> bool {
        self.verified.load(Ordering::SeqCst)
    }

    fn mark_verified(&self) {
        self.verified.store(true, Ordering::SeqCst);
    }

    pub fn is_empty(&self) -> bool {
        compare(&SideEffects::default(), &self.recorded()).is_empty()
    }

    /// Fail if anything at all was recorded (e.g. at the end of a failure path).
    pub fn assert_none(&self) -> Result<(), Failure> {
        self.mark_verified();
        let problems = compare(&SideEffects::default(), &self.recorded());
        if problems.is_empty() {
            Ok(())
        } else {
            Err(Failure(format!(
                "expected no side effects:\n  - {}",
                problems.join("\n  - ")
            )))
        }
    }

    /// Check the recording against the side effects of the requirement the test is
    /// registered for: everything declared happened, nothing undeclared happened.
    pub fn verify(&self) -> Result<(), Failure> {
        self.mark_verified();
        match self.default.clone() {
            Some(requirement) => self.verify_for(&requirement),
            None => Err(Failure(
                "verify() needs a requirement: register the test for exactly one requirement, \
                 or call verify_for(\"FR-001\")"
                    .into(),
            )),
        }
    }

    pub fn verify_for(&self, requirement: &str) -> Result<(), Failure> {
        self.mark_verified();
        let resolver = self.resolver.as_ref().ok_or_else(|| {
            Failure(
                "this Effects is not attached to a spec; use ctx.effects() in spec tests".into(),
            )
        })?;
        let (id, expected) = resolver(requirement).map_err(Failure)?;
        let expected = expected.ok_or_else(|| {
            Failure(format!(
                "{id} does not specify side effects. Add side_effects to the spec \
                 (use {{}} if there must be none)."
            ))
        })?;
        check(&id, &expected, &self.recorded(), "")
    }
}

pub(crate) const AUTO_VERIFIED: &str =
    "checked after the test, which did not call verify() or assert_none()";

/// After a passing requirement test that called neither `verify()` nor `assert_none()`:
/// check the recording against each of the test's requirements that declares
/// side effects, in order.
pub(crate) fn auto_verify(
    effects: &Effects,
    requirements: &[(String, Option<SideEffects>)],
) -> Result<(), Failure> {
    if effects.verified() {
        return Ok(());
    }
    let recorded = effects.recorded();
    for (id, expected) in requirements {
        if let Some(expected) = expected {
            check(id, expected, &recorded, &format!(" ({AUTO_VERIFIED})"))?;
        }
    }
    Ok(())
}

fn check(id: &str, expected: &SideEffects, recorded: &Recorded, note: &str) -> Result<(), Failure> {
    let problems = compare(expected, recorded);
    if problems.is_empty() {
        Ok(())
    } else {
        Err(Failure(format!(
            "side effects do not match {id}{note}:\n  - {}",
            problems.join("\n  - ")
        )))
    }
}

fn counts<T: Ord + Clone>(items: &[T]) -> BTreeMap<T, u64> {
    let mut counts = BTreeMap::new();
    for item in items {
        *counts.entry(item.clone()).or_insert(0) += 1;
    }
    counts
}

/// `"cart:{customer_id}"` matches `"cart:42"`.
fn key_pattern(key: &str) -> Regex {
    let placeholder = Regex::new(r"\{[^{}]+\}").expect("valid regex");
    let parts: Vec<String> = placeholder.split(key).map(regex::escape).collect();
    Regex::new(&format!("^{}$", parts.join(".+?"))).expect("valid key pattern")
}

/// Problems found comparing a recording with declared side effects (empty if they match).
pub fn compare(expected: &SideEffects, recorded: &Recorded) -> Vec<String> {
    let mut problems = Vec::new();

    let mut by_table: Vec<(String, Vec<DbChange>)> = Vec::new();
    for (table, change) in &recorded.db {
        match by_table.iter_mut().find(|(t, _)| t == table) {
            Some((_, changes)) => changes.push(change.clone()),
            None => by_table.push((table.clone(), vec![change.clone()])),
        }
    }
    for (table, want) in &expected.db {
        let position = by_table.iter().position(|(t, _)| t == table);
        let Some(position) = position else {
            let want = match want {
                Value::String(s) => s.clone(),
                other => other.to_string(),
            };
            problems.push(format!(
                "expected a change to `{table}` ({want}), none recorded"
            ));
            continue;
        };
        let (_, got) = by_table.remove(position);
        if let Some(want) = want.as_i64() {
            let delta: i64 = got
                .iter()
                .map(|c| match c {
                    DbChange::Rows(n) => *n,
                    DbChange::Word(_) => 0,
                })
                .sum();
            if delta != want {
                problems.push(format!(
                    "`{table}`: expected {want:+} rows, recorded {delta:+}"
                ));
            }
        }
    }
    for (table, got) in by_table {
        let got: Vec<String> = got.iter().map(ToString::to_string).collect();
        problems.push(format!(
            "undeclared change to `{table}`: {}",
            got.join(", ")
        ));
    }

    let emitted = counts(&recorded.events);
    for event in &expected.events {
        let name = &event.name;
        let got = emitted.get(name).copied().unwrap_or(0);
        match event.count {
            _ if got == 0 => problems.push(format!("expected event `{name}`, not emitted")),
            Some(want) if got != want => {
                problems.push(format!("event `{name}`: expected {want}, emitted {got}"));
            }
            _ => {}
        }
    }
    for name in emitted.keys() {
        if !expected.events.iter().any(|e| &e.name == name) {
            problems.push(format!("undeclared event `{name}`"));
        }
    }

    let made = counts(&recorded.calls);
    let mut declared: Vec<((String, String), Count)> = expected
        .external_calls
        .iter()
        .map(|c| ((c.service.clone(), c.operation.clone()), c.count))
        .collect();
    declared.sort_by(|a, b| a.0.cmp(&b.0));
    for (call, count) in &declared {
        let (service, operation) = call;
        let got = made.get(call).copied().unwrap_or(0);
        match count {
            _ if got == 0 => problems.push(format!(
                "expected external call `{service}.{operation}`, not made"
            )),
            Some(want) if got != *want => problems.push(format!(
                "external call `{service}.{operation}`: expected {want}, made {got}"
            )),
            _ => {}
        }
    }
    for (service, operation) in made.keys() {
        if !declared
            .iter()
            .any(|((s, o), _)| s == service && o == operation)
        {
            problems.push(format!("undeclared external call `{service}.{operation}`"));
        }
    }

    let caches = [
        ("cache write", &expected.cache_set, &recorded.cache_writes),
        (
            "cache invalidation",
            &expected.cache_invalidated,
            &recorded.cache_invalidations,
        ),
    ];
    for (label, declared, got) in caches {
        let patterns: Vec<(Regex, &String)> =
            declared.iter().map(|k| (key_pattern(k), k)).collect();
        for (pattern, key) in &patterns {
            if !got.iter().any(|g| pattern.is_match(g)) {
                problems.push(format!("expected {label} `{key}`, none recorded"));
            }
        }
        for key in got {
            if !patterns.iter().any(|(pattern, _)| pattern.is_match(key)) {
                problems.push(format!("undeclared {label} `{key}`"));
            }
        }
    }

    problems
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ir::{EventEffect, ExternalCall};

    fn expected() -> SideEffects {
        let mut db = indexmap::IndexMap::new();
        db.insert("orders".to_owned(), Value::from(1));
        db.insert("carts".to_owned(), Value::from("emptied"));
        SideEffects {
            db,
            events: vec![EventEffect {
                name: "OrderPlaced".into(),
                count: Some(1),
            }],
            external_calls: vec![ExternalCall {
                service: "inventory".into(),
                operation: "reserve".into(),
                count: None,
            }],
            cache_set: vec![],
            cache_invalidated: vec!["cart:{customer_id}".into()],
        }
    }

    #[test]
    fn matching_effects_have_no_problems() {
        let effects = Effects::new();
        effects.db("orders", 1);
        effects.db("carts", "emptied");
        effects.event("OrderPlaced");
        effects.call("inventory", "reserve");
        effects.call("inventory", "reserve");
        effects.cache_invalidated("cart:42");
        assert_eq!(
            compare(&expected(), &effects.recorded()),
            Vec::<String>::new()
        );
    }

    #[test]
    fn missing_wrong_and_undeclared_effects_are_reported() {
        let effects = Effects::new();
        effects.db("orders", 2);
        effects.db("audit", 1);
        effects.call("mailer", "send");
        effects.cache_invalidated("cart:1");
        effects.cache_invalidated("session:1");
        let problems = compare(&expected(), &effects.recorded());
        for wanted in [
            "`orders`: expected +1 rows, recorded +2",
            "expected a change to `carts` (emptied), none recorded",
            "undeclared change to `audit`: 1",
            "expected event `OrderPlaced`, not emitted",
            "expected external call `inventory.reserve`, not made",
            "undeclared external call `mailer.send`",
            "undeclared cache invalidation `session:1`",
        ] {
            assert!(
                problems.iter().any(|p| p == wanted),
                "missing {wanted:?} in {problems:?}"
            );
        }
    }

    #[test]
    fn clones_share_the_recording() {
        let effects = Effects::new();
        effects.clone().event("Seen");
        assert!(!effects.is_empty());
        effects.clear();
        assert!(!effects.verified());
        assert!(effects.clone().assert_none().is_ok());
        assert!(effects.verified());
        effects.clear();
        assert!(effects.verified(), "clear() keeps the verified flag");
    }

    fn counted(event: Count, call: Count) -> SideEffects {
        SideEffects {
            events: vec![EventEffect {
                name: "Sent".into(),
                count: event,
            }],
            external_calls: vec![ExternalCall {
                service: "mailer".into(),
                operation: "send".into(),
                count: call,
            }],
            ..SideEffects::default()
        }
    }

    fn recording(times: usize) -> Recorded {
        let effects = Effects::new();
        for _ in 0..times {
            effects.event("Sent");
            effects.call("mailer", "send");
        }
        effects.recorded()
    }

    #[test]
    fn exact_counts_are_checked() {
        assert_eq!(
            compare(&counted(Some(2), Some(1)), &recording(3)),
            vec![
                "event `Sent`: expected 2, emitted 3",
                "external call `mailer.send`: expected 1, made 3",
            ]
        );
        assert!(compare(&counted(Some(3), Some(3)), &recording(3)).is_empty());
        assert_eq!(
            compare(&counted(Some(1), Some(1)), &recording(0)),
            vec![
                "expected event `Sent`, not emitted",
                "expected external call `mailer.send`, not made",
            ]
        );
    }

    #[test]
    fn any_count_means_at_least_once() {
        assert!(compare(&counted(None, None), &recording(1)).is_empty());
        assert!(compare(&counted(None, None), &recording(4)).is_empty());
        assert_eq!(
            compare(&counted(None, None), &recording(0)),
            vec![
                "expected event `Sent`, not emitted",
                "expected external call `mailer.send`, not made",
            ]
        );
    }
}
