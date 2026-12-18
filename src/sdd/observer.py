"""Sees what a program does outside its own memory, whatever its language.

A program can change something outside itself only through the kernel. The observer runs it,
with every process it starts, under `strace`, and turns the system calls into events: a file
was written, a connection was made, a program was started. It knows the calls that change
nothing outside (`HARMLESS`). Any other call that it cannot interpret is an event of the kind
"other", so a new way to change something is never missed in silence.

It tells what happened, not if it was allowed: see effects.py.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

# Calls that change nothing outside the program, or that only use what another traced call
# opened: `write` needs a file that `openat` opened for writing, or a socket that connected.
HARMLESS = """
read write readv writev pread64 pwrite64 preadv pwritev preadv2 pwritev2 close close_range lseek
_llseek dup dup2 dup3 pipe pipe2 fcntl ioctl flock fsync fdatasync sync_file_range syncfs sync
ftruncate fallocate sendfile splice tee vmsplice copy_file_range readahead fadvise64
stat lstat fstat newfstatat statx statfs fstatfs access faccessat faccessat2 readlink readlinkat
getdents getdents64 getcwd umask getxattr lgetxattr fgetxattr listxattr llistxattr flistxattr
utime utimes utimensat futimesat name_to_handle_at cachestat
mmap munmap mremap mprotect madvise msync mincore mlock mlock2 munlock mlockall munlockall brk
mbind get_mempolicy set_mempolicy set_mempolicy_home_node migrate_pages move_pages
pkey_mprotect pkey_alloc pkey_free remap_file_pages memfd_create memfd_secret membarrier mseal
map_shadow_stack process_madvise userfaultfd
futex futex_waitv futex_wake futex_wait futex_requeue set_robust_list get_robust_list
set_tid_address rseq
rt_sigaction rt_sigprocmask rt_sigreturn rt_sigpending rt_sigsuspend rt_sigtimedwait sigaltstack
signalfd signalfd4 pause alarm getitimer setitimer timer_create timer_settime timer_gettime
timer_getoverrun timer_delete timerfd_create timerfd_settime timerfd_gettime
nanosleep clock_nanosleep clock_gettime clock_getres gettimeofday time times getcpu
getpid getppid gettid getuid geteuid getgid getegid getresuid getresgid getgroups getpgid
getpgrp getsid setsid setpgid setuid setgid setreuid setregid setresuid setresgid setfsuid
setfsgid setgroups capget capset prctl arch_prctl personality seccomp landlock_create_ruleset
landlock_add_rule landlock_restrict_self lsm_get_self_attr lsm_list_modules
getrlimit prlimit64 getrusage sysinfo uname getrandom getpriority setpriority
sched_yield sched_setaffinity sched_getaffinity sched_setscheduler sched_getscheduler
sched_setparam sched_getparam sched_setattr sched_getattr sched_get_priority_max
sched_get_priority_min sched_rr_get_interval ioprio_get ioprio_set
wait4 waitid exit exit_group restart_syscall
poll ppoll select pselect6 epoll_create epoll_create1 epoll_ctl epoll_wait epoll_pwait
epoll_pwait2 epoll_ctl_old epoll_wait_old eventfd eventfd2
inotify_init inotify_init1 inotify_add_watch inotify_rm_watch
socketpair accept accept4 listen shutdown getpeername getsockopt setsockopt recvfrom recvmsg
recvmmsg
io_setup io_destroy io_submit io_getevents io_pgetevents io_cancel
shmdt
kcmp modify_ldt get_thread_area set_thread_area iopl ioperm uretprobe rseq_slice_yield
statmount listmount riscv_hwprobe riscv_flush_icache pidfd_send_signal setrlimit
""".split()

# Interpreted below; they are events only when they matter.
PATHS: dict[str, list[tuple[str, int | None, int]]] = {
    # call -> (action, the argument with the directory, the argument with the path)
    "creat": [("write", None, 0)],
    "mkdir": [("create", None, 0)],
    "mkdirat": [("create", 0, 1)],
    "mknod": [("create", None, 0)],
    "mknodat": [("create", 0, 1)],
    "symlink": [("create", None, 1)],
    "symlinkat": [("create", 1, 2)],
    "link": [("create", None, 1)],
    "linkat": [("create", 2, 3)],
    "rename": [("delete", None, 0), ("write", None, 1)],
    "renameat": [("delete", 0, 1), ("write", 2, 3)],
    "renameat2": [("delete", 0, 1), ("write", 2, 3)],
    "unlink": [("delete", None, 0)],
    "unlinkat": [("delete", 0, 1)],
    "rmdir": [("delete", None, 0)],
    "truncate": [("write", None, 0)],
    "chmod": [("write", None, 0)],
    "fchmodat": [("write", 0, 1)],
    "fchmodat2": [("write", 0, 1)],
    "chown": [("write", None, 0)],
    "lchown": [("write", None, 0)],
    "fchownat": [("write", 0, 1)],
    "setxattr": [("write", None, 0)],
    "lsetxattr": [("write", None, 0)],
    "removexattr": [("write", None, 0)],
    "lremovexattr": [("write", None, 0)],
}
DESCRIPTORS = {"fchmod", "fchown", "fsetxattr", "fremovexattr"}
OPENS = {"open": (None, 0, 1), "openat": (0, 1, 2), "openat2": (0, 1, 2)}
STARTS = {"fork", "vfork", "clone", "clone3"}
SIGNALS = {"kill", "tkill", "tgkill", "rt_sigqueueinfo", "rt_tgsigqueueinfo", "pidfd_open"}
SENDS = {"sendto", "sendmsg", "sendmmsg"}
KEYS = {"shmget", "semget", "msgget"}
SHARED = {"shmat", "shmctl", "semop", "semtimedop", "semctl", "msgsnd", "msgrcv", "msgctl"}

# Opening these changes nothing: the terminal, nothing, noise.
DEVICES = re.compile(
    r"/dev/(null|zero|full|random|urandom|tty|ptmx|pts/.*|console|stdin|stdout|stderr|fd/.*)"
)
MARKS = "ask"
"""The name of the files that a test runtime opens to talk to sdd: see session.py."""


@dataclass(frozen=True)
class Event:
    kind: str
    """write, create, delete: a path. connect: an address. start: a program. other: the call."""
    what: str
    """The path, the address ("tcp 127.0.0.1:80", "unix /run/docker.sock"), or the text."""
    number: int
    task: int
    """The thread."""
    words: tuple[str, ...] = ()
    """start: the arguments. connect: the socket, as /proc names it."""
    group: int = 0
    """The process of the thread."""


@dataclass
class Process:
    number: int
    parent: int | None
    directory: str
    since: int
    program: tuple[str, ...] = ()
    running: bool = True

    def name(self) -> str:
        text = shlex.join(self.program)
        return f"`{text if len(text) <= 100 else text[:100] + '...'}`"


class ObserverError(RuntimeError):
    """This computer cannot observe programs."""


def why_not() -> str | None:
    """Why programs cannot be observed here, or None."""
    if not os.path.isdir("/proc/self"):
        return "side effects can be observed only on Linux: run the tests in the devcontainer"
    if shutil.which("strace") is None:
        return "strace is not installed (apt-get install strace)"
    return None


@cache
def newest_call() -> int:
    """The highest number of a system call that this strace knows."""

    def known(number: int) -> bool:
        words = ["strace", "-e", f"trace={number}", "-o", os.devnull, "true"]
        return subprocess.run(words, capture_output=True).returncode == 0

    low, high = 400, 2000
    if not known(low) or known(high):
        raise ObserverError("strace does not tell which system calls it knows")
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if known(middle) else (low, middle)
    return low


class Observer:
    """Runs one program in `directory`, and tells what it and its children do."""

    def __init__(
        self, directory: str | os.PathLike[str] = ".", talks_in: str | None = None
    ) -> None:
        self.directory = os.path.realpath(directory)
        self.talks_in = talks_in
        """The directory where a test runtime talks to sdd (session.py): what happens there is
        not an event, but each opening of a file `ask` is a mark."""
        self._holder = tempfile.TemporaryDirectory(prefix="sdd-observer-")
        self.pipe = os.path.join(self._holder.name, "trace")
        os.mkfifo(self.pipe)
        self.changed = threading.Condition()
        self.events: list[Event] = []
        self.processes: dict[int, Process] = {}
        self.threads: dict[int, int] = {}  # thread -> process
        self.born: dict[int, int] = {}  # thread -> the number of the event when it started
        self.marks: dict[str, list[tuple[int, int]]] = {}  # path -> (event number, process)
        self.root: int | None = None
        self.ended = False
        self.broken: str | None = None
        self.number = 0
        self._waiting: dict[int, list[tuple[str, str]]] = {}
        self._unfinished: dict[int, str] = {}
        self._datagrams: set[str] = set()
        self._bound: dict[str, str] = {}
        self._shared: set[str] = set()
        self.listeners: dict[str, tuple[int, int]] = {}  # address -> (event number, process)
        self.connections: dict[str, int] = {}
        """socket:[inode] -> the process that connected it, the last one for each socket."""
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def command(self, words: Sequence[str]) -> list[str]:
        """The words that run a program under observation."""
        harmless = ",".join(f"?{name}" for name in HARMLESS)
        limit = str(Path(__file__).with_name("limit.py"))
        return [
            *(sys.executable, "-I", "-S", limit, str(newest_call())),
            *(
                shutil.which("strace") or "strace",
                "-f",
                "-y",
                "--seccomp-bpf",
                "--quiet=attach,personality",
            ),
            *("-e", "signal=none", "-e", f"trace=!{harmless}", "-s", "8192"),
            # It can write and connect without one system call for each: programs do without it.
            *("-e", "inject=?io_uring_setup:error=ENOSYS", "-o", self.pipe, "--", *words),
        ]

    def close(self) -> None:
        """When the program did not start, nobody opened the pipe: wake the reader."""
        if self._reader.is_alive():
            try:
                os.close(os.open(self.pipe, os.O_WRONLY | os.O_NONBLOCK))
            except OSError:
                pass
        self._reader.join(timeout=5)
        self._holder.cleanup()

    def wait(self, ready: Callable[[], object], timeout: float) -> bool:
        """Wait until the trace shows something. False: it did not in `timeout` seconds."""
        with self.changed:
            return bool(self.changed.wait_for(lambda: ready() or self.ended, timeout)) and bool(
                ready()
            )

    def wait_end(self, timeout: float) -> bool:
        with self.changed:
            return self.changed.wait_for(lambda: self.ended, timeout)

    def running(self) -> list[Process]:
        """The processes that did not end, without the first one."""
        return [p for p in self.processes.values() if p.running and p.number != self.root]

    def left_behind(self) -> str | None:
        """The programs that still run after the first one ended."""
        with self.changed:
            if self.root is None or self.processes[self.root].running:
                return None
            return ", ".join(p.name() for p in self.running()) or None

    def ancestors(self, process: int) -> list[Process]:
        """The process, its parent, and so on."""
        found: list[Process] = []
        while (one := self.processes.get(process)) is not None:
            found.append(one)
            if one.parent is None or one.parent == process:
                break
            process = one.parent
        return found

    # the trace

    def _read(self) -> None:
        try:
            with open(self.pipe, encoding="utf-8", errors="surrogateescape") as trace:
                for line in trace:
                    with self.changed:
                        self._line(line.rstrip("\n"))
                        self.changed.notify_all()
        except Exception as exc:  # the observation is worth nothing then: say so
            self.broken = f"{type(exc).__name__}: {exc}"
        with self.changed:
            for task, lines in self._waiting.items():
                for _, text in lines:
                    self._add("other", text, task)
            self.ended = True
            self.changed.notify_all()

    def _line(self, line: str) -> None:
        head, _, text = line.partition(" ")
        if not head.isdigit():
            self._add("other", line, 0)
            return
        task, text = int(head), text.lstrip()
        if self.root is None:
            self.root = task
            self.processes[task] = Process(task, None, self.directory, 0)
            self.threads[task] = task
            self.born[task] = 0
        if text.endswith("<unfinished ...>"):
            self._unfinished[task] = text.removesuffix("<unfinished ...>")
            return
        if text.startswith("<... "):
            start = self._unfinished.pop(task, "")
            text = start + text.partition(" resumed>")[2]
        self._known(task, text)

    def _known(self, task: int, text: str) -> None:
        """A child can do something before the trace tells that it was started."""
        if task not in self.threads:
            self._waiting.setdefault(task, []).append(("line", text))
            return
        self._interpret(task, text)

    def _add(self, kind: str, what: str, task: int, words: tuple[str, ...] = ()) -> None:
        self.number += 1
        group = self.threads.get(task, task)
        self.events.append(Event(kind, what, self.number, task, words, group))
        if kind == "connect" and words and words[0]:
            self.connections[words[0]] = group

    def _interpret(self, task: int, text: str) -> None:
        process = self.processes[self.threads[task]]
        if text.startswith(("+++", "---")):
            if text.startswith("+++ ") and "superseded" not in text and task == process.number:
                process.running = False
            return
        name, _, rest = text.partition("(")
        arguments, result = split_call(rest)
        failed = result.startswith("-1") or result.startswith("?")
        if name in STARTS:
            child = re.match(r"\d+", result)
            if child:
                self._start(int(child[0]), process, "CLONE_THREAD" in text.partition(") = ")[0])
        elif name in ("chdir", "fchdir"):
            if not failed:
                here = path_of(None, arguments[0], process) if name == "chdir" else None
                process.directory = here or descriptor(arguments[0]) or process.directory
        elif name in ("execve", "execveat"):
            if not failed:
                at = 0 if name == "execve" else 1
                words = strings(arguments[at + 1])
                path = path_of(arguments[0] if at else None, arguments[at], process)
                process.program = tuple(words)
                self._add("start", path or "?", task, tuple(words))
        elif name in OPENS:
            self._open(name, arguments, result, failed, task, process)
        elif name in PATHS:
            if not failed:
                for action, directory, path in PATHS[name]:
                    where = arguments[directory] if directory is not None else None
                    found = path_of(where, arguments[path], process)
                    self._add(action, found or text, task)
        elif name in DESCRIPTORS:
            found = descriptor(arguments[0]) or text
            if not failed and found.startswith("/"):  # not a pipe or a socket
                self._add("write", found, task)
        elif name == "socket":
            if "SOCK_DGRAM" in arguments[1] and not failed:
                self._datagrams.add(descriptor(result) or "")
            if arguments[0] not in LOCAL_FAMILIES and not failed:
                self._add("other", text, task)
        elif name in ("bind", "getsockname"):
            self._listen(name, arguments, failed, process)
        elif name == "connect":
            address = self._address(arguments[1], arguments[0], process)
            # The C library asks this server for names, when there is one.
            unused = failed and address is not None and address.endswith("/nscd/socket")
            if address and not unused:
                self._add("connect", address, task, (descriptor(arguments[0]) or "",))
        elif name in SENDS:
            self._send(name, arguments, text, task, process)
        elif name in SIGNALS:
            self._signal(name, arguments, text, failed, task)
        elif name in KEYS:
            if arguments[0] == "IPC_PRIVATE":
                self._shared.add(result.split()[0])
            elif not failed:
                self._add("other", text, task)
        elif name in SHARED:
            if arguments[0] not in self._shared and not failed:
                self._add("other", text, task)
        elif not failed:
            self._add("other", text, task)

    def _start(self, child: int, parent: Process, thread: bool) -> None:
        self.number += 1
        self.born[child] = self.number
        if thread:
            self.threads[child] = parent.number
        else:
            self.threads[child] = child
            self.processes[child] = Process(
                child, parent.number, parent.directory, self.number, parent.program
            )
        for _, text in self._waiting.pop(child, []):
            self._interpret(child, text)

    def _open(
        self,
        name: str,
        arguments: list[str],
        result: str,
        failed: bool,
        task: int,
        process: Process,
    ) -> None:
        directory, path, flags = OPENS[name]
        asked = path_of(
            arguments[directory] if directory is not None else None, arguments[path], process
        )
        if failed or asked is None:
            return
        found = descriptor(result) or asked
        writes = re.search(r"O_(WRONLY|RDWR|CREAT|TRUNC)", arguments[flags])
        if self.talks_in and asked.startswith(self.talks_in + "/"):
            if os.path.basename(asked) == MARKS and writes:
                self.number += 1
                self.marks.setdefault(asked, []).append((self.number, process.number))
        elif "O_TMPFILE" in arguments[flags]:
            return  # it has no name until `linkat` gives it one
        elif found.startswith("/dev/") and not found.startswith("/dev/shm/"):
            if not DEVICES.fullmatch(found):
                self._add("other", f"{name}({found})", task)
        elif writes and own_process(found, process.number, self.processes):
            return
        elif writes and found.startswith(("/", "~")):
            self._add("create" if "O_EXCL" in arguments[flags] else "write", found, task)

    def _address(self, text: str, socket: str, process: Process) -> str | None:
        """ "tcp 127.0.0.1:80", "unix /path", or None: it is not an address."""
        kind = "udp" if (descriptor(socket) or "") in self._datagrams else "tcp"
        if found := re.search(r'sin_port=htons\((\d+)\), sin_addr=inet_addr\("([^"]+)"\)', text):
            return f"{kind} {found[2]}:{found[1]}"
        if found := re.search(r'sin6_port=htons\((\d+)\).*?inet_pton\(AF_INET6, "([^"]+)"', text):
            host = found[2].removeprefix("::ffff:")
            return f"{kind} {host if '.' in host else f'[{host}]'}:{found[1]}"
        if found := re.search(r'sun_path=(@?)("(?:[^"\\]|\\.)*")', text):
            path = unquote(found[2])
            if found[1]:
                return f"unix @{path}"
            return f"unix {os.path.normpath(os.path.join(process.directory, path))}"
        if "AF_NETLINK" in text or "AF_UNSPEC" in text:
            return None
        return f"other {text}"

    def _listen(self, name: str, arguments: list[str], failed: bool, process: Process) -> None:
        """Connections to a server that the program runs itself stay inside it."""
        if failed or len(arguments) < 2:
            return
        address = self._address(arguments[1], arguments[0], process)
        socket = descriptor(arguments[0]) or ""
        if address is None or address.startswith("other"):
            return
        if name == "bind":
            self._bound[socket] = address
            if address.startswith("unix /"):
                self._add("create", address.removeprefix("unix "), process.number)
        if socket in self._bound and not address.endswith(":0"):
            self.listeners[address] = (self.number, process.number)

    def _send(
        self, name: str, arguments: list[str], text: str, task: int, process: Process
    ) -> None:
        if name == "sendto":
            target = arguments[4] if len(arguments) > 4 else "NULL"
        else:
            named = re.match(r"\[?\{(?:msg_hdr=\{)?msg_name=(\{.*?\})", arguments[1])
            target = named[1] if named else "NULL"
        if "AF_NETLINK" in target or "nlmsg_type" in arguments[1][:200]:
            if not re.search(r"nlmsg_type=(RTM_GET|SOCK_DIAG|NLMSG_DONE|\w+_GET)", arguments[1]):
                self._add("other", text, task)
        elif "sa_family" in target and (address := self._address(target, arguments[0], process)):
            self._add("connect", address, task)

    def _signal(self, name: str, arguments: list[str], text: str, failed: bool, task: int) -> None:
        """A signal to a process that the program did not start leaves the program."""
        if failed or (name != "pidfd_open" and arguments[-1 if name != "kill" else 1] == "0"):
            return
        target = re.match(r"-?\d+", arguments[0])
        number = int(target[0]) if target else -1
        if number == 0 or abs(number) in self.threads or number < -1 and -number in self.threads:
            return
        self._add("other", text, task)


LOCAL_FAMILIES = {"AF_INET", "AF_INET6", "AF_UNIX", "AF_NETLINK", "AF_ALG"}


def own_process(path: str, process: int, known: Mapping[int, Process]) -> bool:
    """Files in /proc that describe the program itself, such as /proc/self/oom_score_adj."""
    found = re.match(r"/proc/(self|thread-self|\d+)/", path)
    return bool(found) and (not found[1].isdigit() or int(found[1]) in known)


def split_call(text: str) -> tuple[list[str], str]:
    """The arguments of a call, and what comes after " = "."""
    arguments, start, depth, i = [], 0, 0, 0
    while i < len(text):
        char = text[i]
        if char == '"':
            i += 1
            while i < len(text) and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif char == "<" and i and (text[i - 1].isdigit() or text[i - 1] == "D"):
            i = text.find(">", i)  # the path of a file descriptor
            if i < 0:
                break
        elif char in "([{":
            depth += 1
        elif char in "]}":
            depth -= 1
        elif char == ")":
            if depth == 0:
                arguments.append(text[start:i].strip())
                return arguments, text[i + 1 :].lstrip().removeprefix("=").strip()
            depth -= 1
        elif char == "," and depth == 0:
            arguments.append(text[start:i].strip())
            start = i + 1
        i += 1
    return [*arguments, text[start:].strip()], "?"


ESCAPE = re.compile(rb"\\(?:x([0-9a-f]{2})|([0-7]{1,3})|(.))", re.DOTALL)
NAMED = {b"n": b"\n", b"t": b"\t", b"r": b"\r", b"v": b"\v", b"f": b"\f", b"a": b"\a", b"b": b"\b"}


def unescape(text: str) -> str:
    def one(found: re.Match[bytes]) -> bytes:
        if found[1]:
            return bytes([int(found[1], 16)])
        if found[2]:
            return bytes([int(found[2], 8) & 255])
        return NAMED.get(found[3], found[3])

    return os.fsdecode(ESCAPE.sub(one, os.fsencode(text)))


def unquote(text: str) -> str:
    return unescape(text[1 : text.rindex('"')])


def strings(text: str) -> list[str]:
    """The texts in an array such as ["git", "status"]."""
    return [unescape(found) for found in re.findall(r'"((?:[^"\\]|\\.)*)"', text)]


def descriptor(text: str) -> str | None:
    """What a file descriptor is: 3</tmp/a.txt> gives /tmp/a.txt."""
    found = re.match(r"(?:\d+|AT_FDCWD)<(.*?)>", text)
    return unescape(found[1]).removesuffix(" (deleted)") if found else None


def path_of(directory: str | None, text: str, process: Process) -> str | None:
    """The whole path of an argument, from the directory that the call uses."""
    if not text.startswith('"'):
        return None
    path = unquote(text)
    base = (descriptor(directory) if directory else None) or process.directory
    return os.path.normpath(os.path.join(base, path)) if path else base
