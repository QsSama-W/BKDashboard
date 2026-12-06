"""Configuration: paths, config.json read/write, random generators."""

import json
import os
import secrets
import socket
import string
import threading

from . import __version__


def _resolve_home():
    env = os.environ.get("BKDASHBOARD_HOME")
    if env:
        return os.path.abspath(env)
    if os.path.isdir("/opt/bkdashboard"):
        return "/opt/bkdashboard"
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, ".."))


HOME = _resolve_home()
CODE_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(HOME, "data")
WEB_DIR = os.path.join(HOME, "web") if os.path.isdir(os.path.join(HOME, "web")) else os.path.join(CODE_BASE, "web")
MODULE_DIR = os.path.join(HOME, "modules") if os.path.isdir(os.path.join(HOME, "modules")) else os.path.join(CODE_BASE, "modules")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
DB_PATH = os.path.join(DATA_DIR, "bkdashboard.db")
LOG_DIR = os.path.join(DATA_DIR, "logs")
TMP_DIR = os.path.join(DATA_DIR, "tmp")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
UNIT_PATH = "/etc/systemd/system/bkdashboard.service"
SERVICE_NAME = "bkdashboard"
IS_LINUX = os.path.exists("/proc/stat")

DEFAULTS = {
    "version": __version__,
    "bind": "0.0.0.0",
    "port": 0,
    "entry": "",
    # the address to show in the CLI / install summary; empty means "work it
    # out from the interfaces", which on a NAT'd cloud box is the private IP
    "public_host": "",
    "session_timeout": 600,
    "timezone": "",
    "user": {"name": "admin", "hash": "", "salt": "", "iter": 200000},
    "login_guard": {"max_fail": 5, "window": 900, "lock": 900},
    "update": {
        "feed": "https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/dist/manifest.json",
        "repo": "https://github.com/QsSama-W/BKDashboard",
    },
    "modules": {
        # plugin index; the panel refuses any entry without a sha256
        "repo": "https://raw.githubusercontent.com/QsSama-W/BKDashboard-MOD/main/index.json",
    },
    "geo": {
        "enabled": False,
        "mode": "allow",
        "regions": [],
        "allow_ips": [],
        "bypass_private": True,
    },
    "installed_at": 0,
    "installed_version": __version__,
}

_lock = threading.RLock()
_cache = {"mtime": 0.0, "cfg": None}


def ensure_dirs():
    for d in (DATA_DIR, LOG_DIR, TMP_DIR, BACKUP_DIR):
        os.makedirs(d, exist_ok=True)
    os.makedirs(MODULE_DIR, exist_ok=True)


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(force=False):
    with _lock:
        try:
            mtime = os.path.getmtime(CONFIG_PATH)
        except OSError:
            mtime = 0
        if not force and _cache["cfg"] and _cache["mtime"] == mtime:
            return dict(_cache["cfg"])
        data = {}
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        cfg = _merge(DEFAULTS, data)
        _cache["cfg"] = cfg
        _cache["mtime"] = mtime
        return dict(cfg)


def save(cfg):
    ensure_dirs()
    tmp = CONFIG_PATH + ".tmp"
    with _lock:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.write("\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, CONFIG_PATH)
        _cache["cfg"] = dict(cfg)
        _cache["mtime"] = os.path.getmtime(CONFIG_PATH)


def update(**kw):
    """Shallow-merge top-level keys and persist."""
    cfg = load(force=True)
    cfg.update(kw)
    cfg["version"] = __version__
    save(cfg)
    return cfg


def port_in_use(port, host="0.0.0.0"):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def random_port(lo=20000, hi=60000):
    for _ in range(200):
        p = secrets.randbelow(hi - lo) + lo
        if not port_in_use(p):
            return p
    return secrets.randbelow(hi - lo) + lo


def random_entry(n=10):
    return secrets.token_hex(n // 2)


_PW_ALPHABET = "".join(c for c in string.ascii_letters + string.digits + "!@#%^*-_=+" if c not in "Il1O0o")


def random_password(n=16):
    while True:
        pw = "".join(secrets.choice(_PW_ALPHABET) for _ in range(n))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw) and any(c in "!@#%^*-_=+" for c in pw)):
            return pw


def panel_url(entry=None, port=None):
    cfg = load()
    return "http://<server-ip>:%d/%s/" % (port or cfg.get("port") or 0, entry or cfg.get("entry") or "")
