"""Log discovery and tailing (text files only, bounded reads)."""

import os
import subprocess

from . import conf

ROOTS = ("/var/log", os.path.join(conf.LOG_DIR))
EXTRA_GLOBS = (
    "/var/log/nginx", "/var/log/apache2", "/var/log/httpd", "/var/log/mysql",
    "/var/log/mariadb", "/var/log/redis", "/var/www", "/usr/local/nginx/logs",
)
SKIP_EXT = (".gz", ".xz", ".bz2", ".zst", ".lz4", ".zip", ".tar", ".db", ".db-wal", ".db-shm",
            ".sqlite", ".sqlite3", ".journal", ".pid", ".lock", ".tmp")
MAX_FILE = 512 * 1024 * 1024


def _roots():
    """Allowed roots resolved at call time so a non-default install dir works."""
    out = []
    for r in ROOTS:
        if r and os.path.isdir(r):
            out.append(r)
    if conf.LOG_DIR and os.path.isdir(conf.LOG_DIR) and conf.LOG_DIR not in out:
        out.append(conf.LOG_DIR)
    return out


def _candidates():
    out = {}
    for root in _roots() + list(EXTRA_GLOBS):
        if not os.path.isdir(root):
            continue
        try:
            for base, dirs, files in os.walk(root):
                if base.count(os.sep) - root.count(os.sep) > 2:
                    dirs[:] = []
                    continue
                for name in files:
                    p = os.path.join(base, name)
                    low = name.lower()
                    if low.endswith(SKIP_EXT):
                        continue
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    if not (0 < st.st_size <= MAX_FILE):
                        continue
                    out[p] = {"path": p, "size": st.st_size, "mtime": int(st.st_mtime),
                              "name": name, "dir": os.path.dirname(p)}
        except OSError:
            continue
    rows = sorted(out.values(), key=lambda x: x["mtime"], reverse=True)
    return rows


def list_logs(limit=120):
    return _candidates()[:limit]


def _allowed(path):
    rp = os.path.realpath(path)
    if not os.path.isfile(rp):
        raise ValueError("文件不存在或不是普通文件")
    roots = [os.path.realpath(r) for r in (_roots() + list(EXTRA_GLOBS))]
    for root in roots:
        if rp == root or rp.startswith(root + os.sep):
            return rp
    raise ValueError("不在允许的日志目录内（允许：%s）" % "、".join(_roots()))


def tail(path, lines=200, max_bytes=512 * 1024):
    lines = max(1, min(int(lines), 2000))
    rp = _allowed(path)
    with open(rp, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        start = max(0, size - max_bytes)
        f.seek(start)
        if start:
            f.readline()
        data = f.read()
    text = data.decode("utf-8", "replace")
    rows = text.splitlines()[-lines:]
    meta = {"path": rp, "size": size, "lines": len(rows),
            "mtime": int(os.path.getmtime(rp))}
    return {"meta": meta, "content": "\n".join(rows)}


def journal(lines=200):
    lines = max(1, min(int(lines), 2000))
    try:
        p = subprocess.run(["journalctl", "-n", str(lines), "--no-pager", "-o", "short-iso"],
                           capture_output=True, text=True, timeout=15)
        return {"meta": {"path": "journalctl", "lines": lines, "size": len(p.stdout)},
                "content": p.stdout or p.stderr}
    except Exception as e:
        return {"meta": {"path": "journalctl", "lines": 0, "size": 0}, "content": "journalctl 不可用: %s" % e}


def panel_log(lines=200):
    p = os.path.join(conf.LOG_DIR, "error.log")
    if not os.path.isfile(p):
        return {"meta": {"path": p, "lines": 0, "size": 0}, "content": "暂无错误日志"}
    return tail(p, lines)
