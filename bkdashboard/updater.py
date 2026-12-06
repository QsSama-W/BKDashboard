"""Remote update: manifest check, download, verify, atomic replace, rollback.

Layout contract: `bkdashboard/`, `web/`, `VERSION`, `install.sh`, `bk`, `systemd/`
are code and may be replaced; `data/`, `modules/` are user data and are never
touched by an update.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

from . import __version__, conf, db

CODE_ITEMS = ("bkdashboard", "web", "docs", "VERSION", "install.sh", "uninstall.sh", "bk", "systemd")
MAX_DOWNLOAD = 64 * 1024 * 1024


def current_version():
    return __version__


def _ver_tuple(v):
    out = []
    for part in str(v or "0").replace("-", ".").split("."):
        num = "".join(c for c in part if c.isdigit())
        out.append(int(num) if num else 0)
    return tuple(out + [0] * (4 - len(out)))


def _get(url, timeout=15, limit=MAX_DOWNLOAD):
    req = urllib.request.Request(url, headers={
        "User-Agent": "bkdashboard/" + current_version(),
        "Accept": "application/json, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("响应过大")
    return data


def check(feed=None):
    """Query the feed. Also reports how many terminal sessions are open."""
    cfg = conf.load()
    feed = feed or (cfg.get("update") or {}).get("feed")
    if not feed:
        return {"ok": False, "error": "未配置更新源"}
    try:
        raw = _get(feed, timeout=12, limit=512 * 1024)
        data = json.loads(raw.decode("utf-8"))
    except Exception as e:
        return {"ok": False, "error": "无法访问更新源：%s" % e, "feed": feed,
                "current": current_version()}
    latest = str(data.get("version") or "")
    return {
        "ok": True, "feed": feed, "current": current_version(), "latest": latest,
        "notes": data.get("notes", ""), "url": data.get("url", ""),
        "sha256": data.get("sha256", ""), "date": data.get("date", ""),
        "update_available": _ver_tuple(latest) > _ver_tuple(current_version()),
    }


def _download(url, dest, sha256=""):
    req = urllib.request.Request(url, headers={"User-Agent": "bkdashboard/" + current_version()})
    h = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_DOWNLOAD:
                raise ValueError("安装包超过 %d MB" % (MAX_DOWNLOAD // 1048576))
            h.update(chunk)
            f.write(chunk)
    digest = h.hexdigest()
    if sha256 and digest.lower() != sha256.lower():
        raise ValueError("校验失败：sha256 不匹配（%s…）" % digest[:12])
    return {"size": total, "sha256": digest}


def _safe_extract(tar_path, dest):
    os.makedirs(dest, exist_ok=True)
    with tarfile.open(tar_path, "r:*") as tf:
        for m in tf.getmembers():
            name = m.name.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise ValueError("安装包包含非法路径：%s" % m.name)
            if not (m.isfile() or m.isdir() or m.issym()):
                continue
        tf.extractall(dest)


def _staging_root(staging):
    entries = [e for e in os.listdir(staging) if not e.startswith(".")]
    if len(entries) == 1 and os.path.isdir(os.path.join(staging, entries[0])):
        return os.path.join(staging, entries[0])
    return staging


def apply_package(tar_path, sha256=""):
    """Replace code dirs with the package contents; rollback on failure."""
    ts = time.strftime("%Y%m%d-%H%M%S")
    staging = os.path.join(conf.TMP_DIR, "staging-" + ts)
    shutil.rmtree(staging, ignore_errors=True)
    _safe_extract(tar_path, staging)
    root = _staging_root(staging)
    if not os.path.isdir(os.path.join(root, "bkdashboard")):
        raise ValueError("安装包结构不正确：缺少 bkdashboard/ 目录")
    backup = os.path.join(conf.BACKUP_DIR, "upd-" + ts)
    os.makedirs(backup, exist_ok=True)
    moved = []
    try:
        # Stage the new code next to the live one first. The switch itself is
        # then two renames, so the window in which /opt/bkdashboard/bkdashboard
        # does not exist is microseconds instead of "however long copytree
        # takes" - that window is what breaks a `bk` menu running in another
        # SSH session, and what a systemd restart would trip over.
        staged = []
        for item in CODE_ITEMS:
            src = os.path.join(root, item)
            if not os.path.exists(src):
                continue
            tmp = os.path.join(conf.HOME, item + ".new")
            if os.path.isdir(tmp):
                shutil.rmtree(tmp, ignore_errors=True)
            elif os.path.exists(tmp):
                os.remove(tmp)
            if os.path.isdir(src):
                shutil.copytree(src, tmp)
            else:
                shutil.copy2(src, tmp)
            staged.append((item, tmp))
        for item, tmp in staged:
            live = os.path.join(conf.HOME, item)
            if os.path.exists(live):
                shutil.move(live, os.path.join(backup, item))
                moved.append(item)
            os.replace(tmp, live)
        for item in ("bk", "install.sh"):
            p = os.path.join(conf.HOME, item)
            if os.path.isfile(p):
                try:
                    os.chmod(p, 0o755)
                except OSError:
                    pass
        pyc = os.path.join(conf.HOME, "bkdashboard", "__pycache__")
        shutil.rmtree(pyc, ignore_errors=True)
        db.migrate()
        new_ver = ""
        try:
            with open(os.path.join(conf.HOME, "VERSION"), "r", encoding="utf-8") as f:
                new_ver = f.read().strip()
        except OSError:
            pass
        return {"backup": backup, "root": root, "items": moved, "version": new_ver}
    except Exception:
        for item in CODE_ITEMS:
            tmp = os.path.join(conf.HOME, item + ".new")
            if os.path.isdir(tmp):
                shutil.rmtree(tmp, ignore_errors=True)
            elif os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        for item in CODE_ITEMS:
            dst = os.path.join(conf.HOME, item)
            if os.path.exists(dst):
                if os.path.isdir(dst):
                    shutil.rmtree(dst, ignore_errors=True)
                else:
                    try:
                        os.remove(dst)
                    except OSError:
                        pass
            src = os.path.join(backup, item)
            if os.path.exists(src):
                shutil.move(src, dst)
        raise


def _systemd_owns_us():
    """Is this very process the one systemd would restart?

    `systemctl restart bkdashboard` only helps if systemd actually manages the
    running process. Started by hand (or by a different unit name), the command
    succeeds and changes nothing - the old code keeps serving the old code and
    the panel keeps reporting the old version.
    """
    if not (shutil.which("systemctl") and os.path.exists(conf.UNIT_PATH)):
        return False
    try:
        rc, out, _ = _run_quiet(["systemctl", "show", "-p", "MainPID", "--value", "bkdashboard"])
        if rc != 0 or not out.strip().isdigit():
            return False
        return int(out.strip()) == os.getpid()
    except Exception:
        return False


def _run_quiet(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)


def restart(delay=1.2, block=False):
    """Restart this process so the freshly unpacked code is the code that runs.

    Returns how it was done, so the caller can tell the operator when a manual
    restart is still needed.
    """
    def _do():
        try:
            if _systemd_owns_us():
                subprocess.run(["systemctl", "restart", "bkdashboard"], timeout=30,
                               capture_output=True)
                return
            # not under systemd (or a different unit): replace ourselves
            os.execv(sys.executable, [sys.executable,
                                      os.path.join(conf.HOME, "bkdashboard", "main.py"), "serve"])
        except Exception:
            os._exit(0)

    if block:
        time.sleep(delay)
        _do()
        return "blocking"
    threading.Timer(delay, _do).start()
    return "systemd" if _systemd_owns_us() else "exec"


def active_terminals():
    """Terminal sessions that a restart would kill."""
    try:
        from . import term
        return term.listing()
    except Exception:
        return []


def run(url=None, sha256=None, feed=None, async_restart=True):
    meta = check(feed) if not url else {"ok": True, "url": url, "sha256": sha256 or "",
                                        "latest": ""}
    if not meta.get("ok"):
        return {"ok": False, "error": meta.get("error")}
    # the panel restarts at the end of an update, which takes every PTY with it
    terms = active_terminals()
    url = meta.get("url")
    sha256 = meta.get("sha256") or sha256
    if not url:
        return {"ok": False, "error": "更新源未提供下载地址"}
    os.makedirs(conf.TMP_DIR, exist_ok=True)
    pkg = os.path.join(conf.TMP_DIR, "bkdashboard-update.tar.gz")
    try:
        info = _download(url, pkg, sha256)
        res = apply_package(pkg, sha256)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    db.log_event("admin", "update", "panel updated to %s" % (meta.get("latest") or ""),
                 {"url": url, "sha256": info["sha256"][:16]})
    how = restart() if async_restart else "manual"
    try:
        with open(os.path.join(conf.HOME, "VERSION"), "r", encoding="utf-8") as f:
            on_disk = f.read().strip()
    except OSError:
        on_disk = ""
    return {"ok": True, "version": res.get("version") or meta.get("latest") or current_version(),
            "size": info["size"], "sha256": info["sha256"], "backup": res["backup"],
            "restart": bool(async_restart), "restart_by": how,
            "on_disk": on_disk, "running": current_version(),
            "terminals": len(terms)}
