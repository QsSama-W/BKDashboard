"""Entry point: python3 main.py [serve|init|...]; `bk` is a thin wrapper."""

import os
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bkdashboard import __version__, auth, conf, db, geo, guard, modules, sysinfo, web  # noqa: E402


def banner(port, entry, password=None, user="admin", extra=""):
    # main.py is run as a script, so a relative import has no parent package
    from bkdashboard import cli
    lines = [
        "",
        "=" * 62,
        " BKDashboard %s  安装完成" % __version__,
        "-" * 62,
    ]
    for label, u in cli.all_urls(entry, port):
        lines.append(" 面板地址 : %s  (%s)" % (u, label))
    lines.append(" 用户名   : %s" % user)
    if password:
        lines.append(" 初始密码 : %s" % password)
        lines.append(" ⚠ 密码仅显示这一次，请立即保存；登录后可改，")
        lines.append("   忘记密码在终端执行： bk passwd")
    lines += [
        "-" * 62,
        " 终端菜单 : bk        查看状态/改端口/改入口/更新/卸载",
        " 服务管理 : systemctl {status|restart|stop} bkdashboard",
        " 公网地址 : bk url <公网IP或域名>   云主机的公网 IP 通常不在网卡上",
    ]
    if extra:
        lines += [" " + extra]
    lines.append("=" * 62)
    out = "\n".join(lines)
    print(out, flush=True)


def init(force=False, port=None, entry=None, password=None, quiet=False):
    conf.ensure_dirs()
    db.migrate()
    cfg = conf.load(force=True)
    initialized = bool((cfg.get("user") or {}).get("hash")) and bool(cfg.get("entry"))
    if initialized and not force:
        if not quiet:
            print("  已初始化：本次未重置密码（重置请执行 bk passwd）", flush=True)
        return cfg
    hits = guard.find()
    if hits and not os.environ.get("BKDASHBOARD_ALLOW_ANY"):
        print("\n检测到本机已安装其他面板，已中止安装：", flush=True)
        for h in hits:
            print("  - %s：%s" % (h["name"], "; ".join(h["reasons"])), flush=True)
        print("\n如确认要继续（不建议），设置 BKDASHBOARD_ALLOW_ANY=1 后重试。", flush=True)
        sys.exit(3)
    port = int(port or 0) or conf.random_port()
    entry = entry or conf.random_entry()
    pw = password or conf.random_password()
    cfg["port"] = int(port)
    cfg["entry"] = entry.strip("/")
    cfg["installed_at"] = int(time.time())
    cfg["installed_version"] = __version__
    conf.save(cfg)
    auth.init_user("admin", pw)
    # The installer has a lot left to print (service, health check),
    # so the password is parked in a 0600 file and shown by `main.py banner`
    # as the very last step. If the install is interrupted the file is still
    # there to read.
    if not quiet:
        print("  已生成登录密码，安装结束后显示", flush=True)
    return cfg


def show_banner(password=None):
    """Final install summary. The password is handed in by the installer (it
    generated it), so nothing about it ever touches the disk."""
    cfg = conf.load()
    user = (cfg.get("user") or {}).get("name") or "admin"
    if password:
        banner(cfg.get("port"), cfg.get("entry"), password, user)
    else:
        banner(cfg.get("port"), cfg.get("entry"), None, user,
               "本次未重置密码；忘记密码请执行 bk passwd")


# ---------------- public address probing ----------------
PROBES_V4 = ("https://ip.3322.net", "https://api.ipify.org", "https://ifconfig.me/ip")
PROBES_V6 = ("https://v6.ident.me", "https://api64.ipify.org")


def _probe(urls, family):
    import ipaddress
    import urllib.request
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "BKDashboard"})
            with urllib.request.urlopen(req, timeout=4) as r:
                text = r.read(64).decode("utf-8", "replace").strip()
        except Exception:
            continue
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            continue
        if addr.version == family and not addr.is_private and not addr.is_loopback:
            return str(addr)
    return ""


def detect_public(timeout_note=True):
    """Ask a couple of public echo services what this box looks like from the
    internet. Only a bare GET is sent - no host data. Sets public_host when a
    v4 address comes back; a v6 answer is reported but not stored, because the
    panel already listens on v6 and shows that address on its own."""
    v4 = _probe(PROBES_V4, 4)
    v6 = _probe(PROBES_V6, 6)
    if v4:
        conf.update(public_host=v4)
    return {"v4": v4, "v6": v6, "public_host": (conf.load().get("public_host") or "")}


def serve():
    conf.ensure_dirs()
    db.migrate()
    cfg = conf.load(force=True)
    from bkdashboard import proctitle
    title_state = proctitle.apply("BKDashboard")
    tz = (cfg.get("timezone") or "").strip()
    if tz and hasattr(time, "tzset"):
        try:
            os.environ["TZ"] = tz
            time.tzset()
        except Exception:
            pass
    if not (cfg.get("user") or {}).get("hash") or not cfg.get("entry"):
        print("面板未初始化，请先执行： bk init", flush=True)
        sys.exit(2)
    from bkdashboard import api_admin, api_fw, api_geo, api_ops, api_system  # noqa: F401  (registers API routes)
    modules.load_all()
    try:
        from bkdashboard import fail2ban as _f2b
        if _f2b.installed():
            _f2b.ensure_ssh_jail()   # f2b guards SSH - the panel's only defense
    except Exception:
        pass
    try:
        geo.resume()          # keep an unconfirmed region rule's countdown alive
    except Exception:
        pass
    try:
        from bkdashboard import firewall
        # Fail-open on every start: a takeover confirmed before a restart is
        # removed here, so a stale rule can never outlive the panel that made it.
        firewall.on_start()
        firewall.start_watchdog()
    except Exception as e:
        web.write_error_log("firewall init failed: %s" % e)
    sysinfo.SYS.start()
    web.write_error_log("proc-title %s" % title_state)
    web.serve(cfg.get("bind") or "0.0.0.0", int(cfg.get("port")))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "serve"
    if cmd == "serve":
        serve()
        return
    from bkdashboard import cli
    if cmd == "init":
        rest = argv[1:]
        init(force="--force" in rest,
             port=_arg(rest, "--port"),
             entry=_arg(rest, "--entry"),
             password=_arg(rest, "--password"))
        return
    if cmd == "banner":
        show_banner(password=_arg(argv[1:], "--password"))
        return
    if cmd == "detect-public":
        r = detect_public()
        print("v4=%s v6=%s public_host=%s" % (r["v4"] or "-", r["v6"] or "-", r["public_host"] or "-"))
        return
    if cmd == "fw-guard":
        # detached safety process started by `bk fw on`
        from bkdashboard import firewall
        firewall.cli_guard(argv[1] if len(argv) > 1 else "")
        return
    cli.main(argv)


def _arg(args, name):
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    return None


if __name__ == "__main__":
    main()
