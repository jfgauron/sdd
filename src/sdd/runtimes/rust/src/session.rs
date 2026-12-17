//! What a test says to `sdd test`, which sees everything that leaves the program. See
//! "The session protocol" in docs/development.md of sdd.

use std::collections::BTreeMap;
use std::fmt::Display;
use std::fs::{self, File};
use std::io::{BufRead, BufReader, ErrorKind, Write};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{json, Value};

use crate::gate::{Closed, GATE};
use crate::interface::Delivery;
use crate::runner::{crate_root, sdd_command};
use crate::Failure;

fn session() -> Option<PathBuf> {
    std::env::var_os("SDD_SESSION")
        .filter(|directory| !directory.is_empty())
        .map(PathBuf::from)
}

/// Why side effects cannot be proven in this run.
pub(crate) fn not_seen() -> Option<String> {
    if session().is_some() {
        return None;
    }
    Some(
        std::env::var("SDD_UNSEEN")
            .ok()
            .filter(|why| !why.is_empty())
            .unwrap_or_else(|| {
                "run the tests with `sdd test`: nobody saw what this test did".into()
            }),
    )
}

/// What one test says to the session.
pub(crate) struct Talk {
    id: u64,
    test: String,
    specs: Vec<String>,
    requirements: Vec<String>, // feature:FR-001
    /// `sdd test` gives it the turn to call functions at its first request.
    functions: bool,
    state: Mutex<State>,
}

#[derive(Default)]
struct State {
    used: bool,
    denied: bool,
    problems: Vec<String>,
    unchecked: BTreeMap<u64, String>, // answer -> name of the interface
}

#[derive(Default, Deserialize)]
#[serde(default)]
pub(crate) struct Told {
    ok: bool,
    problem: String,
    pub(crate) outcome: String,
    pub(crate) error: Option<String>,
    pub(crate) observation: Value,
    pub(crate) given: Delivery,
    pub(crate) refused: Vec<String>,
    address: String,
    received: Vec<Received>,
    pub(crate) problems: Vec<String>,
    pub(crate) proven: Vec<String>,
    pub(crate) unproven: BTreeMap<String, String>,
}

/// A number that nothing else in this process has.
pub(crate) fn number() -> u64 {
    static NEXT: AtomicU64 = AtomicU64::new(1);
    NEXT.fetch_add(1, Ordering::Relaxed)
}

impl Talk {
    pub(crate) fn new(
        test: &str,
        specs: Vec<String>,
        requirements: Vec<String>,
        functions: bool,
    ) -> Self {
        let id = number();
        Talk {
            id,
            // Two runners of one process can have a test with the same name.
            test: format!("{test} #{id}"),
            specs,
            requirements,
            functions,
            state: Mutex::default(),
        }
    }

    pub(crate) fn id(&self) -> u64 {
        self.id
    }

    /// Send one request. Without a session, interfaces work, and nobody sees side effects.
    /// A problem fails the test, also if the test ignores the result.
    pub(crate) fn ask(&self, step: &str, mut request: Value) -> Result<Told, Failure> {
        let told = match (session(), step) {
            (Some(directory), _) => {
                if self.functions {
                    GATE.take_turn(self.id);
                }
                self.state.lock().unwrap().used = true;
                request["do"] = step.into();
                request["test"] = self.test.as_str().into();
                request["specs"] = json!(absolute(&self.specs));
                request["requirements"] = json!(self.requirements);
                if matches!(step, "exchange" | "prepare") {
                    let environ: BTreeMap<String, String> = std::env::vars_os()
                        .map(|(k, v)| {
                            (
                                k.to_string_lossy().into_owned(),
                                v.to_string_lossy().into_owned(),
                            )
                        })
                        .collect();
                    request["environ"] = json!(environ);
                }
                GATE.pause(self.id, || ask_session(&directory, &request))
            }
            (None, "begin" | "end") => return Ok(Told::default()),
            (None, "service") => Err(format!(
                "a test uses the service {}: {}",
                request["service"],
                not_seen().unwrap_or_default()
            )),
            (None, _) => {
                request["step"] = step.into();
                ask_exchange(&self.specs, &request)
            }
        };
        told.map_err(|problem| self.problem(problem))
    }

    /// Stop the other tests of this process while a function of the project runs.
    pub(crate) fn alone(&self) -> Option<Closed<'static>> {
        session().map(|_| GATE.close(self.id))
    }

    /// End the test: the problems that sdd found, and what the test proved.
    pub(crate) fn finish(&self) -> Result<Told, Failure> {
        let state = self.state.lock().unwrap();
        let (used, denied) = (state.used, state.denied);
        drop(state);
        if !used {
            return Ok(Told::default());
        }
        self.ask("finish", json!({ "denied": denied }))
    }

    /// The test is of a role that was refused.
    pub(crate) fn deny(&self) {
        self.state.lock().unwrap().denied = true;
    }

    /// Note what fails the test, whatever the test does with the result.
    pub(crate) fn problem(&self, problem: impl Into<String>) -> Failure {
        let problem = problem.into();
        self.state.lock().unwrap().problems.push(problem.clone());
        Failure::new(problem)
    }

    /// An interface called `name` answered; gives the number of the answer.
    pub(crate) fn answered(&self, name: &str) -> u64 {
        let answer = number();
        let mut state = self.state.lock().unwrap();
        state.unchecked.insert(answer, name.to_owned());
        answer
    }

    pub(crate) fn checked(&self, answer: u64) {
        self.state.lock().unwrap().unchecked.remove(&answer);
    }

    /// The problems that the test saw, and the answers that it never checked.
    pub(crate) fn problems(&self) -> Vec<String> {
        let state = self.state.lock().unwrap();
        let mut problems = state.problems.clone();
        if !self.requirements.is_empty() {
            problems.extend(state.unchecked.values().map(|name| {
                format!("`{name}` was used, but its outcome was never checked: add .expect(...)")
            }));
        }
        problems
    }
}

fn absolute(specs: &[String]) -> Vec<PathBuf> {
    let root = std::path::absolute(crate_root()).unwrap_or_else(|_| crate_root());
    specs.iter().map(|path| root.join(path)).collect()
}

/// Take a free place of the session, write one line there and read one line.
fn ask_session(session: &Path, request: &Value) -> Result<Told, String> {
    let failed = |e: std::io::Error| format!("cannot talk to `sdd test`: {e}");
    let place = Place::claim(session)?;
    let mut ask = File::options()
        .write(true)
        .open(place.0.join("ask"))
        .map_err(failed)?;
    ask.write_all(format!("{request}\n").as_bytes())
        .map_err(failed)?;
    drop(ask);
    let mut line = String::new();
    BufReader::new(File::open(place.0.join("answer")).map_err(failed)?)
        .read_line(&mut line)
        .map_err(failed)?;
    read(line.as_bytes())
}

/// A place of the session that nobody else uses, until it is dropped.
struct Place(PathBuf);

impl Place {
    fn claim(session: &Path) -> Result<Self, String> {
        let failed = |e: std::io::Error| format!("cannot find `sdd test`: {e}");
        let places = fs::read_dir(session).map_err(failed)?.count();
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(600) {
            for number in 0..places {
                let place = session.join(number.to_string());
                match File::create_new(place.join("claimed")) {
                    Ok(_) => return Ok(Place(place)),
                    // The session has other directories too.
                    Err(e)
                        if matches!(e.kind(), ErrorKind::AlreadyExists | ErrorKind::NotFound) => {}
                    Err(e) => return Err(failed(e)),
                }
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        Err("`sdd test` does not answer".into())
    }
}

impl Drop for Place {
    fn drop(&mut self) {
        let _ = fs::remove_file(self.0.join("claimed"));
    }
}

/// Send one request to `sdd exchange`.
fn ask_exchange(specs: &[String], request: &Value) -> Result<Told, String> {
    let failed = |e: &dyn Display| format!("`sdd exchange` failed: {e}");
    let mut child = sdd_command("exchange", specs)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| failed(&e))?;
    let mut stdin = child.stdin.take().expect("stdin is piped");
    let request = request.to_string();
    // A thread writes while this one reads. If sdd stops early, its exit status tells why.
    let writer = std::thread::spawn(move || stdin.write_all(request.as_bytes()));
    let output = child.wait_with_output().map_err(|e| failed(&e))?;
    let _ = writer.join();
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(failed(&format!("{}\n{}", output.status, stderr.trim())));
    }
    read(&output.stdout)
}

fn read(answer: &[u8]) -> Result<Told, String> {
    let told: Told = serde_json::from_slice(answer)
        .map_err(|e| format!("cannot read the answer of sdd: {e}"))?;
    if told.ok {
        Ok(told)
    } else {
        Err(told.problem)
    }
}

/// What arrived at a service: a call has an `operation`, a `request` and a `body`; an event
/// has an `event` and a `body`.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Received {
    pub operation: Option<String>,
    pub request: Option<String>,
    pub event: Option<String>,
    pub body: Value,
}

/// A service of `tests/wiring.yaml`. Get one with `ctx.service("name")`. What a test does
/// there is its setup, not a side effect.
pub struct Service {
    pub(crate) name: String,
    pub(crate) talk: Arc<Talk>,
}

impl Service {
    /// Where the test can prepare or read it.
    pub fn address(&self) -> Result<String, Failure> {
        Ok(self.ask(json!({}))?.address)
    }

    /// Say what a fake answers in this test, for example
    /// `answer("charge", [json!({"status": 402})])`. With several, each request gets the
    /// next one; the last one is for all that follow.
    pub fn answer(
        &self,
        operation: &str,
        answers: impl IntoIterator<Item = Value>,
    ) -> Result<(), Failure> {
        let answers: Vec<Value> = answers.into_iter().collect();
        self.ask(json!({ "operation": operation, "answers": answers }))?;
        Ok(())
    }

    /// What arrived in this test.
    pub fn received(&self) -> Result<Vec<Received>, Failure> {
        Ok(self.ask(json!({ "received": true }))?.received)
    }

    fn ask(&self, mut request: Value) -> Result<Told, Failure> {
        request["service"] = self.name.as_str().into();
        self.talk.ask("service", request)
    }
}
