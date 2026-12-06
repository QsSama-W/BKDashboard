"""Process title: make `top`, `ps -o comm` and the panel's own process list
show "BKDashboard" instead of "python3".

Only prctl(PR_SET_NAME) is used. It is a single syscall on an immutable string
and cannot corrupt the interpreter, which a ctypes argv rewrite can (and did:
Py_GetArgcArgv returns wchar_t** on CPython 3, so treating it as char** both
reads garbage and memmoves over live memory).

`ps aux` still prints the full interpreter command line — that is normal for
Python daemons and is why /proc/<pid>/stat "comm" is the field worth fixing.
"""

import ctypes
import os
import sys


def apply(name="BKDashboard"):
    """Idempotent; returns a short state string for the log."""
    if not sys.platform.startswith("linux"):
        return "skip (not linux)"
    name = (name or "BKDashboard")[:15]
    ok = False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        ok = libc.prctl(15, ctypes.c_char_p(name.encode("utf-8")), 0, 0, 0) == 0  # PR_SET_NAME
    except Exception:
        ok = False
    actual = ""
    try:
        with open("/proc/self/comm", "r", encoding="utf-8") as f:
            actual = f.read().strip()
    except OSError:
        pass
    return "comm=%s(%s) pid=%d" % ("ok" if ok else "fail", actual or "?", os.getpid())
