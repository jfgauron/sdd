//! Keeps tests of one process apart while `sdd test` looks at a function. Linux cannot tell
//! which thread of a process asked for something, so the code of other tests waits then.
//! Interfaces run outside the process: tests that use them run beside each other.

use std::collections::BTreeMap;
use std::sync::{Condvar, Mutex, MutexGuard};

/// Every runner of this process shares one, because `sdd test` looks at the whole process.
pub(crate) static GATE: Gate = Gate {
    state: Mutex::new(State {
        running: BTreeMap::new(),
        turn: None,
        closed: 0,
    }),
    changed: Condvar::new(),
};

pub(crate) struct Gate {
    state: Mutex<State>,
    changed: Condvar,
}

struct State {
    /// Test -> how many of its threads wait for sdd. At 0, its own code runs.
    running: BTreeMap<u64, usize>,
    /// The only test that can call functions, until it ends.
    turn: Option<u64>,
    /// Above 0, only the test that has the turn runs.
    closed: usize,
}

impl State {
    fn lets_in(&self, test: u64) -> bool {
        self.closed == 0 || self.turn == Some(test)
    }
}

impl Gate {
    fn wait<'a>(
        &self,
        state: MutexGuard<'a, State>,
        ready: impl Fn(&State) -> bool,
    ) -> MutexGuard<'a, State> {
        self.changed.wait_while(state, |s| !ready(s)).unwrap()
    }

    /// The code of `test` starts.
    pub(crate) fn enter(&self, test: u64) {
        let mut state = self.wait(self.state.lock().unwrap(), |s| s.lets_in(test));
        state.running.insert(test, 0);
    }

    /// `test` ended, also for sdd.
    pub(crate) fn leave(&self, test: u64) {
        let mut state = self.state.lock().unwrap();
        state.running.remove(&test);
        if state.turn == Some(test) {
            state.turn = None;
        }
        self.changed.notify_all();
    }

    /// Run `wait`, in which `test` only waits for something else.
    pub(crate) fn pause<T>(&self, test: u64, wait: impl FnOnce() -> T) -> T {
        self.count(self.state.lock().unwrap(), test, 1);
        let result = wait();
        let state = self.wait(self.state.lock().unwrap(), |s| s.lets_in(test));
        self.count(state, test, -1);
        result
    }

    fn count(&self, mut state: MutexGuard<State>, test: u64, change: isize) {
        if let Some(waiting) = state.running.get_mut(&test) {
            *waiting = waiting.saturating_add_signed(change);
        }
        self.changed.notify_all();
    }

    /// Wait until no other test can call functions. `test` keeps the turn until it ends:
    /// `sdd test` gives turns in the same way, and must never wait for a test that waits here.
    pub(crate) fn take_turn(&self, test: u64) {
        self.pause(test, || {
            let state = self.state.lock().unwrap();
            let mut state = self.wait(state, |s| s.turn.is_none_or(|t| t == test));
            state.turn = Some(test);
        });
    }

    /// Stop the code of all other tests, until the result is dropped.
    pub(crate) fn close(&self, test: u64) -> Closed<'_> {
        self.take_turn(test);
        // Until then others go on: a test can wait for something that another one does.
        let mut state = self.wait(self.state.lock().unwrap(), |s| {
            s.running
                .iter()
                .all(|(other, waiting)| *other == test || *waiting > 0)
        });
        state.closed += 1;
        drop(state);
        Closed(self)
    }

    /// Wait until all tests ended, and let none start until the result is dropped.
    pub(crate) fn alone(&self) -> Closed<'_> {
        let state = self.state.lock().unwrap();
        let mut state = self.wait(state, |s| s.running.is_empty() && s.closed == 0);
        state.closed = 1;
        Closed(self)
    }
}

pub(crate) struct Closed<'a>(&'a Gate);

impl Drop for Closed<'_> {
    fn drop(&mut self) {
        self.0.state.lock().unwrap().closed -= 1;
        self.0.changed.notify_all();
    }
}
