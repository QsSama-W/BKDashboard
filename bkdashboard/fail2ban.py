"""fail2ban inspection and control."""

import glob
import os
import re
import shutil
import subprocess
import time

from . import conf

BIN = "fail2ban-client"
JAIL_LOCAL = "/etc/fail2ban/jail.local"
# bantime -1 means "ban forever"; 3153600000 s = 100 years.
LIMITS = {"maxretry": (1, 1000), "findtime": (10, 2592000),
          "bantime": (10, 3153600000)}
MAX_IPS = 5000
CACHE_TTL = 6
_cache = {"ts": 0.0, "data": None}


def _forget():
    _cache["ts"] = 0.0
    _cache["data"] = None
JAIL_FILES = ("/etc/fail2ban/jail.local", "/etc/fail2ban/jail.conf")


def _run(args, timeout=15):
    try:
        p = subprocess.run([BIN] + args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return 127, "", str(e)


def installed():
    return shutil.which(BIN) is not None


def service_state():
    try:
        p = subprocess.run(["systemctl", "is-active", "fail2ban"], capture_output=True,
                           text=True, timeout=6)
        return p.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _get(jail, key):
    rc, out, _ = _run(["get", jail, key], timeout=8)
    if rc != 0 or not out:
        return ""
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if not lines:
        return ""
    if lines[0].lstrip().startswith("|"):
        # `get <jail> failregex` style tables
        body = [ln for ln in lines if ln.startswith("|")]
        return "%d 条规则" % len(body)
    return lines[-1][:160]


def _jail_detail(name):
    item = {"name": name, "banned": 0, "total": 0, "ips": [], "raw": ""}
    rc, out, e = _run(["status", name])
    item["raw"] = (out or e)[:800]
    m = re.search(r"Currently banned:\s*(\d+)", out)
    if m:
        item["banned"] = int(m.group(1))
    m = re.search(r"Total banned:\s*(\d+)", out)
    if m:
        item["total"] = int(m.group(1))
    idx = out.find("Banned IP list:")
    if idx >= 0:
        # the list can wrap over long output; take everything after the label
        item["ips"] = out[idx + len("Banned IP list:"):].split()[:MAX_IPS]
    item["filter"] = _get(name, "filter") or name
    item["logpath"] = _get(name, "logpath")
    item["journalmatch"] = _get(name, "journalmatch")
    lp = (item["logpath"] or "").lower()
    file_ok = bool(lp) and "no file" not in lp
    journal = (item["journalmatch"] or "").strip()
    journal_ok = bool(journal) and "no " not in journal.lower()[:4]
    if not file_ok and journal_ok:      # systemd backend: no log file, but journal is watched
        item["logpath"] = "journal " + journal
    item["monitored"] = file_ok or journal_ok
    item["maxretry"] = _get(name, "maxretry")
    item["findtime"] = _get(name, "findtime")
    item["bantime"] = _get(name, "bantime")
    return item


def rule_files():
    out = []
    for p in list(JAIL_FILES) + sorted(glob.glob("/etc/fail2ban/jail.d/*.conf")):
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append({"path": p, "size": st.st_size, "mtime": int(st.st_mtime)})
    return out


def status(force=False):
    if not force and _cache["data"] is not None and time.time() - _cache["ts"] < CACHE_TTL:
        return _cache["data"]
    data = _status()
    _cache["ts"] = time.time()
    _cache["data"] = data
    return data


def _status():
    if not installed():
        return {"installed": False, "running": False, "jails": [], "service": "absent",
                "rules": rule_files(), "error": ""}
    running = service_state() == "active"
    jails = []
    rc, out, e = _run(["status"])
    if rc == 0:
        m = re.search(r"Jail list:\s*(.*)", out)
        if m:
            jails = [x.strip() for x in re.split(r"[,\s]+", m.group(1)) if x.strip()]
    detail = [_jail_detail(j) for j in jails]
    return {
        "installed": True, "running": running, "service": service_state(),
        "jails": detail, "rules": rule_files(),
        "error": "" if rc == 0 else (e or out or "fail2ban-client status 失败（服务未启动？）"),
    }


def service_log(lines=40):
    try:
        p = subprocess.run(["journalctl", "-u", "fail2ban", "-n", str(lines), "--no-pager",
                            "-o", "short-iso"], capture_output=True, text=True, timeout=10)
        return p.stdout[-4000:]
    except Exception:
        return ""


def unban(jail, ip):
    _forget()
    if not installed():
        return {"ok": False, "error": "fail2ban 未安装"}
    rc, out, e = _run(["set", jail, "unbanip", ip])
    return {"ok": rc == 0, "message": out or e}


def ban(jail, ip):
    _forget()
    if not installed():
        return {"ok": False, "error": "fail2ban 未安装"}
    rc, out, e = _run(["set", jail, "banip", ip])
    return {"ok": rc == 0, "message": out or e}


def restart():
    _forget()
    try:
        p = subprocess.run(["systemctl", "restart", "fail2ban"], capture_output=True,
                           text=True, timeout=30)
        return {"ok": p.returncode == 0, "message": (p.stderr or p.stdout or "ok")[:300]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def ensure_ssh_jail():
    """Make sure an sshd jail is enabled - with the firewall component gone
    (2.0.24) this is the panel's only intrusion defense."""
    if not installed():
        return {"ok": False, "message": "fail2ban 未安装"}
    existing = ""
    if os.path.isfile(JAIL_LOCAL):
        with open(JAIL_LOCAL, "r", encoding="utf-8", errors="replace") as f:
            existing = f.read()
    if re.search(r"^\s*\[sshd\]", existing, re.M):
        return {"ok": True, "message": "sshd jail 已存在"}
    block = ("\n[sshd]\n"
             "enabled = true\n"
             "maxretry = 5\n"
             "findtime = 10m\n"
             "bantime = 1h\n")
    try:
        os.makedirs(os.path.dirname(JAIL_LOCAL), exist_ok=True)
        with open(JAIL_LOCAL, "a", encoding="utf-8") as f:
            f.write(block)
    except OSError as e:
        return {"ok": False, "message": "jail.local 写入失败：%s" % e}
    _run(["reload"], timeout=15)
    subprocess.run(["systemctl", "restart", "fail2ban"], capture_output=True, timeout=30)
    return {"ok": True, "message": "已启用 sshd jail（5 次失败封 1 小时）"}


def install():
    """Best-effort one-click install for common distros."""
    if installed():
        return {"ok": True, "message": "已安装"}
    cmds = []
    if shutil.which("apt-get"):
        cmds = [["apt-get", "update", "-y"], ["apt-get", "install", "-y", "fail2ban"]]
    elif shutil.which("dnf"):
        cmds = [["dnf", "install", "-y", "fail2ban"]]
    elif shutil.which("yum"):
        cmds = [["yum", "install", "-y", "fail2ban", "fail2ban-firewalld"]]
    elif shutil.which("apk"):
        cmds = [["apk", "add", "--no-cache", "fail2ban"]]
    else:
        return {"ok": False, "error": "无法识别的包管理器"}
    logs = []
    for c in cmds:
        try:
            p = subprocess.run(c, capture_output=True, text=True, timeout=300)
            logs.append("%s -> rc=%d" % (" ".join(c), p.returncode))
            if p.returncode != 0:
                logs.append((p.stderr or p.stdout)[-400:])
                return {"ok": False, "message": "\n".join(logs)}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    subprocess.run(["systemctl", "enable", "--now", "fail2ban"], capture_output=True, timeout=30)
    logs.append("fail2ban 已启动")
    r = ensure_ssh_jail()
    logs.append(r.get("message", ""))
    return {"ok": True, "message": "\n".join(logs)}


def save_jail(name, values):
    """Edit maxretry/findtime/bantime in jail.local and reload, leaving the rest alone."""
    if not re.match(r"^[A-Za-z0-9_.-]{1,64}$", name or ""):
        raise ValueError("jail 名称不合法")
    label = {"maxretry": "最大重试次数", "findtime": "检测窗口", "bantime": "封禁时长"}
    clean = {}
    for key, (lo, hi) in LIMITS.items():
        if key not in values:
            continue
        try:
            v = int(str(values[key]).strip())
        except ValueError:
            raise ValueError("%s必须是整数" % label.get(key, key))
        if key == "bantime" and v == -1:      # -1 = permanent ban
            clean[key] = v
            continue
        if not lo <= v <= hi:
            if key == "bantime":
                raise ValueError("封禁时长超出范围 %d-%d 秒（-1 表示永久）" % (lo, hi))
            raise ValueError("%s超出范围 %d-%d" % (label.get(key, key), lo, hi))
        clean[key] = v
    if not clean:
        raise ValueError("没有需要修改的字段")

    lines = []
    if os.path.isfile(JAIL_LOCAL):
        with open(JAIL_LOCAL, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        try:
            import shutil as _sh
            _sh.copy2(JAIL_LOCAL, os.path.join(conf.BACKUP_DIR,
                                               "jail.local.%d" % int(time.time())))
        except Exception:
            pass

    head = "[%s]" % name
    start = next((i for i, ln in enumerate(lines) if ln.strip().lower() == head.lower()), None)
    pairs = ["%s = %d" % (k, v) for k, v in clean.items()]
    if start is None:
        lines = lines + ([""] if lines and lines[-1].strip() else []) + [head] + pairs
    else:
        end = next((j for j in range(start + 1, len(lines))
                    if lines[j].strip().startswith("[")), len(lines))
        body = lines[start + 1:end]
        for key, v in clean.items():
            pat = re.compile(r"^\s*%s\s*=" % re.escape(key), re.I)
            for j, ln in enumerate(body):
                if pat.match(ln):
                    body[j] = "%s = %d" % (key, v)
                    break
            else:
                body.append("%s = %d" % (key, v))
        lines = lines[:start + 1] + body + lines[end:]

    tmp = JAIL_LOCAL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, JAIL_LOCAL)
    _forget()
    rc, out, err = _run(["reload"], timeout=25)
    if rc != 0:
        rc2, out2, err2 = _run([], timeout=5)
        return {"ok": False, "error": (err or out or "reload 失败")[:300],
                "message": (out2 or err2)[:200], "path": JAIL_LOCAL}
    return {"ok": True, "message": "已写入 %s 并重载" % JAIL_LOCAL, "values": clean}
