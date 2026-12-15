//! End-to-end tests of the runner on tests/fixtures/calc.spec.yaml (read through
//! `sdd export`, so the sdd CLI must be installed).

use sdd::{json, Arguments, Effects, Outcome, Report, Runner, StateMachine};
use serde::Serialize;

#[derive(Serialize)]
struct AddInput {
    a: i64,
    b: i64,
}

fn add(a: i64, b: i64, events: Option<&Effects>, role: &str) -> Result<i64, &'static str> {
    if role != "user" {
        return Err("FORBIDDEN");
    }
    if a >= 1000 || b >= 1000 {
        return Err("TOO_BIG");
    }
    if let Some(events) = events {
        events.event("Added");
    }
    Ok(a + b)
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
        .specs(&["tests/fixtures"])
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

fn with_authz(r: Runner) -> Runner {
    r.authorization("add", |role, effects| {
        add(1, 2, Some(effects), role).map(|_| ())
    })
}

fn with_test(r: Runner) -> Runner {
    r.test("FR-001", "add_numbers", |ctx| {
        let events = ctx.effects();
        let sum = ctx.contract("add").call(&AddInput { a: 1, b: 2 }, |i| {
            add(i.a, i.b, Some(&events), "user")
        })?;
        assert_eq!(sum, 3);
        ctx.effects().verify()?;
        Ok(())
    })
}

fn complete() -> Runner {
    with_test(with_authz(with_perf(with_door(with_rule(base())))))
}

fn quiet() -> Arguments {
    Arguments {
        quiet: true,
        test_threads: Some(1),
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
    let runner = with_authz(with_perf(with_door(with_rule(base())))).test("FR-001", "add", |ctx| {
        ctx.effects().event("Added");
        ctx.effects().event("Oops");
        ctx.effects().verify()?;
        Ok(())
    });
    let message = failure(&run(runner), "add");
    assert!(message.contains("undeclared event `Oops`"), "{message}");
}

#[test]
fn contract_input_is_validated() {
    let runner = with_authz(with_perf(with_door(with_rule(base())))).test("FR-001", "add", |ctx| {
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
fn undeclared_error_fails() {
    let runner = with_authz(with_perf(with_door(with_rule(base())))).test("FR-001", "add", |ctx| {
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
    let runner = with_authz(with_perf(with_door(with_rule(base())))).test("FR-001", "add", |ctx| {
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
        .authorization("add", |_role, effects| {
            add(1, 2, Some(effects), "user").map(|_| ())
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
        with_test(with_perf(with_door(with_rule(base())))).authorization("add", |role, effects| {
            effects.event("Audit");
            add(1, 2, None, role).map(|_| ())
        });
    let message = failure(&run(runner), "calc::add[as-guest]");
    assert!(
        message.contains("refused call had side effects"),
        "{message}"
    );
    assert!(message.contains("undeclared event `Audit`"), "{message}");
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

// --- side-effect counts and the automatic check (tests/fixtures-effects) ---------

fn notify() -> Runner {
    Runner::new().specs(&["tests/fixtures-effects"])
}

fn send(effects: &Effects, times: usize) {
    for _ in 0..times {
        effects.event("Sent");
        effects.call("mailer", "send");
    }
}

fn passed(report: &Report, test: &str) {
    assert_eq!(
        report.outcome(test),
        Some(&Outcome::Passed),
        "{:#?}",
        report.outcomes
    );
}

#[test]
fn event_and_call_counts_are_checked() {
    let report = run(notify()
        .test("FR-002", "three", |ctx| {
            send(&ctx.effects(), 3);
            ctx.effects().verify()?;
            Ok(())
        })
        .test("FR-002", "two", |ctx| {
            send(&ctx.effects(), 2);
            ctx.effects().verify()?;
            Ok(())
        })
        .test("FR-002", "none", |ctx| {
            ctx.effects().verify()?;
            Ok(())
        })
        .test("FR-001", "default_count_is_one", |ctx| {
            ctx.effects().event("Sent");
            ctx.effects().event("Sent");
            ctx.effects().verify()?;
            Ok(())
        }));
    assert_eq!(
        failure(&report, "three"),
        "side effects do not match FR-002:\n  - event `Sent`: expected 2, emitted 3"
    );
    // `count: any` accepts any number of calls but at least one.
    passed(&report, "two");
    assert_eq!(
        failure(&report, "none"),
        "side effects do not match FR-002:\n  - expected event `Sent`, not emitted\n  \
         - expected external call `mailer.send`, not made"
    );
    assert_eq!(
        failure(&report, "default_count_is_one"),
        "side effects do not match FR-001:\n  - event `Sent`: expected 1, emitted 2"
    );
}

#[test]
fn requirement_test_without_verify_passes_when_effects_match() {
    let report = run(notify().test("FR-001", "send", |ctx| {
        ctx.effects().event("Sent");
        Ok(())
    }));
    passed(&report, "send");
}

#[test]
fn requirement_test_without_verify_fails_when_effects_differ() {
    let report = run(
        notify().test_for(&["FR-003", "FR-001", "FR-002"], "send", |ctx| {
            ctx.effects().event("Sent");
            ctx.effects().event("Oops");
            Ok(())
        }),
    );
    assert_eq!(
        failure(&report, "send"),
        "side effects do not match FR-001 (checked after the test, which did not call \
         verify() or assert_none()):\n  - undeclared event `Oops`"
    );
}

#[test]
fn assert_none_replaces_the_automatic_check() {
    let report = run(notify()
        .test("FR-001", "failure_path", |ctx| {
            ctx.effects().assert_none()?;
            Ok(())
        })
        .test("FR-001", "effects_after_assert_none", |ctx| {
            ctx.effects().assert_none()?;
            ctx.effects().event("Oops");
            Ok(())
        })
        .test("FR-001", "not_none", |ctx| {
            ctx.effects().event("Sent");
            ctx.effects().assert_none()?;
            Ok(())
        }));
    passed(&report, "failure_path");
    // The flag is set: nothing is checked after the test.
    passed(&report, "effects_after_assert_none");
    assert_eq!(
        failure(&report, "not_none"),
        "expected no side effects:\n  - undeclared event `Sent`"
    );
}

#[test]
fn failing_test_keeps_its_own_failure() {
    let report = run(notify().test("FR-001", "fails", |ctx| {
        ctx.effects().event("Oops");
        Err("its own failure".into())
    }));
    assert_eq!(failure(&report, "fails"), "its own failure");
}

#[test]
fn requirement_without_side_effects_is_not_checked() {
    let report = run(notify().test("FR-003", "anything", |ctx| {
        ctx.effects().event("Whatever");
        Ok(())
    }));
    passed(&report, "anything");
}

#[test]
fn ir_version_1_is_rejected() {
    let error = Runner::new()
        .with_ir_json(r#"{"sdd_ir": 1, "specs": []}"#)
        .unwrap()
        .execute(quiet())
        .unwrap_err();
    assert!(
        error.contains("spec document version 1 is not supported (expected 2)"),
        "{error}"
    );
}
