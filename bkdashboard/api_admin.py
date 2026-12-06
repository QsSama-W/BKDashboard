"""Admin API: settings, updates, service control, terminal, plugins."""

import base64
import json
import os
import re
import shutil
import urllib.request
import subprocess
import threading
import time

from . import __version__, about as about_info, auth, conf, db, modules, term, updater, web


def _actor():
    return ((conf.load().get("user") or {}).get("name")) or "admin"


def _restart_later(delay=1.2):
    threading.Timer(delay, _do_restart).start()


def _do_restart():
    updater.restart(delay=0.1)


# ---------------- version / update ----------------
@web.route("GET", r"/api/version")
def version(ctx):
    cfg = conf.load()
    return {
        "version": __version__,
        "feed": (cfg.get("update") or {}).get("feed"),
        "installed_at": cfg.get("installed_at"),
        "installed_version": cfg.get("installed_version"),
        "port": cfg.get("port"),
        "entry": cfg.get("entry"),
        "python": __import__("sys").version.split()[0],
        "home": conf.HOME,
    }


@web.route("POST", r"/api/update/check")
def update_check(ctx):
    d = updater.check(ctx.json().get("feed") or None)
    if isinstance(d, dict) and d.get("ok"):
        d["terminals"] = len(updater.active_terminals())
    return d

@web.route("POST", r"/api/update/run")
def update_run(ctx):
    b = ctx.json()
    res = updater.run(url=b.get("url") or None, sha256=b.get("sha256") or None,
                      feed=b.get("feed") or None)
    db.log_event(_actor(), "update", "run -> %s" % ("ok" if res.get("ok") else res.get("error")),
                 {"ip": ctx.ip})
    return res


# ---------------- settings ----------------
@web.route("POST", r"/api/setting/username")
def set_username(ctx):
    name = str(ctx.json().get("username") or "").strip()
    if not re.match(r"^[A-Za-z0-9_.\-]{3,32}$", name):
        return web.err("用户名需为 3-32 位字母、数字、下划线、点或短横线")
    auth.set_username(name)
    db.log_event(name, "security", "username changed", {"ip": ctx.ip})
    return {"username": name, "relogin": True}


@web.route("POST", r"/api/setting/password")
def set_password(ctx):
    b = ctx.json()
    old, new = str(b.get("old") or ""), str(b.get("new") or "")
    if len(new) < 8:
        return web.err("新密码至少 8 位")
    if not auth.verify_password(old, conf.load().get("user") or {}):
        return web.err("原密码不正确", 403)
    auth.set_password(new)
    return {"changed": True, "relogin": True}


@web.route("POST", r"/api/setting/port")
def set_port(ctx):
    b = ctx.json()
    try:
        port = int(b.get("port"))
    except (TypeError, ValueError):
        return web.err("端口不合法")
    if not (1 <= port <= 65535):
        return web.err("端口范围 1-65535")
    cfg = conf.load()
    if port != cfg.get("port") and conf.port_in_use(port):
        return web.err("端口 %d 已被占用" % port)
    cfg["port"] = port
    conf.save(cfg)
    db.log_event(_actor(), "settings", "port -> %d" % port, {"ip": ctx.ip})
    _restart_later()
    return {"port": port, "restart": True}


@web.route("POST", r"/api/setting/entry")
def set_entry(ctx):
    b = ctx.json()
    entry = str(b.get("entry") or "").strip().strip("/")
    if entry and not re.match(r"^[A-Za-z0-9_-]{4,32}$", entry):
        return web.err("安全入口需为 4-32 位字母数字（可含 - _）")
    new = auth.rotate_entry(entry or None)
    cfg = conf.load()
    return {"entry": new, "url": "/" + new + "/", "port": cfg.get("port"), "relogin": True}


@web.route("POST", r"/api/setting/timeout")
def set_timeout(ctx):
    b = ctx.json()
    try:
        v = int(b.get("seconds"))
    except (TypeError, ValueError):
        return web.err("参数不合法")
    if not (60 <= v <= 86400):
        return web.err("范围 60-86400 秒")
    cfg = conf.load()
    cfg["session_timeout"] = v
    conf.save(cfg)
    db.log_event(_actor(), "settings", "session timeout -> %ds" % v, {"ip": ctx.ip})
    return {"timeout": v}


TZ_ROOT = "/usr/share/zoneinfo"
TZ_HINT = {"Asia/Shanghai": "中国标准时间", "Asia/Hong_Kong": "香港", "Asia/Taipei": "台北",
           "Asia/Singapore": "新加坡", "Asia/Tokyo": "东京", "UTC": "协调世界时",
           "Europe/London": "伦敦", "Europe/Berlin": "柏林", "America/New_York": "纽约",
           "America/Los_Angeles": "洛杉矶"}


def current_tz():
    try:
        with open("/etc/timezone", "r", encoding="utf-8") as f:
            z = f.read().strip()
        if z:
            return z
    except OSError:
        pass
    try:
        link = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in link:
            return link.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return conf.load().get("timezone") or "UTC"


def zone_list():
    zones = set()
    if os.path.isdir(TZ_ROOT):
        for region in sorted(os.listdir(TZ_ROOT)):
            if region in ("posix", "right", "SystemV", "Etc") or region.startswith("."):
                continue
            sub = os.path.join(TZ_ROOT, region)
            if not os.path.isdir(sub):
                continue
            for city in sorted(os.listdir(sub)):
                if re.match(r"^[A-Za-z0-9_+\-]{1,40}$", city):
                    zones.add(region + "/" + city)
    zones.add("UTC")
    zones = sorted(zones)
    cur = current_tz()
    if cur not in zones:
        zones.insert(0, cur)
    return [{"name": z, "label": TZ_HINT.get(z, "")} for z in zones]


@web.route("GET", r"/api/setting/timezone")
def get_timezone(ctx):
    return {"current": current_tz(), "zones": zone_list(),
            "now": time.strftime("%Y-%m-%d %H:%M:%S"), "offset": time.strftime("%z")}


@web.route("POST", r"/api/setting/timezone")
def set_timezone(ctx):
    zone = str(ctx.json().get("zone") or "").strip()
    if not re.match(r"^[A-Za-z0-9_+\-/]{1,64}$", zone):
        return web.err("时区名称不合法", 400)
    path = os.path.join(TZ_ROOT, zone)
    if zone != "UTC" and not os.path.isfile(path):
        return web.err("时区不存在：%s" % zone, 400)
    # timedatectl needs a running systemd. In containers the binary exists but
    # fails, which the operator cannot fix - fall back to writing the symlink
    # ourselves instead of reporting a dead end.
    msg, err, ok = "", "", False
    if shutil.which("timedatectl") and os.path.isdir("/run/systemd/system"):
        try:
            p = subprocess.run(["timedatectl", "set-timezone", zone], capture_output=True,
                               text=True, timeout=15)
            msg = (p.stdout or p.stderr or "").strip()
            ok = p.returncode == 0
            if not ok:
                err = msg
        except (OSError, subprocess.SubprocessError) as e:
            err = str(e)
    if not ok:
        target = path
        if not os.path.isfile(target) and zone == "UTC":
            target = os.path.join(TZ_ROOT, "Etc", "UTC")
        try:
            if os.path.lexists("/etc/localtime"):
                os.remove("/etc/localtime")
            os.symlink(target, "/etc/localtime")
            with open("/etc/timezone", "w", encoding="utf-8") as f:
                f.write(zone + "\n")
            msg = "已写入 /etc/localtime"
        except OSError as e:
            return web.err("设置失败：%s" % (err or e), 500)

    # the panel is already running: re-read the zone in this process instead of
    # restarting the service (a restart killed the response and the session)
    os.environ["TZ"] = zone
    try:
        time.tzset()
    except Exception:
        pass
    conf.update(timezone=zone)
    db.log_event(_actor(), "settings", "timezone -> %s" % zone, {"ip": ctx.ip})
    return {"zone": zone, "message": msg, "restart": False}


@web.route("GET", r"/api/about")
def about(ctx):
    return about_info.readme()


@web.route("POST", r"/api/service/restart")
def service_restart(ctx):
    db.log_event(_actor(), "service", "restart panel", {"ip": ctx.ip})
    _restart_later()
    return {"restart": True}


# ---------------- terminal ----------------
@web.route("GET", r"/api/term/list")
def term_list(ctx):
    return {"sessions": term.listing()}


@web.route("POST", r"/api/term/new")
def term_new(ctx):
    b = ctx.json()
    try:
        s = term.create(cols=int(b.get("cols") or 100), rows=int(b.get("rows") or 30),
                        user=_actor())
    except Exception as e:
        return web.err(str(e), 400)
    db.log_event(_actor(), "terminal", "session %s opened" % s.id[:8], {"ip": ctx.ip})
    return {"id": s.id, "pid": s.proc.pid}


@web.route("POST", r"/api/term/close")
def term_close(ctx):
    tid = ctx.json().get("id") or ""
    term.close(tid)
    return {"closed": tid}


@web.route("GET", r"/api/term/ws")
def term_ws(ctx):
    h = ctx.h
    tid = ctx.get("tid")
    sess = term.get(tid)
    if not sess:
        return web.err("终端会话不存在", 404)
    sock = h.ws_upgrade()
    if sock is None:
        return web.WS_HANDLED
    ws = sock if isinstance(sock, web.WsConn) else web.WsConn(sock)
    first = sess.attach()   # prompt/motd produced before this ws attached
    if first:
        ws.send_json({"t": "out", "d": base64.b64encode(first).decode("ascii")})
    last_ping = time.time()
    last_check = time.time()
    sid = h.cookie("bk_sid")
    try:
        while not ws.closed and not sess.closed:
            if time.time() - last_check > 20:
                last_check = time.time()
                if not auth.peek(sid):
                    ws.send_json({"t": "expired", "msg": "会话已超时，请重新登录"})
                    break
            out = sess.drain()
            if out:
                ws.send_json({"t": "out", "d": base64.b64encode(out).decode("ascii")})
            msg = ws.poll()
            if msg:
                _op, payload = msg
                try:
                    data = json.loads(payload.decode("utf-8"))
                except Exception:
                    continue
                t = data.get("t")
                if t == "in":
                    sess.write(data.get("d", ""))
                elif t == "resize":
                    sess.resize(int(data.get("cols") or 100), int(data.get("rows") or 30))
                elif t == "close":
                    sess.close("client")
            if time.time() - last_ping > 25:
                ws.send(0x9, b"")
                last_ping = time.time()
        if sess.closed:
            ws.send_json({"t": "exit"})
    finally:
        try:
            ws.close()
        except Exception:
            pass
    return web.WS_HANDLED


# ---------------- modules ----------------
@web.route("GET", r"/api/modules")
def modules_list(ctx):
    cfg = conf.load()
    return {
        "dir": conf.MODULE_DIR,
        "modules": modules.listing(),
        "inventory": modules.inventory(),
        "repo": (cfg.get("modules") or {}).get("repo", ""),
        "limits": {"upload": modules.MAX_UPLOAD, "ext": sorted(modules.ALLOWED_EXT)},
    }


@web.route("POST", r"/api/modules/reload")
def modules_reload(ctx):
    return {"modules": modules.load_all(), "inventory": modules.inventory()}


def _mod_wrap(fn):
    def inner(ctx):
        try:
            return fn(ctx)
        except modules.ModuleError as e:
            return web.err(e.msg, e.code)
    inner.__name__ = fn.__name__
    inner.__doc__ = fn.__doc__
    return inner


@web.route("POST", r"/api/modules/upload")
@_mod_wrap
def modules_upload(ctx):
    """Raw body upload. ?name=<file.py|file.zip> picks the install path."""
    name = str(ctx.get("name") or "").strip()
    if not name:
        return web.err("缺少 name 参数")
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.(py|zip)$", name):
        return web.err("文件名只能是 <名>.py 或 <名>.zip")
    n = int(ctx.h.headers.get("Content-Length") or 0)
    if n <= 0:
        return web.err("空文件")
    if n > modules.MAX_UPLOAD:
        return web.err("文件过大（%d 字节，上限 %d）" % (n, modules.MAX_UPLOAD))
    buf = bytearray()
    while len(buf) < n:
        chunk = ctx.h.rfile.read(min(65536, n - len(buf)))
        if not chunk:
            break
        buf += chunk
    if len(buf) != n:
        ctx.h.close_connection = True
        return web.err("上传中断", 400)
    ctx.mark_body_done()
    data = bytes(buf)
    if name.endswith(".py"):
        res = modules.install_py(name, data)
    else:
        res = modules.install_zip(data)
    loaded = modules.load_all()
    item = next((m for m in loaded if m.get("slug") == res["slug"]), None)
    db.log_event(_actor(), "modules", "upload %s (%d bytes)" % (name, n), {"ip": ctx.ip})
    return {"installed": res, "module": item, "inventory": modules.inventory()}


@web.route("POST", r"/api/modules/install")
@_mod_wrap
def modules_install(ctx):
    """Download a module from a repository index and install it."""
    b = ctx.json()
    url = str(b.get("url") or "").strip()
    sha = str(b.get("sha256") or "").strip()
    name = str(b.get("name") or "").strip()
    if not url.startswith("https://"):
        return web.err("只允许 https 下载")
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.zip$", name):
        return web.err("name 必须是 <名>.zip")
    if not sha:
        return web.err("缺少 sha256，拒绝安装未校验的插件")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BKDashboard"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(modules.MAX_UPLOAD + 1)
    except Exception as e:
        return web.err("下载失败：%s" % e, 502)
    if len(data) > modules.MAX_UPLOAD:
        return web.err("插件包过大")
    res = modules.install_zip(data, sha256=sha)
    loaded = modules.load_all()
    item = next((m for m in loaded if m.get("slug") == res["slug"]), None)
    db.log_event(_actor(), "modules", "install %s from %s" % (name, url), {"ip": ctx.ip})
    return {"installed": res, "module": item, "inventory": modules.inventory()}


@web.route("GET", r"/api/modules/remote")
@_mod_wrap
def modules_remote(ctx):
    """Fetch a repository index: {"modules":[{"name","version","desc","url","sha256","size"}]}"""
    cfg = conf.load()
    repo = str(ctx.get("repo") or (cfg.get("modules") or {}).get("repo") or "").strip()
    if not repo:
        return web.err("还没有配置插件仓库地址", 400)
    if not repo.startswith("https://"):
        return web.err("仓库地址必须是 https")
    try:
        req = urllib.request.Request(repo, headers={"User-Agent": "BKDashboard"})
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read(1024 * 1024)
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        return web.err("读取仓库失败：%s" % e, 502)
    rows = []
    for m in (data.get("modules") or []) if isinstance(data, dict) else []:
        if not isinstance(m, dict):
            continue
        nm = str(m.get("name") or "").strip()
        if not modules.SLUG_RE.match(nm):
            continue
        rows.append({
            "name": nm,
            "version": str(m.get("version") or ""),
            "desc": str(m.get("desc") or "")[:200],
            "url": str(m.get("url") or ""),
            "sha256": str(m.get("sha256") or ""),
            "size": int(m.get("size") or 0),
            "installed": any(i["slug"] == nm for i in modules.inventory()),
        })
    return {"repo": repo, "rows": rows}


@web.route("POST", r"/api/modules/toggle")
@_mod_wrap
def modules_toggle(ctx):
    b = ctx.json()
    res = modules.toggle(b.get("slug"), bool(b.get("enabled")))
    loaded = modules.load_all()
    db.log_event(_actor(), "modules", "%s %s" % ("enable" if res["enabled"] else "disable", res["slug"]),
                 {"ip": ctx.ip})
    return {"result": res, "inventory": modules.inventory()}


@web.route("POST", r"/api/modules/remove")
@_mod_wrap
def modules_remove(ctx):
    b = ctx.json()
    res = modules.remove(b.get("slug"), keep_ui=bool(b.get("keep_ui")))
    loaded = modules.load_all()
    db.log_event(_actor(), "modules", "remove %s" % res["slug"], {"ip": ctx.ip})
    return {"result": res, "inventory": modules.inventory()}


@web.route("POST", r"/api/modules/repo")
@_mod_wrap
def modules_repo(ctx):
    repo = str(ctx.json().get("repo") or "").strip()
    if repo and not repo.startswith("https://"):
        return web.err("仓库地址必须是 https")
    cfg = conf.load()
    m = dict(cfg.get("modules") or {})
    m["repo"] = repo
    conf.update(modules=m)
    return {"repo": repo}


_UI_KIT_PATH = os.path.join(conf.HOME, "web", "plugin-ui.css")
_ui_kit_cache = {"mtime": 0.0, "css": ""}


def _ui_kit():
    """The panel UI kit injected into plugin pages (cached on mtime)."""
    try:
        st = os.stat(_UI_KIT_PATH)
    except OSError:
        return ""
    if st.st_mtime != _ui_kit_cache["mtime"]:
        try:
            with open(_UI_KIT_PATH, "r", encoding="utf-8") as f:
                _ui_kit_cache["css"] = f.read()
            _ui_kit_cache["mtime"] = st.st_mtime
        except OSError:
            return ""
    return _ui_kit_cache["css"]


def _inject_ui_kit(body):
    """Make a plugin page look like the panel.

    The kit carries the colour variables, the base controls and the shared
    class names, and is appended after the plugin's own <style> so it wins
    where both define the same thing. Layout rules are not in the kit, so a
    plugin keeps its own grid and spacing. Anything the kit does not define
    falls back to whatever the plugin shipped.
    """
    css = _ui_kit()
    if not css:
        return body
    tag = "<style id=\"bk-ui-kit\">\n%s\n</style>\n" % css
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        text = body.decode("utf-8", "replace")
    low = text.lower()
    i = low.rfind("</head>")
    if i >= 0:
        text = text[:i] + tag + text[i:]
    else:
        text = tag + text
    return text.encode("utf-8")


@web.route("GET", r"/api/modules/(?P<slug>[A-Za-z0-9_.-]{1,64})/page")
def modules_page(ctx):
    """Serve a module's own UI file; scripts run inside an iframe on this origin."""
    path = modules.page(ctx.params.get("slug", ""))
    if not path:
        return web.err("模块页面不存在", 404)
    try:
        with open(path, "rb") as f:
            body = f.read(4 * 1024 * 1024)
    except OSError as e:
        return web.err("读取失败: %s" % e, 500)
    body = _inject_ui_kit(body)
    return web.Resp(body, ctype="text/html; charset=utf-8", headers={
        "X-Frame-Options": "SAMEORIGIN",
        "Content-Security-Policy":
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'",
    })
