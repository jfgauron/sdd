//! End-to-end tests of the runner on tests/fixtures/calc.spec.yaml (read through
//! `sdd export`, so the sdd CLI must be installed). Run them with `sdd test -- cargo test`.

use std::path::Path;

use sdd::{
    json, Arguments, Failure, Outcome, Report, Runner, StateMachine, TestContext, TestResult,
};
use serde::Serialize;

#[derive(Serialize)]
struct AddInput {
    a: i64,
    b: i64,
}

/// Writes added.log in `directory`, if there is one.
fn add(a: i64, b: i64, directory: Option<&Path>, role: &str) -> Result<i64, &'static str> {
    if role != "user" {
        return Err("FORBIDDEN");
    }
    if a >= 1000 || b >= 1000 {
        return Err("TOO_BIG");
    }
    if let Some(directory) = directory {
        write(directory, "added.log");
    }
    Ok(a + b)
}

fn write(directory: &Path, name: &str) {
    std::fs::write(directory.join(name), "x").unwrap();
}

fn sign(n: i64) -> Result<&'static str, &'static str> {
    match n {
        1000.. => Err("TOO_BIG"),
        ..=-1 => Ok("negative"),
        0 => Ok("zero"),
        _ => Ok("positive"),
    }
}

struct Door {
    allow_same: bool,
}

impl StateMachine for Door {
    type Entity = String;
    type Error = String;

    fn start(&self, state: &str) -> String {
        state.to_owned()
    }

    fn apply(&self, door: &mut String, target: &str) -> Result<(), String> {
        if door == target && !self.allow_same {
            return Err("already there".into());
        }
        *door = target.to_owned();
        Ok(())
    }

    fn state_of(&self, door: &String) -> String {
        door.clone()
    }
}

fn base() -> Runner {
    Runner::new()
        .specs(&["tests/fixtures/calc.spec.yaml"])
        .strict(true)
        .perf_runs(5)
}

fn with_rule(r: Runner) -> Runner {
    r.rule("BR-001", |row| {
        sign(row.get("n")).map(|s| json!({ "sign": s }))
    })
}

fn with_door(r: Runner) -> Runner {
    r.state_machine("door", Door { allow_same: false })
}

fn with_perf(r: Runner) -> Runner {
    r.performance("add", || {
        || {
            let _ = add(1, 2, None, "user");
        }
    })
}

/// Calls add through its contract, in a new directory.
fn add_as(
    ctx: &TestContext,
    f: impl Fn(&Path) -> Result<i64, &'static str>,
) -> Result<i64, Failure> {
    let directory = tempfile::tempdir().unwrap();
    ctx.contract("add")
        .directory(&directory)
        .call(&AddInput { a: 1, b: 2 }, |_| f(directory.path()))
}

fn with_authz(r: Runner) -> Runner {
    r.authorization("add", |role, ctx| {
        add_as(ctx, |directory| add(1, 2, Some(directory), role)).map(drop)
    })
}

fn adds(ctx: &TestContext) -> TestResult {
    let sum = add_as(ctx, |directory| add(1, 2, Some(directory), "user"))?;
    assert_eq!(sum, 3);
    Ok(())
}

fn with_test(r: Runner) -> Runner {
    r.test("FR-001", "add_numbers", adds)
}

/// All bindings, and `test` for FR-001.
fn testing(test: impl Fn(&TestContext) -> TestResult + Send + Sync + 'static) -> Runner {
    with_authz(with_perf(with_door(with_rule(base())))).test("FR-001", "add", test)
}

fn complete() -> Runner {
    with_test(with_authz(with_perf(with_door(with_rule(base())))))
}

fn quiet() -> Arguments {
    Arguments {
        quiet: true,
        ..Arguments::default()
    }
}

fn run(runner: Runner) -> Report {
    runner
        .execute(quiet())
        .expect("runner configuration is valid")
}

fn failure(report: &Report, test: &str) -> String {
    match report.outcome(test) {
        Some(Outcome::Failed(message)) => message.clone(),
        other => panic!("expected {test} to fail, got {other:?}"),
    }
}

#[test]
fn everything_passes_and_is_covered() {
    let report = run(complete());
    assert!(!report.tests_failed, "{:#?}", report.outcomes);
    assert!(!report.strict_failed);
    assert_eq!(report.coverage.len(), 5);
    assert!(
        report.coverage.iter().all(|line| line.status == "passed"),
        "{:#?}",
        report.coverage
    );
    // 1 test + 4 rows + 2 states + 1 performance + 2 authorization cells
    assert_eq!(report.outcomes.len(), 10);
}

#[test]
fn wrong_rule_output_is_reported() {
    let runner = with_test(with_authz(with_perf(with_door(base())))).rule("BR-001", |row| {
        let n: i64 = row.get("n");
        sign(n).map(|s| json!({ "sign": if n == 0 { "positive" } else { s } }))
    });
    let report = run(runner);
    let message = failure(&report, "calc::BR-001[2]");
    assert!(message.contains("BR-001 row 2 (n=0)"), "{message}");
    assert!(
        message.contains(r#"sign: expected "zero", got "positive""#),
        "{message}"
    );
}

#[test]
fn rule_row_expecting_an_error() {
    let runner = with_test(with_authz(with_perf(with_door(base())))).rule("BR-001", |_row| {
        Ok::<_, &str>(json!({ "sign": "positive" }))
    });
    let message = failure(&run(runner), "calc::BR-001[4]");
    assert!(
        message.contains("expected ERR-001, but it returned"),
        "{message}"
    );
}

#[test]
fn forbidden_transition_accepted_fails() {
    let runner = with_test(with_authz(with_perf(with_rule(base()))))
        .state_machine("door", Door { allow_same: true });
    let message = failure(&run(runner), "calc::door[closed]");
    assert!(
        message.contains("closed -> closed is forbidden but was accepted"),
        "{message}"
    );
}

#[test]
fn undeclared_side_effect_fails() {
    let report = run(testing(|ctx| {
        add_as(ctx, |directory| {
            write(directory, "oops");
            add(1, 2, Some(directory), "user")
        })?;
        Ok(())
    }));
    assert_eq!(
        failure(&report, "add"),
        "side effects do not match FR-001:\n  - undeclared created file `oops`"
    );
}

#[test]
fn side_effect_that_does_not_happen_fails() {
    let report = run(testing(|ctx| {
        add_as(ctx, |_| Ok(3))?;
        Ok(())
    }));
    let message = failure(&report, "add");
    assert!(
        message.contains("expected created file `added.log`, none"),
        "{message}"
    );
}

#[test]
fn parallel_tests_are_seen_apart() {
    let mut runner = with_authz(with_perf(with_door(base()))).rule("BR-001", |row| {
        // It runs in the same process while others call functions, and leaves files meanwhile.
        let directory = tempfile::tempdir().unwrap();
        write(directory.path(), "noise");
        std::thread::sleep(std::time::Duration::from_millis(50));
        sign(row.get("n")).map(|s| json!({ "sign": s }))
    });
    for n in 0..12 {
        runner = runner.test("FR-001", &format!("good_{n}"), adds);
        runner = runner.test("FR-001", &format!("bad_{n}"), move |ctx| {
            add_as(ctx, |directory| {
                write(directory, &format!("oops_{n}"));
                add(1, 2, Some(directory), "user")
            })?;
            Ok(())
        });
    }
    let args = Arguments {
        test_threads: Some(16),
        ..quiet()
    };
    let report = runner.execute(args).unwrap();
    assert_eq!(report.outcomes.len(), 33);
    for (name, outcome) in &report.outcomes {
        let expected = match name.strip_prefix("bad_") {
            Some(n) => Outcome::Failed(format!(
                "side effects do not match FR-001:\n  - undeclared created file `oops_{n}`"
            )),
            None => Outcome::Passed,
        };
        assert_eq!(outcome, &expected, "{name}");
    }
}

#[test]
fn performance_runs_alone_after_the_others() {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static RUNNING: AtomicUsize = AtomicUsize::new(0);
    static ENDED: AtomicUsize = AtomicUsize::new(0);
    let mut runner = with_rule(base()).performance("add", || {
        || {
            assert_eq!(RUNNING.load(Ordering::SeqCst), 0);
            assert_eq!(ENDED.load(Ordering::SeqCst), 8);
        }
    });
    for n in 0..8 {
        runner = runner.test("BR-001", &format!("slow_{n}"), |_| {
            RUNNING.fetch_add(1, Ordering::SeqCst);
            std::thread::sleep(std::time::Duration::from_millis(50));
            RUNNING.fetch_sub(1, Ordering::SeqCst);
            ENDED.fetch_add(1, Ordering::SeqCst);
            Ok(())
        });
    }
    let args = Arguments {
        test_threads: Some(16),
        ..quiet()
    };
    let report = runner.execute(args).unwrap();
    assert!(!report.tests_failed, "{:#?}", report.outcomes);
}

#[test]
fn contract_input_is_validated() {
    let runner = testing(|ctx| {
        ctx.contract("add")
            .call(&json!({ "a": 1, "b": "2" }), |_| Ok::<_, &str>(3))?;
        Ok(())
    });
    let message = failure(&run(runner), "add");
    assert!(
        message.contains("add input violates its schema"),
        "{message}"
    );
    assert!(message.contains("b:"), "{message}");
}

#[test]
fn contract_output_is_validated() {
    let report = run(testing(|ctx| {
        let input = AddInput { a: 1, b: 2 };
        // A problem that the test does not look at fails it too.
        let _ = ctx.contract("add").call(&input, |_| Ok::<_, &str>("3"));
        Ok(())
    }));
    let message = failure(&report, "add");
    assert!(
        message.contains("add output violates its schema"),
        "{message}"
    );
}

#[test]
fn a_panic_in_the_function_fails_the_test() {
    let report = run(testing(|ctx| {
        add_as(ctx, |_| panic!("boom"))?;
        Ok(())
    }));
    assert_eq!(failure(&report, "add"), "panicked: boom");
}

#[test]
fn undeclared_error_fails() {
    let runner = testing(|ctx| {
        ctx.contract("add")
            .call(&AddInput { a: 1, b: 2 }, |_| Err::<i64, _>("UNUSED"))?;
        Ok(())
    });
    let message = failure(&run(runner), "add");
    assert!(
        message.contains("which the contract does not declare in raises"),
        "{message}"
    );
}

#[test]
fn expected_error_helper() {
    let runner = testing(|ctx| {
        let guard = ctx.contract("add");
        guard.expect_error("ERR-001", &AddInput { a: 1000, b: 1 }, |i| {
            add(i.a, i.b, None, "user")
        })?;
        guard.expect_error("ERR-001", &AddInput { a: 1, b: 1 }, |i| {
            add(i.a, i.b, None, "user")
        })?;
        Ok(())
    });
    let message = failure(&run(runner), "add");
    assert!(
        message.contains("expected ERR-001 (TOO_BIG), but `add` succeeded"),
        "{message}"
    );
}

#[test]
fn forbidden_role_that_gets_through_fails() {
    let runner = with_test(with_perf(with_door(with_rule(base()))))
        .authorization("add", |_role, ctx| {
            add_as(ctx, |directory| add(1, 2, Some(directory), "user")).map(drop)
        });
    let message = failure(&run(runner), "calc::add[as-guest]");
    assert!(
        message.contains("role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))"),
        "{message}"
    );
}

#[test]
fn refused_call_with_side_effects_fails() {
    let runner =
        with_test(with_perf(with_door(with_rule(base())))).authorization("add", |role, ctx| {
            add_as(ctx, |directory| {
                write(directory, "audit");
                add(1, 2, Some(directory), role)
            })
            .map(drop)
        });
    let message = failure(&run(runner), "calc::add[as-guest]");
    assert!(
        message.contains("refused call had side effects"),
        "{message}"
    );
    assert!(
        message.contains("undeclared created file `audit`"),
        "{message}"
    );
}

#[test]
fn refused_call_that_nobody_saw_fails() {
    let runner = with_test(with_perf(with_door(with_rule(base()))))
        .authorization("add", |role, _ctx| add(1, 2, None, role).map(drop));
    let message = failure(&run(runner), "calc::add[as-guest]");
    assert!(
        message.contains("nobody saw what the refused call of `add` did"),
        "{message}"
    );
}

#[test]
fn unknown_test_id_is_a_configuration_error() {
    let error = base()
        .test("FR-042", "nope", |_| Ok(()))
        .execute(quiet())
        .unwrap_err();
    assert!(error.contains("unknown spec item 'FR-042'"), "{error}");
}

#[test]
fn binding_for_unknown_rule_is_a_configuration_error() {
    let error = base()
        .rule("BR-009", |_row| Ok::<_, &str>(json!({})))
        .execute(quiet())
        .unwrap_err();
    assert!(error.contains(".rule(\"BR-009\")"), "{error}");
}

#[test]
fn missing_requirement_test_fails_strict_mode() {
    let report = run(with_authz(with_perf(with_door(with_rule(base())))));
    assert!(!report.tests_failed);
    assert!(report.strict_failed);
    let line = report
        .coverage
        .iter()
        .find(|l| l.item.starts_with("FR-001"))
        .unwrap();
    assert_eq!(line.status, "missing");
}

#[test]
fn strict_mode_is_not_enforced_on_filtered_runs() {
    let runner = with_authz(with_perf(with_door(with_rule(base()))));
    let args = Arguments {
        filter: Some("BR-001".into()),
        ..quiet()
    };
    let report = runner.execute(args).unwrap();
    assert!(!report.strict_failed);
}

#[test]
fn missing_binding_is_skipped_and_reported() {
    let report = run(with_test(with_authz(with_perf(with_rule(base())))));
    assert!(matches!(
        report.outcome("calc::door[open]"),
        Some(Outcome::Skipped(_))
    ));
    let line = report
        .coverage
        .iter()
        .find(|l| l.item == "state machine `door`")
        .unwrap();
    assert_eq!(line.status, "skipped");
    assert!(
        line.detail.contains(r#".state_machine("door", ...)"#),
        "{}",
        line.detail
    );
    assert!(report.strict_failed);
}

#[test]
fn failing_test_keeps_its_own_failure() {
    let report = run(testing(|ctx| {
        add_as(ctx, |_| Ok(3))?;
        Err("its own failure".into())
    }));
    assert_eq!(failure(&report, "add"), "its own failure");
}

#[test]
fn ir_version_1_is_rejected() {
    let error = Runner::new()
        .with_ir_json(r#"{"sdd_ir": 1, "specs": []}"#)
        .unwrap()
        .execute(quiet())
        .unwrap_err();
    assert!(
        error.contains("spec document version 1 is not supported (expected 4)"),
        "{error}"
    );
}
