"""Authentication: password hashing, sessions, login throttling, entry guard."""

import hashlib
import hmac
import secrets
import time

from . import conf, db

ITER_DEFAULT = 200000


def hash_password(pw, salt=None, iters=ITER_DEFAULT):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), iters)
    return {"hash": dk.hex(), "salt": salt, "iter": iters}


def verify_password(pw, user):
    if not user or not user.get("hash"):
        return False
    calc = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"),
                               bytes.fromhex(user["salt"]), int(user["iter"]))
    return hmac.compare_digest(calc.hex(), user["hash"])


def current_user():
    cfg = conf.load()
    return cfg.get("user") or {}


def set_password(pw):
    cfg = conf.load(force=True)
    u = cfg.get("user") or {"name": "admin"}
    h = hash_password(pw)
    cfg["user"] = {"name": u.get("name") or "admin", "hash": h["hash"],
                   "salt": h["salt"], "iter": h["iter"]}
    conf.save(cfg)
    destroy_all_sessions()
    db.log_event(cfg["user"]["name"], "security", "password changed")


def set_username(name):
    cfg = conf.load(force=True)
    u = cfg.get("user") or {}
    u["name"] = name
    cfg["user"] = u
    conf.save(cfg)
    destroy_all_sessions()


def init_user(name, pw):
    cfg = conf.load(force=True)
    h = hash_password(pw)
    cfg["user"] = {"name": name, "hash": h["hash"], "salt": h["salt"], "iter": h["iter"]}
    cfg["installed_at"] = int(time.time())
    cfg["installed_version"] = conf.__dict__.get("__version__", "")
    conf.save(cfg)
    db.x("INSERT OR REPLACE INTO users(name,pw_hash,pw_salt,pw_iter,created,updated) "
         "VALUES(?,?,?,?,?,?)",
         (name, h["hash"], h["salt"], h["iter"], int(time.time()), int(time.time())))


def _guard():
    return (conf.load().get("login_guard") or {})


def locked_for(ip):
    g = _guard()
    window = int(g.get("window", 900))
    since = int(time.time()) - window
    row = db.q1("SELECT COUNT(*) AS n, MAX(ts) AS last FROM login_log WHERE ip=? AND ok=0 AND ts>=?",
                (ip, since))
    fails = row["n"] if row else 0
    if fails < int(g.get("max_fail", 5)):
        return 0
    remain = int(g.get("lock", 900)) - (int(time.time()) - int(row["last"] or 0))
    return max(0, remain)


def login(name, pw, ip, ua):
    """Returns (sid, error). error is a user facing message."""
    wait = locked_for(ip)
    if wait > 0:
        db.x("INSERT INTO login_log(ts,ip,ua,ok,reason) VALUES(?,?,?,?,?)",
             (int(time.time()), ip, ua, 0, "locked"))
        return None, "尝试过于频繁，请 %d 秒后再试" % wait
    u = current_user()
    if not u.get("hash"):
        return None, "面板未初始化，请执行 bk init"
    if not hmac.compare_digest(str(name), str(u.get("name", ""))) or not verify_password(pw, u):
        db.x("INSERT INTO login_log(ts,ip,ua,ok,reason) VALUES(?,?,?,?,?)",
             (int(time.time()), ip, ua, 0, "bad credentials"))
        return None, "用户名或密码错误"
    sid = secrets.token_urlsafe(32)
    now = int(time.time())
    timeout = int(conf.load().get("session_timeout") or 600)
    db.x("INSERT INTO sessions(sid,user_id,ip,ua,created,last_seen,expires) VALUES(?,?,?,?,?,?,?)",
         (sid, 1, ip, ua[:200], now, now, now + max(timeout, 3600)))
    db.x("INSERT INTO login_log(ts,ip,ua,ok,reason) VALUES(?,?,?,?,?)",
         (int(time.time()), ip, ua, 1, "ok"))
    db.x("UPDATE users SET last_login=? WHERE id=1", (now,))
    # keep at most 5 sessions per ip
    rows = db.q("SELECT sid FROM sessions WHERE ip=? ORDER BY last_seen DESC", (ip,))
    for r in rows[5:]:
        db.x("DELETE FROM sessions WHERE sid=?", (r["sid"],))
    prune()
    return sid, None


def touch(sid, activity=True):
    """Validate session; returns session row or None. Enforces idle timeout.

    Background polling (activity=False) must not keep the session alive,
    otherwise a page left open would never hit the 10 minute idle limit.
    """
    if not sid:
        return None
    row = db.q1("SELECT * FROM sessions WHERE sid=?", (sid,))
    if not row:
        return None
    now = int(time.time())
    timeout = int(conf.load().get("session_timeout") or 600)
    if now - int(row["last_seen"]) > timeout or now > int(row["expires"] or 0):
        db.x("DELETE FROM sessions WHERE sid=?", (sid,))
        return None
    if activity and now - int(row["last_seen"]) >= 10:
        db.x("UPDATE sessions SET last_seen=?, expires=? WHERE sid=?",
             (now, now + max(timeout, 3600), sid))
    return dict(row)


def open_token(sid):
    """Token that lets the browser keep using the panel after the entry is hidden.

    Bound to the session id with the per-install salt, so a stolen token is just
    as useless as a stolen session cookie and dies with it.
    """
    if not sid:
        return ""
    salt = (conf.load().get("user") or {}).get("salt") or "bkdashboard"
    return hmac.new(str(salt).encode("utf-8"), sid.encode("utf-8"), hashlib.sha256).hexdigest()[:40]


def open_session(sid, token):
    """Validate (session, open token); returns session row or None."""
    row = peek(sid)
    if not row or not token:
        return None
    if not hmac.compare_digest(open_token(sid), token):
        return None
    return row


def peek(sid):
    """Read-only validity check, never refreshes last_seen."""
    if not sid:
        return None
    row = db.q1("SELECT * FROM sessions WHERE sid=?", (sid,))
    if not row:
        return None
    now = int(time.time())
    timeout = int(conf.load().get("session_timeout") or 600)
    if now - int(row["last_seen"]) > timeout or now > int(row["expires"] or 0):
        return None
    return dict(row)


def logout(sid):
    if sid:
        db.x("DELETE FROM sessions WHERE sid=?", (sid,))


def destroy_all_sessions():
    db.x("DELETE FROM sessions")


def prune():
    now = int(time.time())
    db.x("DELETE FROM sessions WHERE expires < ? OR last_seen < ?", (now, now - 86400))
    db.x("DELETE FROM login_log WHERE id < (SELECT MAX(id)-5000 FROM login_log)")


def check_entry(given):
    cfg = conf.load()
    entry = cfg.get("entry") or ""
    if not entry or not given:
        return False
    return hmac.compare_digest(entry, given.strip("/"))


def rotate_entry(new=None):
    cfg = conf.load(force=True)
    cfg["entry"] = new or conf.random_entry()
    conf.save(cfg)
    destroy_all_sessions()
    db.log_event(cfg["user"].get("name", "admin"), "security", "entry rotated")
    return cfg["entry"]
