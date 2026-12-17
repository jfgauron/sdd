//! The threads that run the tests. All of them start before the first test: `sdd test` takes
//! a thread that starts while a function runs for a part of that function.

use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::{Arc, Mutex};

use crate::gate::GATE;
use crate::session::number;

type Job = Box<dyn FnOnce() + Send>;

#[derive(Clone)]
pub(crate) struct Pool {
    jobs: Option<Sender<Job>>, // none: the caller does the work
}

impl Pool {
    pub(crate) fn new(threads: usize) -> Self {
        if threads == 1 {
            return Pool { jobs: None };
        }
        let (jobs, waiting) = channel::<Job>();
        let waiting = Arc::new(Mutex::new(waiting));
        // Another runner of this process can be looking at a function now.
        let id = number();
        GATE.enter(id);
        for _ in 0..threads {
            let waiting = waiting.clone();
            std::thread::spawn(move || {
                while let Some(job) = next(&waiting) {
                    job();
                }
            });
        }
        GATE.leave(id);
        Pool { jobs: Some(jobs) }
    }

    /// Run `f` on one of the threads, and wait for its result.
    pub(crate) fn run<T: Send + 'static>(&self, f: impl FnOnce() -> T + Send + 'static) -> T {
        let Some(jobs) = &self.jobs else {
            return f();
        };
        let (done, result) = channel();
        let job = Box::new(move || drop(done.send(f())));
        jobs.send(job).expect("the threads wait for jobs");
        result.recv().expect("a job does not panic")
    }
}

fn next(waiting: &Mutex<Receiver<Job>>) -> Option<Job> {
    waiting.lock().unwrap().recv().ok()
}
