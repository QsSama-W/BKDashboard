"""Root crontab management and cron system inspection."""

import os
import shutil
import subprocess
import time

from . import conf

CRON_DIRS = ("/etc/cron.d", "/etc/cron.hourly", "/etc/cron.daily", "/etc/cron.weekly", "/etc/cron.monthly")


def _run(cmd, stdin=None, timeout=10):
    try:
        p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as e:
        return 1, "", str(e)


def service_state():
    for name in ("cron", "crond"):
        rc, out, _ = _run(["systemctl", "is-active", name])
        if out.strip() in ("active", "inactive", "failed"):
            return {"name": name, "state": out.strip()}
    rc, out, _ = _run(["rc-service", "crond", "status"])
    return {"name": "crond", "state": "active" if rc == 0 else "unknown"}


def read_crontab():
    rc, out, e = _run(["crontab", "-l"])
    if rc != 0:
        if "no crontab" in (e or "").lower() or "no crontab" in (out or "").lower():
            return ""
        return ""
    return out


def parse_jobs(text):
    jobs = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            jobs.append({"type": "comment", "raw": line})
            continue
        parts = s.split(None, 5)
        if len(parts) == 2 and "=" in parts[0]:
            jobs.append({"type": "env", "raw": line})
            continue
        if len(parts) < 6:
            jobs.append({"type": "invalid", "raw": line})
            continue
        jobs.append({"type": "job", "raw": line, "schedule": " ".join(parts[:5]), "cmd": parts[5]})
    return jobs


def validate(text):
    problems = []
    for i, line in enumerate((text or "").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split(None, 5)
        if len(parts) == 2 and "=" in parts[0] and not parts[0].startswith(("@", "*")):
            continue
        if s.startswith("@") and len(parts) >= 2:
            continue
        if len(parts) < 6:
            problems.append("第 %d 行：字段不足（需要 5 段时间 + 命令）" % i)
    return problems


def save_crontab(text):
    problems = validate(text)
    if problems:
        return {"ok": False, "problems": problems}
    os.makedirs(conf.BACKUP_DIR, exist_ok=True)
    old = read_crontab()
    if old:
        p = os.path.join(conf.BACKUP_DIR, "crontab-%d.txt" % int(time.time()))
        with open(p, "w", encoding="utf-8") as f:
            f.write(old)
    if not text.endswith("\n"):
        text += "\n"
    rc, out, e = _run(["crontab", "-"], stdin=text)
    if rc != 0:
        return {"ok": False, "problems": [e or out or "crontab 写入失败"]}
    return {"ok": True, "backup": p if old else None}


def cron_files():
    out = []
    for d in CRON_DIRS:
        if not os.path.isdir(d):
            continue
        try:
            for name in sorted(os.listdir(d)):
                p = os.path.join(d, name)
                if os.path.isfile(p):
                    out.append({"path": p, "size": os.path.getsize(p),
                                "mtime": int(os.path.getmtime(p))})
        except OSError:
            pass
    if os.path.isfile("/etc/crontab"):
        out.insert(0, {"path": "/etc/crontab", "size": os.path.getsize("/etc/crontab"),
                       "mtime": int(os.path.getmtime("/etc/crontab"))})
    return out


def state():
    return {
        "service": service_state(),
        "raw": read_crontab(),
        "jobs": parse_jobs(read_crontab()),
        "files": cron_files(),
        "crontab_bin": shutil.which("crontab") or "",
    }
