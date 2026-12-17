//! Tests of the interface guard on tests/fixtures/interfaces: a command, an event and a file.

use std::sync::{Arc, Barrier};

use sdd::{json, Arguments, Failure, Outcome, Report, Runner, TestContext, TestResult};

const HERE: &str = "tests/fixtures/interfaces";

fn tool() -> Runner {
    Runner::new().specs(&[HERE]).strict(true)
}

fn run(runner: Runner) -> Report {
    let args = Arguments {
        quiet: true,
        ..Arguments::default()
    };
    runner.execute(args).expect("the configuration is valid")
}

fn with_greetings(r: Runner) -> Runner {
    r.rule("BR-001", |row| {
        let greet = sdd::context().interface("greet").directory(HERE);
        let seen = greet.call(json!({"name": row.value("name")})).expect("0")?;
        Ok::<_, Failure>(json!({ "printed": seen.text("stdout").trim() }))
    })
}

fn with_roles(r: Runner) -> Runner {
    r.authorization("greet", |role, ctx| {
        let greet = ctx.interface("greet").directory(HERE).env("ROLE", role);
        greet.call(json!({"name": "Ada"})).result()
    })
}

fn greets(ctx: &TestContext) -> TestResult {
    let greet = ctx.interface("greet").directory(HERE);
    let input = json!({"name": "Ada", "environment": {"GREETING": "Hi"}});
    let seen = greet.call(input).expect("0")?;
    assert_eq!(seen.text("stdout"), "Hi, Ada!\n");
    greet.call(json!({"name": "bad"})).expect("ERR-001")?;
    greet.call(json!({})).expect("2")?;
    Ok(())
}

fn takes_words(ctx: &TestContext) -> TestResult {
    let dir = tempfile::tempdir()?;
    let words = dir.path().join("words.json");
    let said =
        ctx.interface("word_said")
            .directory(&dir)
            .receive(|d| match d.payload["word"].as_str() {
                None | Some("bad") => Err("BAD_WORD"),
                Some(word) => {
                    std::fs::write(&words, json!([word]).to_string()).unwrap();
                    Ok(())
                }
            });
    said.call(json!({"payload": {"word": "hi"}}))
        .expect("accepted")?;
    said.call(json!({"payload": {"word": "bad"}}))
        .expect("ERR-001")?;
    said.call(json!({"payload": {"word": 3}}))
        .expect("ERR-001")?;
    ctx.interface("word_list")
        .directory(&dir)
        .call(json!({}))
        .expect("written")?;
    Ok(())
}

/// Keeps a log, in the new directory that sdd makes for the test.
fn logs(ctx: &TestContext, log: &str) -> TestResult {
    ctx.interface("greet")
        .call(json!({"name": "Ada", "environment": {"LOG": log}}))
        .expect("0")?;
    Ok(())
}

#[test]
fn interfaces_are_used_and_covered() {
    let report = run(with_greetings(with_roles(tool()))
        .test("FR-001", "greets", greets)
        .test("FR-002", "takes_words", takes_words)
        .test("FR-003", "logs", |ctx| logs(ctx, "1")));
    assert!(!report.tests_failed, "{:#?}", report.outcomes);
    assert_eq!(report.coverage.len(), 11);
    assert!(!report.strict_failed, "{:#?}", report.coverage);
}

#[test]
fn outcomes_that_no_passing_test_saw_are_missing() {
    let report = run(with_roles(tool())
        .test("FR-001", "around", |_| Ok(()))
        .test("FR-002", "fails", |ctx| {
            ctx.interface("greet")
                .directory(HERE)
                .call(json!({}))
                .expect("0")?;
            Ok(())
        }));
    let Some(Outcome::Failed(message)) = report.outcome("fails") else {
        panic!("{:#?}", report.outcomes);
    };
    assert!(
        message.contains("`greet`: expected 0, got outcome 2"),
        "{message}"
    );
    for (item, status, detail) in [
        (
            "FR-001 Greet someone",
            "unproven",
            "no passing test of it used `greet` through sdd",
        ),
        ("outcome 2 of `greet`", "missing", "no passing test saw it"),
        ("outcome 0 of `greet`", "passed", "1 test(s)"),
    ] {
        let line = report.coverage.iter().find(|l| l.item == item).unwrap();
        assert_eq!((line.status, line.detail.as_str()), (status, detail));
    }
}

#[test]
fn interfaces_that_break_their_contract_fail() {
    type Case = (fn(&TestContext) -> TestResult, &'static str);
    let cases: [Case; 5] = [
        (
            |ctx| {
                ctx.interface("greet")
                    .directory(HERE)
                    .call(json!({"name": "crash"}))
                    .expect("0")?;
                Ok(())
            },
            "gave the outcome 3, which the contract does not declare",
        ),
        (
            |ctx| {
                let input = json!({"name": "Ada", "environment": {"GREETING": "hi"}});
                // A problem that the test does not look at fails it too.
                let _ = ctx.interface("greet").directory(HERE).call(input);
                Ok(())
            },
            "stdout does not match",
        ),
        (
            |ctx| {
                ctx.contract("greet");
                Ok(())
            },
            "is a cli interface",
        ),
        (
            |ctx| {
                let _ = ctx
                    .interface("word_said")
                    .call(json!({}))
                    .expect("accepted");
                Ok(())
            },
            "give the code that reads the event with receive",
        ),
        (
            |ctx| {
                let said = ctx.interface("word_said").receive(|_| -> Result<(), &str> {
                    panic!("boom");
                });
                said.call(json!({"payload": {"word": "hi"}}))
                    .expect("accepted")?;
                Ok(())
            },
            "panicked: boom",
        ),
    ];
    for (test, told) in cases {
        let report = run(tool().test("FR-001", "broken", test));
        let Some(Outcome::Failed(message)) = report.outcome("broken") else {
            panic!("{told}: {:#?}", report.outcomes);
        };
        assert!(message.contains(told), "{message}");
    }
}

fn failure(report: &Report, test: &str) -> String {
    match report.outcome(test) {
        Some(Outcome::Failed(message)) => message.clone(),
        other => panic!("expected {test} to fail, got {other:?}"),
    }
}

#[test]
fn side_effects_of_an_interface_are_checked() {
    let report = run(tool().test("FR-003", "no_file", |ctx| logs(ctx, "")).test(
        "FR-003",
        "unchecked",
        |ctx| {
            let _ = ctx.interface("greet").call(json!({"name": "Ada"}));
            Ok(())
        },
    ));
    for (test, told) in [
        ("no_file", "expected created file `log/*.txt`, none"),
        (
            "unchecked",
            "`greet` was used, but its outcome was never checked: add .expect(...)",
        ),
    ] {
        let message = failure(&report, test);
        assert!(message.contains(told), "{message}");
    }
}

#[test]
fn a_refused_call_that_changes_a_file_fails() {
    let report = run(tool().authorization("greet", |role, ctx| {
        let input = json!({"name": "Ada", "environment": {"LOG": "1"}});
        ctx.interface("greet").call(input).result().unwrap();
        match role {
            "guest" => Err("NOT_ALLOWED"),
            _ => Ok(()),
        }
    }));
    let message = failure(&report, "tool::greet[as-guest]");
    assert!(
        message.contains("undeclared created file `log/Ada.txt`"),
        "{message}"
    );
}

#[test]
fn tests_of_interfaces_run_at_the_same_time() {
    // Each test waits until the other one runs too.
    let both = Arc::new(Barrier::new(2));
    let mut runner = tool();
    for name in ["one", "two"] {
        let both = both.clone();
        runner = runner.test("FR-003", name, move |ctx| {
            both.wait();
            logs(ctx, "1")?;
            both.wait();
            Ok(())
        });
    }
    let args = Arguments {
        quiet: true,
        test_threads: Some(2),
        ..Arguments::default()
    };
    let report = runner.execute(args).unwrap();
    assert!(!report.tests_failed, "{:#?}", report.outcomes);
    let line = report
        .coverage
        .iter()
        .find(|l| l.item.starts_with("FR-003"))
        .unwrap();
    assert_eq!((line.status, line.detail.as_str()), ("passed", "2 test(s)"));
}

#[test]
fn a_service_that_the_wiring_does_not_have_fails() {
    let report = run(tool().test("FR-001", "service", |ctx| {
        ctx.service("printer").address()?;
        Ok(())
    }));
    let message = failure(&report, "service");
    assert!(message.contains("printer"), "{message}");
}

#[test]
fn a_failure_of_the_guard_is_not_a_denial() {
    let ir = r#"{"sdd_ir": 4, "specs": [{"source": "x", "spec": {"feature": "x", "title": "X",
        "contracts": {"go": {"kind": "cli", "mode": "exchange", "outcomes": ["0"], "roles": true,
                             "input": {}}},
        "security": {"authz": {"guest": []}, "denied_error": null}}}]}"#;
    let runner = Runner::new().with_ir_json(ir).unwrap();
    let report = run(runner.authorization("go", |_role, ctx| {
        let go = ctx.interface("go").receive(|_| Ok::<_, &str>(()));
        go.call(json!({})).result()
    }));
    let message = failure(&report, "x::go[as-guest]");
    assert!(
        message.contains("sdd uses the real one, not a function"),
        "{message}"
    );
}
