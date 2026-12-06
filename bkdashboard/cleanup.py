"""Remove everything the panel left behind.

Used by `bk uninstall` and by the standalone uninstall.sh (which calls in here
when the code is still present). Files and services only - the panel no longer
touches the system firewall at all (2.0.24 removed that feature); leftover
rules from older versions, if any, are the operator's to delete.
"""

import os
import shutil
import subprocess

UNIT_FILES = ("/etc/systemd/system/bkdashboard.service", "/etc/systemd/system/bkpanel.service")
BIN_LINKS = ("/usr/local/bin/bk",)
HOMES = ("/opt/bkdashboard", "/opt/bkpanel")


def _run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", "命令不存在：%s" % cmd[0]
    except Exception as e:
        return 1, "", str(e)


def _has(cmd):
    return shutil.which(cmd) is not None


def purge_firewall():
    """The panel never manages the firewall - nothing to purge.

    Kept as an entry point so old callers (uninstall flows) keep working.
    """
    return {"skipped": True, "kept": ["防火墙由系统自行管理，面板不触碰"]}


# ---------------- service / files ----------------
def purge_service():
    """Stop, disable and delete the unit; drop the bk link."""
    done = []
    for name in ("bkdashboard", "bkpanel"):
        if _has("systemctl"):
            _run(["systemctl", "stop", name], timeout=20)
            _run(["systemctl", "disable", name], timeout=20)
    for path in UNIT_FILES:
        if os.path.isfile(path):
            try:
                os.remove(path)
                done.append(path)
            except OSError:
                pass
    if _has("systemctl"):
        _run(["systemctl", "daemon-reload"], timeout=20)
    for path in BIN_LINKS:
        if os.path.islink(path) or os.path.isfile(path):
            try:
                os.remove(path)
                done.append(path)
            except OSError:
                pass
    return done


def purge_home(keep_data=False):
    """Delete the install directory (and the legacy one)."""
    removed = []
    for home in HOMES:
        if not os.path.isdir(home):
            continue
        if keep_data:
            for item in ("bkdashboard", "web", "systemd", "docs", "install.sh", "bk", "VERSION"):
                p = os.path.join(home, item)
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                elif os.path.isfile(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            removed.append(home + "（保留 data/ 与 modules/）")
        else:
            shutil.rmtree(home, ignore_errors=True)
            removed.append(home)
    return removed


def purge_all(keep_data=False):
    return {
        "firewall": purge_firewall(),
        "service": purge_service(),
        "home": purge_home(keep_data),
    }
