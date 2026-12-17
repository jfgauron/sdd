//! What the environment variables of the test process do. They belong to the whole process:
//! this file has one test, so that no other one runs at the same time.

use std::sync::{Arc, Mutex};

use sdd::{json, Arguments, Report, Runner};

fn run(runner: Runner) -> Result<Report, String> {
    runner.execute(Arguments {
        quiet: true,
        ..Arguments::default()
    })
}

fn calc() -> Runner {
    Runner::new().specs(&["tests/fixtures/calc.spec.yaml"])
}

#[test]
fn the_environment_says_how_tests_run() {
    let threads = Arc::new(Mutex::new(Vec::new()));
    let seen = threads.clone();
    let runner = calc().rule("BR-001", move |_row| {
        seen.lock().unwrap().push(std::thread::current().id());
        Ok::<_, &str>(json!({}))
    });
    std::env::set_var("RUST_TEST_THREADS", "1");
    run(runner).unwrap();
    assert_eq!(*threads.lock().unwrap(), [std::thread::current().id(); 4]);

    std::env::set_var("RUST_TEST_THREADS", "many");
    let error = run(calc()).unwrap_err();
    assert!(error.contains("RUST_TEST_THREADS is \"many\""), "{error}");
    std::env::remove_var("RUST_TEST_THREADS");

    std::env::remove_var("SDD_SESSION");
    let report = run(calc().strict(true).test("FR-001", "adds", |ctx| {
        ctx.contract("add")
            .call(&json!({"a": 1, "b": 2}), |_| Ok::<_, &str>(3))?;
        Ok(())
    }))
    .unwrap();
    assert!(!report.tests_failed, "{:#?}", report.outcomes);
    assert!(report.strict_failed);
    let line = &report.coverage[0];
    assert_eq!(line.status, "unproven");
    assert!(line.detail.contains("`sdd test`"), "{}", line.detail);
}
