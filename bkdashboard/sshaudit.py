"""SSH login audit: auth.log / secure first, journald as fallback, `last` last."""

import gzip
import os
import re
import subprocess
import time

LOG_CANDIDATES = ("/var/log/auth.log", "/var/log/secure", "/var/log/messages", "/var/log/syslog")
TAIL_BYTES = 400 * 1024

RE_ACCEPT = re.compile(r"Accepted (\S+) for (?:invalid user )?(\S+) from ([\w.:\-]+) port (\d+)")
RE_FAIL = re.compile(r"Failed (\S+) for (?:invalid user )?(\S+) from ([\w.:\-]+) port (\d+)")
RE_TS = re.compile(r"^(\w{3}\s+\d+\s+\d{2}:\d{2}:\d{2})")
RE_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})")

WINDOWS = {"today": ("today", "今天"), "7d": ("-7 days", "近 7 天"),
           "30d": ("-30 days", "近 30 天"), "all": (None, "全部")}
_cache = {}


def _since(window):
    return WINDOWS.get(window or "7d", WINDOWS["7d"])[0]


def _paths():
    return [p for p in LOG_CANDIDATES if os.path.isfile(p)]


def _rotated():
    """auth.log.1 plus the gzipped ones, so "history" is not just today."""
    out = []
    for p in _paths():
        for cand in (p + ".1", p + ".2", p + ".2.gz", p + ".3.gz"):
            if os.path.isfile(cand):
                out.append(cand)
    return out


def ports():
    """SSH listening ports from sshd_config (+ conf.d drop-ins); 22 when unset."""
    import glob
    found = []
    files = ["/etc/ssh/sshd_config"] + sorted(glob.glob("/etc/ssh/sshd_config.d/*.conf"))
    for path in files:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.split("#", 1)[0].strip()
                    m = re.match(r"(?i)^port\s+(\d{1,5})$", line)
                    if m:
                        n = int(m.group(1))
                        if 0 < n <= 65535 and n not in found:
                            found.append(n)
        except OSError:
            continue
    return sorted(found) or [22]


def listen():
    """What sshd actually listens on: 0.0.0.0:22 and/or [::]:22."""
    out = []
    try:
        p = subprocess.run(["ss", "-H", "-lnpt"], capture_output=True, text=True, timeout=6)
        for line in (p.stdout or "").splitlines():
            if "sshd" not in line:
                continue
            parts = line.split()
            if len(parts) < 4 or ":" not in parts[3]:
                continue
            addr, _, port = parts[3].rpartition(":")
            item = {"addr": addr, "port": port}
            if item not in out:
                out.append(item)
    except Exception:
        pass
    return out


def _tail_lines(path, nbytes=TAIL_BYTES):
    try:
        if path.endswith(".gz"):
            with gzip.open(path, "rt", errors="replace") as f:
                return f.read().splitlines()[-4000:]
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > nbytes:
                f.seek(size - nbytes)
                f.readline()
            data = f.read()
        return data.decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def _journal_lines(n=600, since=None):
    span = ["--since", since] if since else []
    cmds = [
        ["journalctl", "-u", "ssh.service", "-u", "sshd.service", "-u", "ssh.socket"] + span +
        ["-n", str(n), "--no-pager", "-o", "short-iso"],
        ["journalctl", "-t", "sshd", "-t", "sshd-session"] + span +
        ["-n", str(n), "--no-pager", "-o", "short-iso"],
    ]
    for cmd in cmds:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if p.returncode == 0 and p.stdout and ("Accepted" in p.stdout or "sshd" in p.stdout):
                return [ln for ln in p.stdout.splitlines() if "sshd" in ln or "Accepted" in ln]
        except Exception:
            continue
    return []


def _ts(line):
    m = RE_TS.match(line)
    if m:
        return m.group(1)
    m = RE_ISO.match(line)
    if m:
        return m.group(1)[5:] + " " + m.group(2)
    return ""


def _parse(lines, src):
    items = []
    for line in lines:
        m = RE_ACCEPT.search(line)
        ok = True
        if not m:
            m = RE_FAIL.search(line)
            ok = False
        if not m:
            continue
        method, user, ip, port = m.group(1), m.group(2), m.group(3), m.group(4)
        items.append({
            "ok": ok, "user": user, "ip": ip, "port": port,
            "method": method, "time": _ts(line), "src": src,
            "raw": line[-400:],
        })
    return items


def recent(limit=100, window="7d"):
    items = []
    for path in _rotated() + _paths():
        items += _parse(_tail_lines(path), os.path.basename(path))
    if not items or window != "today":
        items += _parse(_journal_lines(800, _since(window)), "journald")
    items = items[-limit:]
    items.reverse()
    return items


def summary(window="7d"):
    now = time.time()
    hit = _cache.get(window)
    if hit and now - hit["ts"] < 60:
        data = dict(hit["data"])
        data["window"] = window
        data["window_label"] = WINDOWS.get(window, WINDOWS["7d"])[1]
        return data
    data = _summary_uncached(window)
    _cache[window] = {"ts": now, "data": data}
    return data


def _summary_uncached(window="7d"):
    items = recent(500, window)
    ok = sum(1 for i in items if i["ok"])
    fail = sum(1 for i in items if not i["ok"])
    ips = {}
    for i in items:
        if not i["ok"]:
            ips[i["ip"]] = ips.get(i["ip"], 0) + 1
    top = sorted(ips.items(), key=lambda x: x[1], reverse=True)[:5]
    last_ok = next((i for i in items if i["ok"]), None)
    sources = sorted({i["src"] for i in items}) if items else []
    return {
        "source": sources,
        "window": window,
        "window_label": WINDOWS.get(window, WINDOWS["7d"])[1],
        "count": len(items),
        "accepted": ok,
        "failed": fail,
        "top_failed_ips": [{"ip": k, "count": v} for k, v in top],
        "last_login": last_ok,
        "items": items[:60],
        "ports": ports(),
        "listen": listen(),
        "fallback": last_cmd() if not items else [],
        "hint": "" if items else ("未找到 SSH 认证记录：确认 sshd 正在运行；若系统只用 journald，"
                                  "面板会自动读 journalctl，可在终端执行 journalctl -u ssh -n 50 自查"),
    }


def last_cmd(limit=15):
    try:
        out = subprocess.run(["last", "-n", str(limit), "-i"], capture_output=True,
                             text=True, timeout=6).stdout
        rows = []
        for line in out.splitlines()[:limit]:
            if not line.strip() or line.startswith("wtmp"):
                continue
            rows.append(line[:200])
        return rows
    except Exception:
        return []
