//! The tests start again in a process that sdd sees from its start: `cargo test` alone does what
//! `sdd test` does.

use crate::session::not_seen;

/// Does not return when it started the tests again. When it cannot, the tests tell why.
#[cfg(unix)]
pub(crate) fn observe() {
    use std::os::unix::process::CommandExt;

    let seen = not_seen().is_none();
    let told = std::env::var_os("SDD_UNSEEN").is_some_and(|why| !why.is_empty());
    if seen || told || std::env::args_os().any(|argument| argument == "--list") {
        return;
    }
    if let Ok(program) = std::env::current_exe() {
        let _ = std::process::Command::new(crate::runner::sdd_bin())
            .args(["test", "--"])
            .arg(program)
            .args(std::env::args_os().skip(1))
            .exec();
    }
}

#[cfg(not(unix))]
pub(crate) fn observe() {}
