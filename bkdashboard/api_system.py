"""System + auth API."""

import json

from . import __version__, auth, conf, db, sshaudit, sysinfo, web


def _actor(ctx):
    cfg = conf.load()
    return ((cfg.get("user") or {}).get("name")) or "admin"


@web.route("POST", r"/api/login", auth_required=False)
def login(ctx):
    body = ctx.json()
    name = str(body.get("username") or "").strip()
    pw = str(body.get("password") or "")
    if not name or not pw:
        return web.err("请输入用户名和密码", 400)
    sid, error = auth.login(name, pw, ctx.ip, ctx.ua)
    if error:
        return web.err(error, 403 if "频繁" in error else 401)
    cfg = conf.load()
    timeout = int(cfg.get("session_timeout") or 600)
    age = max(timeout, 3600)
    # Path=/ so the browser keeps the session after the entry disappears from the
    # address bar; bk_open ties that entry-less access to this very session.
    r = web.ok({"user": name, "entry": cfg.get("entry"), "timeout": timeout})
    r.headers["Set-Cookie"] = [
        "bk_sid=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (sid, age),
        "bk_open=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (auth.open_token(sid), age),
        "bk_entry=%s; Path=/; SameSite=Lax; Max-Age=%d" % (cfg.get("entry") or "", age),
    ]
    db.log_event(name, "auth", "login ok", {"ip": ctx.ip})
    return r


@web.route("POST", r"/api/logout")
def logout(ctx):
    auth.logout(ctx.h.cookie("bk_sid"))
    r = web.ok({"logout": True})
    # bk_entry survives on purpose: the login screen stays reachable at the bare
    # origin (no entry in the address bar) for the browser that already knew it.
    r.headers["Set-Cookie"] = [
        "bk_sid=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
        "bk_open=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
    ]
    return r


@web.route("GET", r"/api/session")
def session(ctx):
    cfg = conf.load()
    row = ctx.session or {}
    return {
        "user": (cfg.get("user") or {}).get("name"),
        "entry": cfg.get("entry"),
        "version": __version__,
        "timeout": int(cfg.get("session_timeout") or 600),
        "last_seen": row.get("last_seen"),
        "ip": row.get("ip"),
        "demo": sysinfo.SYS.demo,
        "modules": [],
    }


@web.route("GET", r"/api/overview")
def overview(ctx):
    return sysinfo.SYS.overview()


@web.route("GET", r"/api/metrics")
def metrics(ctx):
    if ctx.get("live") in ("1", "true"):
        return {"hours": 0, "rows": sysinfo.SYS.live_rows()}
    hours = ctx.get("hours", "6")
    try:
        hours = max(1, min(int(hours), 168))
    except ValueError:
        hours = 6
    rows = sysinfo.SYS.history(hours)
    return {"hours": hours, "rows": rows}


@web.route("GET", r"/api/procs")
def procs(ctx):
    limit = ctx.get("limit", "40")
    try:
        limit = max(1, min(int(limit), 500))
    except ValueError:
        limit = 40
    return sysinfo.SYS.procs(sort=ctx.get("sort", "cpu"), limit=limit,
                             query=ctx.get("q", "").strip())


@web.route("POST", r"/api/proc/kill")
def proc_kill(ctx):
    body = ctx.json()
    pid = int(body.get("pid") or 0)
    sig = int(body.get("signal") or 15)
    if sig not in (15, 9):
        return web.err("信号仅支持 15(TERM) / 9(KILL)")
    try:
        sysinfo.SYS.kill(pid, sig)
    except Exception as e:
        return web.err(str(e), 400)
    db.log_event(_actor(ctx), "process", "kill pid=%d sig=%d" % (pid, sig),
                 {"ip": ctx.ip})
    return {"pid": pid, "signal": sig}


@web.route("GET", r"/api/ssh")
def ssh(ctx):
    win = ctx.get("window", "7d")
    if win not in sshaudit.WINDOWS:
        win = "7d"
    return sshaudit.summary(win)


@web.route("GET", r"/api/events")
def events(ctx):
    rows = db.q("SELECT * FROM events ORDER BY id DESC LIMIT 120")
    out = []
    for r in rows:
        d = dict(r)
        if d.get("extra"):
            try:
                d["extra"] = json.loads(d["extra"])
            except Exception:
                pass
        out.append(d)
    return {"rows": out}

