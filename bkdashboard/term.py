"""PTY terminal sessions (bash) shared between the WebSocket handler and API."""

import base64
import os
import select
import shutil
import signal
import struct
import subprocess
import threading
import time

from . import db

try:
    import pty
    import termios
    import fcntl
    HAS_PTY = True
except ImportError:  # non-linux dev host
    pty = termios = fcntl = None
    HAS_PTY = False

MAX_SESSIONS = 4
IDLE_TTL = 1800
BUF_LIMIT = 256 * 1024
HIST_LIMIT = 64 * 1024
_sessions = {}
_lock = threading.Lock()


class TermSession:
    def __init__(self, user="root", cols=100, rows=30, argv=None, cwd=None):
        self.id = base64.urlsafe_b64encode(os.urandom(12)).decode().rstrip("=")
        self.user = user
        self.created = int(time.time())
        self.last_active = self.created
        self.closed = False
        self.out = bytearray()
        self.hist = bytearray()   # recent output, replayed to a late attach
        self.attached = False     # a client already consumed the history
        self.lock = threading.Lock()
        self.master, slave = pty.openpty()
        env = dict(os.environ)
        env.update({"TERM": "xterm-256color", "COLORTERM": "truecolor",
                    "LANG": env.get("LANG", "C.UTF-8"), "HOME": os.path.expanduser("~")})
        shell = argv or [shutil.which("bash") or "/bin/sh", "-l"]
        if not cwd:
            cwd = os.path.expanduser("~")
            if not os.path.isdir(cwd):
                cwd = "/"
        self.proc = subprocess.Popen(
            shell, stdin=slave, stdout=slave, stderr=slave, close_fds=True,
            env=env, cwd=cwd, start_new_session=True)
        os.close(slave)
        self.resize(cols, rows)
        self._reader = threading.Thread(target=self._read_loop, name="pty-" + self.id[:6], daemon=True)
        self._reader.start()

    # ---- io ----
    def resize(self, cols, rows):
        try:
            fcntl.ioctl(self.master, termios.TIOCSWINSZ,
                        struct.pack("HHHH", max(1, int(rows)), max(1, int(cols)), 0, 0))
        except OSError:
            pass

    def write(self, data):
        if self.closed:
            return False
        try:
            if isinstance(data, str):
                data = data.encode("utf-8", "replace")
            os.write(self.master, data)
            self.last_active = int(time.time())
            return True
        except OSError:
            self.close()
            return False

    def drain(self):
        with self.lock:
            if not self.out:
                return b""
            data = bytes(self.out)
            self.out.clear()
            return data

    def attach(self):
        """Everything the client missed, exactly once per session.

        `hist` is a copy of everything ever read from the pty, `out` is the
        not-yet-sent tail of it. Returning hist + out prints the pending bytes
        twice (that was the doubled shell prompt); the first attach therefore
        returns hist alone, later ones only the fresh tail.
        """
        with self.lock:
            if self.attached:
                data = bytes(self.out)
            else:
                data = bytes(self.hist)
                self.attached = True
            self.out.clear()
            return data

    def _read_loop(self):
        while not self.closed:
            try:
                r, _, _ = select.select([self.master], [], [], 0.5)
                if not r:
                    if self.proc.poll() is not None:
                        break
                    continue
                chunk = os.read(self.master, 16384)
                if not chunk:
                    break
            except OSError:
                break
            with self.lock:
                self.out.extend(chunk)
                if len(self.out) > BUF_LIMIT:
                    del self.out[:len(self.out) - BUF_LIMIT]
                self.hist.extend(chunk)
                if len(self.hist) > HIST_LIMIT:
                    del self.hist[:len(self.hist) - HIST_LIMIT]
        self.close(reason="eof")

    def close(self, reason="client"):
        if self.closed:
            return
        self.closed = True
        try:
            os.close(self.master)
        except OSError:
            pass
        try:
            if self.proc.poll() is None:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGHUP)
                time.sleep(0.05)
                if self.proc.poll() is None:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
        except OSError:
            pass
        with _lock:
            _sessions.pop(self.id, None)
        db.log_event(self.user, "terminal", "session closed (%s)" % reason)


def create(cols=100, rows=30, argv=None, user="root"):
    if not HAS_PTY:
        raise RuntimeError("当前系统不支持 PTY（仅 Linux 可用）")
    with _lock:
        if len(_sessions) >= MAX_SESSIONS:
            oldest = sorted(_sessions.values(), key=lambda s: s.last_active)[0]
            if time.time() - oldest.last_active > 600:
                oldest.close("evicted")
            else:
                raise RuntimeError("终端会话已达上限(%d)，请先关闭其他会话" % MAX_SESSIONS)
    if not shutil.which("bash"):
        raise RuntimeError("系统缺少 bash")
    s = TermSession(cols=cols, rows=rows, argv=argv, user=user)
    with _lock:
        _sessions[s.id] = s
    return s


def get(tid):
    return _sessions.get(tid)


def close(tid):
    s = _sessions.get(tid)
    if s:
        s.close("api")


def reap():
    now = time.time()
    for s in list(_sessions.values()):
        if s.closed:
            _sessions.pop(s.id, None)
        elif now - s.last_active > IDLE_TTL:
            s.close("idle")


def listing():
    return [{"id": s.id, "pid": s.proc.pid, "age": int(time.time()) - s.created,
             "idle": int(time.time()) - s.last_active} for s in _sessions.values()]


def _reaper():
    while True:
        time.sleep(120)
        try:
            reap()
        except Exception:
            pass


threading.Thread(target=_reaper, name="term-reaper", daemon=True).start()
