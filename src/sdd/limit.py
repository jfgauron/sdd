"""Run a command whose system calls all have a number that strace knows.

    python limit.py <highest number> <command> ...

strace cannot show a call that is newer than itself: with its seccomp filter it does not even
stop there. A program that tries one gets ENOSYS, as on an older kernel, and uses the calls
that it used before. This file stands alone, so that it starts fast.

It also asks Go programs not to send themselves SIGURG, which Go does thousands of times to switch
between its goroutines. When a thread ends at the moment it gets a signal, strace (6.1, and the
newest one) can take it for a stopped one, fail, and end the whole observation.
"""

import ctypes
import os
import struct
import sys

PR_SET_NO_NEW_PRIVS, PR_SET_SECCOMP, SECCOMP_MODE_FILTER = 38, 22, 2
LOAD, JUMP_GREATER, RETURN = 0x20, 0x25, 0x06
ALLOW, REFUSE = 0x7FFF0000, 0x00050000 | 38  # ENOSYS


def limit(highest: int) -> None:
    steps = [(LOAD, 0, 0, 0), (JUMP_GREATER, 0, 1, highest), (RETURN, 0, 0, REFUSE)]
    code = b"".join(struct.pack("HBBI", *step) for step in [*steps, (RETURN, 0, 0, ALLOW)])
    held = ctypes.create_string_buffer(code)
    program = ctypes.create_string_buffer(struct.pack("HxxxxxxP", 4, ctypes.addressof(held)))
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, *[ctypes.c_ulong] * 4]
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) or libc.prctl(
        PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.addressof(program), 0, 0
    ):
        raise OSError(ctypes.get_errno(), "cannot limit the system calls")


def calm_go() -> None:
    asked = [os.environ.get("GODEBUG"), "asyncpreemptoff=1"]
    os.environ["GODEBUG"] = ",".join(filter(None, asked))


if __name__ == "__main__":
    calm_go()
    limit(int(sys.argv[1]))
    os.execvp(sys.argv[2], sys.argv[2:])
