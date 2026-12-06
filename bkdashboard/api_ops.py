"""Operations API: files, cron, logs, fail2ban."""

import os
import re

from . import conf, cronjob, db, fail2ban as f2b, files, logs, web


def _actor():
    return ((conf.load().get("user") or {}).get("name")) or "admin"


# ---------------- files ----------------
@web.route("GET", r"/api/files")
def files_list(ctx):
    return files.listing(ctx.get("path", "/"))


@web.route("GET", r"/api/file")
def file_read(ctx):
    return files.read_text(ctx.get("path"))


@web.route("POST", r"/api/file/save")
def file_save(ctx):
    b = ctx.json()
    if not b.get("path") or "content" not in b:
        return web.err("缺少 path 或 content")
    r = files.save_text(b.get("path"), b.get("content", ""), backup=bool(b.get("backup", True)))
    db.log_event(_actor(), "files", "save %s" % r["path"], {"ip": ctx.ip})
    return r


@web.route("POST", r"/api/file/mkdir")
def file_mkdir(ctx):
    b = ctx.json()
    r = files.mkdir(b.get("path"))
    db.log_event(_actor(), "files", "mkdir %s" % r["path"], {"ip": ctx.ip})
    return r


@web.route("POST", r"/api/file/rename")
def file_rename(ctx):
    b = ctx.json()
    r = files.rename(b.get("path"), b.get("to"))
    db.log_event(_actor(), "files", "rename %s -> %s" % (b.get("path"), r["path"]), {"ip": ctx.ip})
    return r


@web.route("POST", r"/api/file/delete")
def file_delete(ctx):
    b = ctx.json()
    if str(b.get("confirm")) != "1":
        return web.err("需要确认", 400)
    r = files.delete(b.get("path"), recursive=bool(b.get("recursive")))
    db.log_event(_actor(), "files", "delete %s" % r["path"], {"ip": ctx.ip})
    return r


@web.route("POST", r"/api/file/chmod")
def file_chmod(ctx):
    b = ctx.json()
    r = files.chmod(b.get("path"), b.get("mode"))
    db.log_event(_actor(), "files", "chmod %s %s" % (r["path"], r["perm"]), {"ip": ctx.ip})
    return r


@web.route("GET", r"/api/file/download")
def file_download(ctx):
    p = files.real(ctx.get("path"))
    return web.StreamResp(p, os.path.basename(p))


@web.route("POST", r"/api/file/upload")
def file_upload(ctx):
    target = files.upload_target(ctx.get("path", "/"), ctx.get("name", ""))
    n = int(ctx.h.headers.get("Content-Length") or 0)
    if n <= 0:
        return web.err("空文件")
    free = files.disk_free(os.path.dirname(target))
    if n > free:
        return web.err("磁盘空间不足")
    tmp = target + ".part"
    got = 0
    with open(tmp, "wb") as f:
        while got < n:
            chunk = ctx.h.rfile.read(min(65536, n - got))
            if not chunk:
                break
            got += len(chunk)
            f.write(chunk)
    if got != n:
        os.remove(tmp)
        ctx.h.close_connection = True
        return web.err("上传中断", 400)
    ctx.mark_body_done()
    os.replace(tmp, target)
    try:
        os.chmod(target, 0o644)
    except OSError:
        pass
    db.log_event(_actor(), "files", "upload %s (%d bytes)" % (target, got), {"ip": ctx.ip})
    return {"path": target, "size": got}


# ---------------- cron ----------------
@web.route("GET", r"/api/cron")
def cron_get(ctx):
    return cronjob.state()


@web.route("POST", r"/api/cron/save")
def cron_save(ctx):
    b = ctx.json()
    res = cronjob.save_crontab(b.get("text", ""))
    if res.get("ok"):
        db.log_event(_actor(), "cron", "crontab saved", {"ip": ctx.ip})
    return res


# ---------------- logs ----------------
@web.route("GET", r"/api/logs")
def logs_list(ctx):
    return {"rows": logs.list_logs(), "journal": os.path.exists("/usr/bin/journalctl") or os.path.exists("/bin/journalctl")}


@web.route("GET", r"/api/log")
def log_tail(ctx):
    if ctx.get("journal") in ("1", "true"):
        return logs.journal(int(ctx.get("lines", 200) or 200))
    if ctx.get("panel") in ("1", "true"):
        return logs.panel_log(int(ctx.get("lines", 200) or 200))
    return logs.tail(ctx.get("path", ""), int(ctx.get("lines", 200) or 200))


# ---------------- fail2ban ----------------
@web.route("GET", r"/api/f2b/status")
def f2b_status(ctx):
    return f2b.status()


@web.route("POST", r"/api/f2b/install")
def f2b_install(ctx):
    res = f2b.install()
    db.log_event(_actor(), "fail2ban", "install", {"ok": res.get("ok"), "ip": ctx.ip})
    return res


@web.route("GET", r"/api/f2b/diag")
def f2b_diag(ctx):
    jail = ctx.get("jail", "sshd") or "sshd"
    if not re.match(r"^[A-Za-z0-9_.-]{1,64}$", jail):
        return web.err("jail 名称不合法", 400)
    return f2b.diag(jail)


@web.route("POST", r"/api/f2b/unban")
def f2b_unban(ctx):
    b = ctx.json()
    res = f2b.unban(b.get("jail"), b.get("ip"))
    db.log_event(_actor(), "fail2ban", "unban %s %s" % (b.get("jail"), b.get("ip")), {"ip": ctx.ip})
    return res


@web.route("POST", r"/api/f2b/ban")
def f2b_ban(ctx):
    b = ctx.json()
    res = f2b.ban(b.get("jail"), b.get("ip"))
    db.log_event(_actor(), "fail2ban", "ban %s %s" % (b.get("jail"), b.get("ip")), {"ip": ctx.ip})
    return res


@web.route("POST", r"/api/f2b/restart")
def f2b_restart(ctx):
    return f2b.restart()


@web.route("POST", r"/api/f2b/jail/save")
def f2b_jail_save(ctx):
    b = ctx.json()
    try:
        res = f2b.save_jail(b.get("name"), b)
    except ValueError as e:
        return web.err(str(e), 400)
    db.log_event(_actor(), "fail2ban", "edit jail %s %s" % (b.get("name"), res.get("values")),
                 {"ip": ctx.ip})
    return res
