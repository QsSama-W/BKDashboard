"""`bk` command line: numbered menu + bk N shortcuts + scriptable subcommands."""

import getpass
import os
import shutil
import subprocess
import sys
import time

from . import __version__, auth, conf, db, fail2ban as f2b, guard, updater


def _run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return 127, "", str(e)


def svc(action):
    if shutil.which("systemctl") and os.path.exists(conf.UNIT_PATH):
        rc, out, e = _run(["systemctl", action, "bkdashboard"])
        return rc == 0, out or e
    if shutil.which("rc-service"):
        rc, out, e = _run(["rc-service", "bkdashboard", action])
        return rc == 0, out or e
    return False, "未找到服务管理器，可手动运行： python3 %s/bkdashboard/main.py serve" % conf.HOME


def svc_state():
    if shutil.which("systemctl") and os.path.exists(conf.UNIT_PATH):
        rc, out, _ = _run(["systemctl", "is-active", "bkdashboard"], timeout=10)
        return out or "unknown"
    return "manual"


def svc_pid():
    if shutil.which("systemctl"):
        rc, out, _ = _run(["systemctl", "show", "-p", "MainPID", "--value", "bkdashboard"], timeout=10)
        if out.isdigit() and int(out) > 1:
            return int(out)
    return 0


def panel_rss(pid):
    try:
        with open("/proc/%d/status" % pid) as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def _ask(prompt, default=""):
    """input() that never raises: EOF or Ctrl-C just returns the default."""
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return default


def _askpw(prompt):
    """getpass() that never raises either (a non-tty stdin makes getpass noisy)."""
    try:
        return getpass.getpass(prompt)
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


def _pause():
    """Hold the screen after a command so its output is not wiped by the menu."""
    _ask("按回车继续…")


def local_ip():
    """The address this box uses to reach the internet.

    On a NAT'd cloud instance that is the private address, not the public one -
    the public IP never appears on an interface. Use public_host() for display.
    """
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def iface_addrs():
    """Every non-loopback address on the box, from `ip` when available."""
    import re
    out = []
    try:
        p = subprocess.run(["ip", "-o", "addr", "show"], capture_output=True,
                           text=True, timeout=5)
        for line in (p.stdout or "").splitlines():
            m = re.search(r"\s(inet6?)\s+([^/\s]+)", line)
            if not m:
                continue
            fam, addr = m.group(1), m.group(2)
            if addr.startswith("127.") or addr == "::1":
                continue
            if fam == "inet6" and addr.lower().startswith("fe80"):
                continue                      # link local is not reachable
            out.append((fam, addr))
    except Exception:
        pass
    if not out:
        try:
            import socket
            for fam, _, _, _, sa in socket.getaddrinfo(socket.gethostname(), None):
                addr = sa[0]
                low = addr.lower()
                if addr.startswith("127.") or low in ("::1", "::"):
                    continue
                if low.startswith("fe80"):      # link local: not reachable from outside
                    continue
                out.append(("inet6" if ":" in addr else "inet", addr))
        except Exception:
            pass
    seen, res = set(), []
    for fam, addr in out:
        if addr not in seen:
            seen.add(addr)
            res.append((fam, addr))
    return res


def public_host():
    return (conf.load().get("public_host") or "").strip()


def _fmt(host, port, entry):
    host = str(host).strip()
    if host.startswith("http://") or host.startswith("https://"):
        # a full origin already carries its own scheme and (if non standard) port
        return "%s/%s/" % (host.rstrip("/"), entry)
    if ":" in host and not host.startswith("["):
        host = "[%s]" % host            # bare IPv6 needs brackets in a URL
    return "http://%s:%d/%s/" % (host, port, entry)


def all_urls(entry=None, port=None):
    """[(label, url)] - what the operator can actually type in a browser."""
    cfg = conf.load()
    port = int(port or cfg.get("port") or 0)
    ent = (entry or cfg.get("entry") or "").strip("/")
    rows = []
    pub = public_host()
    if pub:
        rows.append(("公网", _fmt(pub, port, ent)))
    lan = local_ip()
    if lan and lan != "127.0.0.1":
        rows.append(("内网", _fmt(lan, port, ent)))
    known = {r[1] for r in rows}
    for fam, addr in iface_addrs():
        u = _fmt(addr, port, ent)
        if u not in known:
            known.add(u)
            rows.append(("IPv6" if fam == "inet6" else "其它", u))
    if not rows:
        rows.append(("本机", _fmt("127.0.0.1", port, ent)))
    return rows


def url(entry=None, port=None):
    """The single best address: the configured public one, else the private."""
    rows = all_urls(entry, port)
    return rows[0][1]


# ---------------- commands ----------------
def cmd_status(args=None):
    cfg = conf.load()
    st = svc_state()
    pid = svc_pid()
    rss = panel_rss(pid)
    print("BKDashboard %s" % __version__)
    print("  状态    : %s%s" % (st, ("  pid=%d  RSS=%.1fMB" % (pid, rss / 1048576.0)) if pid else ""))
    for label, u in all_urls():
        print("  %-6s  : %s" % (label, u))
    print("  端口    : %s" % cfg.get("port"))
    print("  安全入口: /%s/" % cfg.get("entry"))
    print("  会话超时: %s 秒" % cfg.get("session_timeout"))
    print("  安装目录: %s" % conf.HOME)
    print("  数据目录: %s" % conf.DATA_DIR)
    print("  fail2ban: %s" % f2b.service_state())
    print("  版本    : %s（可 bk update 检查远端）" % __version__)


def cmd_start(args=None):
    ok, msg = svc("start")
    if ok:
        print("已启动 " + url())
    else:
        print(msg)


def cmd_stop(args=None):
    ok, msg = svc("stop")
    print("已停止" if ok else msg)


def cmd_restart(args=None):
    ok, msg = svc("restart")
    print("已重启 " + url() if ok else msg)


def cmd_url(args=None):
    rows = all_urls()
    pub = public_host()
    print("  面板地址（浏览器打开）：")
    for label, u in rows:
        print("    %-4s %s" % (label, u))
    if not pub:
        print("  提示：上面是网卡上的地址。云主机的公网 IP 通常是 NAT 映射，不在网卡上，")
        print("        用 `bk url <公网IP或域名>` 设置后这里会显示公网地址。")
    return 0


def cmd_set_url(args=None):
    """bk url [host]  - without an argument just list; with one, remember it."""
    host = " ".join(args or []).strip()
    if not host:
        return cmd_url()
    if host in ("-", "clear", "none"):
        conf.update(public_host="")
        print("已清除公网地址设置")
        return 0
    if " " in host or "/" in host.split("//")[-1]:
        print("地址不要带路径或空格，例如：bk url 203.0.113.5  或  bk url panel.example.com")
        return 1
    conf.update(public_host=host)
    print("公网地址已设置为 %s" % host)
    for label, u in all_urls():
        print("    %-4s %s" % (label, u))
    return 0


def cmd_passwd(args=None):
    print("修改面板登录密码（至少 8 位）")
    for _ in range(3):
        p1 = _askpw("新密码: ")
        if len(p1) < 8:
            print("太短，至少 8 位")
            continue
        p2 = _askpw("再输入一次: ")
        if p1 != p2:
            print("两次输入不一致")
            continue
        auth.set_password(p1)
        print("密码已更新，所有已登录会话已失效。")
        return
    print("已放弃")


def cmd_user(args=None):
    cfg = conf.load()
    cur = (cfg.get("user") or {}).get("name") or "admin"
    arg = args[0] if args else _ask("新用户名 [当前 %s]: " % cur)
    if not arg:
        print("未修改")
        return
    if not arg.replace("_", "").replace("-", "").replace(".", "").isalnum() or not (3 <= len(arg) <= 32):
        print("用户名需为 3-32 位字母、数字、下划线、点或短横线")
        return
    auth.set_username(arg)
    print("用户名已改为 %s（所有会话已失效，请重新登录）" % arg)


def cmd_port(args=None):
    cfg = conf.load()
    arg = args[0] if args else ""
    if not arg:
        arg = _ask("新端口 [当前 %s]: " % cfg.get("port"))
    if not arg:
        print("未修改")
        return
    try:
        port = int(arg)
        assert 1 <= port <= 65535
    except Exception:
        print("端口不合法")
        return
    if port != cfg.get("port") and conf.port_in_use(port):
        print("端口 %d 已被占用" % port)
        return
    cfg["port"] = port
    conf.save(cfg)
    svc("restart")
    print("新地址：" + url())


def cmd_entry(args=None):
    cfg = conf.load()
    arg = args[0].strip("/") if args else ""
    if not arg and not args:
        v = _ask("新安全入口（留空随机生成）: ")
        arg = v.strip("/")
    if arg and not all(c.isalnum() or c in "-_" for c in arg):
        print("仅支持字母数字 - _")
        return
    new = auth.rotate_entry(arg or None)
    print("安全入口已改为 /%s/（旧入口立即失效，需重新登录）" % new)
    print("新地址：" + url(new))


def cmd_update(args=None):
    feed = None
    if "--feed" in args:
        i = args.index("--feed")
        if i + 1 < len(args):
            feed = args[i + 1]
    info = updater.check(feed)
    if not info.get("ok"):
        print("检查失败：" + info.get("error", ""))
        return
    print("当前版本 %s / 远端 %s" % (info["current"], info.get("latest")))
    if info.get("notes"):
        print("更新说明：" + str(info["notes"])[:400])
    if not info.get("update_available"):
        print("已是最新版本")
        return
    terms = updater.active_terminals()
    if terms:
        print("⚠ 面板上有 %d 个 Web 终端会话，更新重启后会被断开（里面正在跑的命令会被终止）。" % len(terms))
    print("  · 本菜单不会被打断，但更新后需退出重新进入才用上新代码")
    print("  · data/ 与 modules/ 不受影响")
    if _ask("确认更新（数据保留）？[y/N] ").lower() not in ("y", "yes"):
        print("已取消")
        return
    res = updater.run(feed=feed, async_restart=False)
    if not res.get("ok"):
        print("更新失败：" + res.get("error", ""))
        return
    print("更新到 %s 完成，正在重启服务（Web 终端会话已断开）…" % res.get("version"))
    ok, msg = svc("restart")
    print("服务已重启" if ok else msg)
    print("备份目录：" + res.get("backup", ""))
    time.sleep(2)
    on_disk = ""
    try:
        with open(os.path.join(conf.HOME, "VERSION"), "r", encoding="utf-8") as f:
            on_disk = f.read().strip()
    except OSError:
        pass
    print("磁盘上的版本：%s" % (on_disk or "未知"))
    if on_disk and on_disk != __version__:
        print("⚠ 当前进程仍是 %s。执行 `bk restart` 或 `systemctl restart bkdashboard` 后才是新版本。"
              % __version__)
    else:
        print("当前进程版本：%s" % __version__)
    print()
    print("⚠ 这个菜单仍在运行更新前的代码。按 0 退出后重新执行 bk 即可使用新版本。")
    print("  （不退出也能继续操作，但版本号和新增功能要重新进入才生效）")


def cmd_info(args=None):
    cfg = conf.load()
    print("BKDashboard %s" % __version__)
    print("home      : %s" % conf.HOME)
    print("data      : %s" % conf.DATA_DIR)
    print("config    : %s" % conf.CONFIG_PATH)
    print("database  : %s" % conf.DB_PATH)
    print("modules   : %s" % conf.MODULE_DIR)
    print("feed      : %s" % (cfg.get("update") or {}).get("feed"))
    print("public    : %s" % (public_host() or "未设置（显示网卡地址）"))
    print("installed : %s" % time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(cfg.get("installed_at") or 0)))
    hits = guard.find()
    print("其它面板  : %s" % ("; ".join(h["name"] for h in hits) if hits else "未检测到"))


def cmd_geo(args=None):
    """bk geo [status|clear|on|off|allow REGION...|deny REGION...|db]"""
    from . import geo
    args = list(args or [])
    sub = args[0] if args else "status"
    rest = args[1:]

    def show():
        r = geo.rule()
        st = geo.db_status()
        print("BKDashboard %s  地区访问限制" % __version__)
        print("  状态    : %s" % ("已启用" if r["enabled"] else "未启用"))
        print("  模式    : %s" % ("只允许列表内地区" if r["mode"] == "allow" else "禁止列表内地区"))
        print("  地区    : %s" % (", ".join(r["regions"]) or "（空）"))
        print("  白名单IP: %s" % (", ".join(r["allow_ips"]) or "（空）"))
        print("  内网放行: %s" % ("是" if r["bypass_private"] else "否"))
        for k in ("v4", "v6"):
            d = st.get(k) or {}
            print("  IP库 %s : %s" % (k, ("%.1f MB" % (d.get("size", 0) / 1048576.0)) if d.get("installed") else "未安装"))
        p = geo.pending()
        if p:
            print("  待确认  : %d 秒后自动回滚" % p["left"])

    if sub in ("status", "show", "list"):
        show()
        return
    if sub == "clear":
        geo.clear()
        print("地区访问限制已清除（已关闭）")
        return
    if sub in ("on", "off"):
        r = geo.rule()
        r["enabled"] = (sub == "on")
        geo.apply(r, confirm_now=True)
        print("地区访问限制已%s" % ("启用" if r["enabled"] else "关闭"))
        show()
        return
    if sub in ("allow", "deny"):
        if not rest:
            print("请给出地区，例如： bk geo %s 中国 中国|某省" % sub)
            return
        r = geo.rule()
        r["mode"] = "allow" if sub == "allow" else "deny"
        r["regions"] = sorted({geo.normalise_region(x) for x in rest if geo.normalise_region(x)})
        if not r["regions"]:
            print("没有有效的地区")
            return
        r["enabled"] = True
        geo.apply(r, confirm_now=True)
        print("已设置为%s：%s" % ("只允许" if sub == "allow" else "禁止", ", ".join(r["regions"])))
        print("如被锁在外面，用 SSH 执行： bk geo clear")
        show()
        return
    if sub == "db":
        print("正在下载 IP 归属地库（v4 约 11 MB，v6 约 37 MB）…")
        rep = geo.update_db()
        for k, v in rep.items():
            print("  %s: %s" % (k, ("完成 %.1f MB" % (v["size"] / 1048576.0)) if v.get("ok") else "失败：%s" % v.get("error")))
        return
    print("未知子命令：%s" % sub)
    print("用法: bk geo [status|clear|on|off|allow REGION...|deny REGION...|db]")


def _ssh_client_ip():
    sc = (os.environ.get("SSH_CONNECTION") or "").strip()
    return sc.split()[0] if sc else ""


def _spawn_fw_guard(token):
    if not token:
        return False
    code = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
    try:
        subprocess.Popen([sys.executable, code, "fw-guard", token],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return True
    except Exception:
        return False


def cmd_fw(args=None):
    """bk fw [status|on|off|confirm|allow PORT...|deny IP...]"""
    from . import firewall
    args = list(args or [])
    sub = args[0] if args else "status"
    rest = args[1:]

    if sub in ("status", "show"):
        st = firewall.status(_ssh_client_ip())
        print("BKDashboard %s  防火墙接管（%s）" % (__version__,
              "iptables" if st["supported"] else (st["reason"] or "不可用")))
        print("  状态    : %s" % ("接管中" if st["enabled"] else "未接管"))
        print("  面板端口: %s" % (st["panel_port"] or "-"))
        print("  SSH 端口: %s" % (", ".join(str(x) for x in st["ssh_ports"]) or "-"))
        print("  放行端口: %s" % (", ".join(str(x) for x in st["allow_ports"]) or "（空）"))
        print("  封禁 IP : %s" % (", ".join(st["deny_ips"]) or "（空）"))
        for k in ("v4", "v6"):
            if k in st["rules"]:
                print("  %s 规则 : %d 条，INPUT %s" % (k, len(st["rules"][k]),
                                                   "已挂载" if st["jump"].get(k) == 0 else "未挂载"))
        if st["pending"]:
            print("  验证中  : %d 秒后如未确认将自动解除" % st["pending"]["left"])
        if st["last"].get("reason") == "panel_start":
            print("  注意    : 面板重启已自动解除上次接管，重新启用请执行 bk fw on")
        for w in st["warnings"]:
            print("  ! %s" % w)
        print("  自救    : bk fw off（只删本面板的规则链，不动系统默认策略）")
        return

    if sub in ("off", "revert", "stop"):
        r = firewall.disable("cli")
        print(r["message"])
        return

    if sub == "on":
        st = firewall.read_state()
        r = firewall.apply(allow_ports=st["allow_ports"], deny_ips=st["deny_ips"],
                           operator_ip=_ssh_client_ip(), source="cli")
        if not r.get("ok"):
            print("接管失败：%s" % r.get("error"))
            return
        p = r.get("pending") or {}
        _spawn_fw_guard(p.get("id") or "")
        print("接管已生效。面板端口与 SSH 端口已放行，其他端口默认拒绝。")
        print("%d 秒内执行  bk fw confirm  保留；否则自动解除。" % firewall.CLI_WINDOW)
        print("立即解除： bk fw off")
        return

    if sub == "confirm":
        r = firewall.confirm("cli")
        print(r.get("message"))
        return

    if sub in ("allow", "port", "deny"):
        if not rest:
            print("用法: bk fw allow 80 443    bk fw deny 1.2.3.4")
            return
        st = firewall.read_state()
        if sub == "deny":
            r = firewall.save_lists(allow_ports=st["allow_ports"], deny_ips=rest,
                                    operator_ip=_ssh_client_ip())
        else:
            r = firewall.save_lists(allow_ports=rest, deny_ips=st["deny_ips"],
                                    operator_ip=_ssh_client_ip())
        if not r.get("ok"):
            print("保存失败：%s" % r.get("error"))
            return
        print("已保存。%s" % ("接管中：重新启用一次（bk fw on）后生效。"
                              if st["enabled"] else "下次接管时生效。"))
        return

    print("未知子命令：%s" % sub)
    print("用法: bk fw [status|on|off|confirm|allow PORT...|deny IP...]")


def cmd_logs(args=None):
    n = args[0] if args else "80"
    if shutil.which("journalctl"):
        rc, out, e = _run(["journalctl", "-u", "bkdashboard", "-n", n, "--no-pager", "-o", "short-iso"], 20)
        print(out or e)
    else:
        p = os.path.join(conf.LOG_DIR, "error.log")
        if os.path.exists(p):
            rc, out, e = _run(["tail", "-n", n, p], 10)
            print(out or e)
        else:
            print("无日志")


def cmd_uninstall(args=None):
    args = list(args or [])
    keep_data = "--keep-data" in args
    print("即将卸载 BKDashboard（安装目录：%s）" % conf.HOME)
    if keep_data:
        print("保留数据：账号、规则、IP 库、插件、历史记录都留在 %s" % conf.DATA_DIR)
        print("会删除：面板服务、代码、bk 命令")
    else:
        print("⚠ 将删除全部内容（服务、代码、bk 命令、数据、插件、IP 库），不可恢复")
        print("  想保留数据请改用： bk uninstall --keep-data")
    if _ask("输入 yes 继续: ") != "yes":
        print("已取消")
        return
    from . import cleanup
    svc("stop")
    cleanup.purge_service()
    if keep_data:
        cleanup.purge_home(keep_data=True)
        print("服务与代码已移除，数据保留在 %s" % conf.DATA_DIR)
        print("想彻底删除： rm -rf %s" % conf.HOME)
    else:
        cleanup.purge_home(keep_data=False)
        print("已全部删除（含数据、插件、IP 库）")


def cmd_help(args=None):
    print("""BKDashboard %s

用法: bk [命令]

  status              运行状态、地址、端口、内存占用
  start|stop|restart  服务控制
  url                 打印访问地址
  passwd              修改登录密码
  user [NAME]         修改登录用户名
  port [N]            修改面板端口
  entry [X]           修改安全入口（留空随机）
  fw                  防火墙接管：status|on|off|confirm|allow|deny（防锁死）
  update [--feed URL] 检查并更新（保留数据）
  logs [N]            查看服务日志
  info                路径与安装信息
  uninstall [--keep-data]  卸载（默认连数据一起删）
  geo [status|clear|on|off|allow 地区...|deny 地区...|db]   地区访问限制
  menu                交互菜单（无参数时默认进入）

也可以直接用编号快速执行：bk 1、bk 2 …（编号见菜单）。
每个命令执行前自动清屏。
""" % __version__)


MENU = [
    ("查看运行状态", cmd_status),
    ("启动面板", cmd_start),
    ("停止面板", cmd_stop),
    ("重启面板", cmd_restart),
    ("显示/设置访问地址", cmd_set_url),
    ("修改登录密码", cmd_passwd),
    ("修改用户名", cmd_user),
    ("修改面板端口", cmd_port),
    ("修改安全入口", cmd_entry),
    ("检查并更新版本", cmd_update),
    ("查看服务日志", cmd_logs),
    ("安装信息", cmd_info),
    ("地区访问限制（查看/设置）", cmd_geo, ["status"]),
    ("清除地区访问限制", cmd_geo, ["clear"]),
    ("防火墙接管（状态/启用）", cmd_fw, ["status"]),
    ("解除防火墙接管（自救）", cmd_fw, ["off"]),
    ("卸载", cmd_uninstall),
]


def _clear():
    """Wipe the screen before a command runs, so the previous output does not
    sit on top of the new one (only when a human is watching)."""
    if sys.stdout.isatty():
        try:
            os.system("clear")
        except Exception:
            pass


def run_menu_item(n, rest=None):
    """Run the n-th menu entry (1-based). An entry may carry preset arguments."""
    if not (1 <= n <= len(MENU)):
        return False
    item = MENU[n - 1]
    _clear()
    item[1](list(item[2]) + list(rest or []) if len(item) > 2 else (rest or []))
    return True


def menu():
    while True:
        _clear()
        print("BKDashboard %s   %s" % (__version__, url()))
        for i, item in enumerate(MENU, 1):
            print("  %2d) %s" % (i, item[0]))
        print("   0) 退出")
        print()
        choice = _ask("请选择编号（可直接输入 bk 编号 快速执行）: ")
        if choice in ("0", "q", ""):
            return
        if choice.isdigit():
            # every entry pauses afterwards: without it the next loop iteration
            # clears the screen and the command's output is gone before it can
            # be read - which is what made most entries look like they did
            # nothing at all
            if not run_menu_item(int(choice)):
                print("无效编号")
            _pause()
            continue
        print("无效选择")
        _pause()


def main(argv):
    cmd = argv[0] if argv else "menu"
    rest = argv[1:]
    table = {
        "status": cmd_status, "start": cmd_start, "stop": cmd_stop, "restart": cmd_restart,
        "url": cmd_set_url, "passwd": cmd_passwd, "user": cmd_user, "port": cmd_port, "entry": cmd_entry,
        "update": cmd_update, "logs": cmd_logs, "info": cmd_info,
        "uninstall": cmd_uninstall, "geo": cmd_geo, "fw": cmd_fw,
        "help": cmd_help, "-h": cmd_help, "--help": cmd_help,
    }
    db.migrate()
    if cmd in ("menu", ""):
        menu()
        return
    if cmd.isdigit():
        # bk 1 / bk 2 …: jump straight to that menu entry
        if not run_menu_item(int(cmd), rest):
            print("无效编号，请用 bk 查看列表")
            sys.exit(2)
        return
    fn = table.get(cmd)
    if not fn:
        cmd_help()
        return
    _clear()
    fn(rest)
