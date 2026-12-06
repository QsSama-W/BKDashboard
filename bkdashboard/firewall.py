"""Firewall: ufw / firewalld management, 1Panel-style. One switch, port rules.

How the open-source panels do it (1Panel / BT / Hestia):

* Debian/Ubuntu -> ufw, RHEL -> firewalld. The native whitelist firewall is
  the engine; the panel only operates its switch and its rules.
* Switch ON  = whitelist mode (ufw: default deny incoming) - ports without
  an allow rule are unreachable. Switch OFF = everything open.
* Before the switch is turned on, the panel port and every SSH port are
  allowed and verified first - the one thing that must never go wrong.
* No INPUT policy flips, no owned chains: nothing here can lock anyone out
  that `ufw disable` / `systemctl stop firewalld` cannot undo instantly.

Legacy leftovers of the old BKD_IN chain model are removed on start-up.
"""

import os
import re
import shutil
import subprocess

from . import conf

PANEL_COMMENT = "bkdashboard"
LEGACY_CHAIN = "BKD_IN"

CLOUD_HINTS = {
    "Alibaba Cloud": "阿里云：控制台 → 云服务器 ECS → 安全组 → 入方向 → 添加 TCP 端口",
    "Tencent Cloud": "腾讯云：控制台 → 轻量/CVM → 防火墙 → 添加规则 → TCP 端口",
    "Amazon EC2": "AWS：EC2 → Security Groups → Inbound rules → 添加 TCP 端口（含 IPv6 ::/0）",
    "Google": "GCP：VPC 网络 → 防火墙 → 创建规则 → 入站 TCP 端口",
    "Microsoft Corporation": "Azure：网络安全组 → 入站安全规则 → TCP 端口",
    "Huawei": "华为云：控制台 → 安全组 → 入方向规则 → TCP 端口",
    "OracleCloud": "Oracle Cloud：VCN → Security Lists → Ingress → TCP 端口",
}


def sh(cmd, timeout=20, stdin=None):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=stdin)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return 127, "", str(e)


def _has(cmd):
    return shutil.which(cmd) is not None


def cloud_vendor():
    for p in ("/sys/class/dmi/id/sys_vendor", "/sys/class/dmi/id/product_name",
              "/sys/class/dmi/id/bios_vendor"):
        try:
            with open(p, "r", errors="replace") as f:
                txt = f.read()
        except OSError:
            continue
        for k, hint in CLOUD_HINTS.items():
            if k.lower() in txt.lower():
                return {"vendor": k, "hint": hint}
    return {"vendor": "", "hint": ""}


def cleanup_legacy():
    """Remove everything the old chain / plain-rule model left behind."""
    logs = []
    for cmd in ("iptables", "ip6tables"):
        if sh([cmd, "-S", "INPUT"])[0] != 0:
            continue
        while sh([cmd, "-D", "INPUT", "-j", LEGACY_CHAIN], timeout=10)[0] == 0:
            logs.append("%s 移除 %s 跳转" % (cmd, LEGACY_CHAIN))
        sh([cmd, "-F", LEGACY_CHAIN], timeout=10)
        sh([cmd, "-X", LEGACY_CHAIN], timeout=10)
        # plain bkdashboard ACCEPT rules would bypass ufw's deny list
        rc, out, _ = sh([cmd, "-S", "INPUT"], timeout=15)
        for line in (out or "").splitlines():
            if line.startswith("-A INPUT") and PANEL_COMMENT in line:
                if sh([cmd, "-D"] + line[3:].split(), timeout=10)[0] == 0:
                    logs.append("%s 移除旧放行规则" % cmd)
        if sh([cmd, "-P", "INPUT", "ACCEPT"], timeout=10)[0] == 0:
            logs.append("%s INPUT 策略 ACCEPT" % cmd)
    for name in ("fw.json", "takeover.json"):
        try:
            os.remove(os.path.join(conf.DATA_DIR, name))
            logs.append("删除 %s" % name)
        except OSError:
            pass
    return {"ok": True, "message": "; ".join(logs) or "无残留"}


class Firewall:
    """Operates the ufw / firewalld switch and its rules."""

    def __init__(self):
        self.backend = self._detect()

    def _detect(self):
        if _has("ufw"):
            return "ufw"
        if _has("firewall-cmd"):
            return "firewalld"
        if _has("iptables"):
            return "iptables"
        return "none"

    def refresh(self):
        self.backend = self._detect()
        return self.backend

    # ---------------- state / list ----------------
    def state(self):
        self.refresh()
        b = self.backend
        if b == "ufw":
            rc, out, _ = sh(["ufw", "status", "verbose"], timeout=15)
            enabled = "Status: active" in (out or "")
            m = re.search(r"Default:\s*(\w+)\s*\(incoming\)", out or "")
            policy = ("默认 %s（入站）" % m.group(1)) if m else ""
            detail = "ufw " + ("运行中" if enabled else "未启用")
        elif b == "firewalld":
            enabled = sh(["firewall-cmd", "--state"])[0] == 0
            detail = "firewalld " + ("运行中" if enabled else "未启用")
            policy = "zone 规则决定放行" if enabled else ""
        elif b == "iptables":
            enabled = True
            detail = "裸 iptables（无开关，仅规则）"
            policy = "默认放行"
        else:
            enabled = False
            detail = "未检测到 ufw / firewalld / iptables"
            policy = ""
        return {"backend": b, "enabled": enabled, "detail": detail, "policy": policy,
                "permissive": not enabled, "cloud": cloud_vendor(),
                "panel_open_expected": True}

    def list_rules(self):
        b = self.backend
        rows = []
        if b == "ufw":
            rc, out, _ = sh(["ufw", "status"], timeout=15)
            for line in (out or "").splitlines():
                s = line.strip()
                v6 = "(v6)" in s
                m = re.match(r"^(\d+)(?:/(\w+))?(?:\s+\(v6\))?\s+"
                             r"(ALLOW|DENY|LIMIT|REJECT)(?:\s+(?:IN|OUT))?\s+(.*)$", s)
                if m:
                    port, proto, act, src = m.groups()
                    rows.append({"port": int(port), "proto": proto or "any", "action": act.lower(),
                                 "from": src.replace("(v6)", "").strip() or "any", "v6": v6,
                                 "backend": "ufw", "raw": s})
                    continue
                m = re.match(r"^\S+(?:\s+\(v6\))?\s+"
                             r"(ALLOW|DENY|LIMIT|REJECT)(?:\s+(?:IN|OUT))?\s+(.*)$", s)
                if m and not s.split()[0][0].isdigit():
                    act, src = m.groups()
                    rows.append({"port": 0, "proto": "any", "action": act.lower(),
                                 "from": src.replace("(v6)", "").strip() or "any", "v6": v6,
                                 "backend": "ufw", "raw": s})
        elif b == "firewalld":
            for item in (sh(["firewall-cmd", "--list-ports"])[1] or "").split():
                port, _, proto = item.partition("/")
                if port.isdigit():
                    rows.append({"port": int(port), "proto": proto or "tcp", "action": "allow",
                                 "from": "any", "v6": True, "backend": "firewalld", "raw": item})
            for line in (sh(["firewall-cmd", "--list-rich-rules"])[1] or "").splitlines():
                rows.append({"port": 0, "proto": "-", "action": "rich", "from": "any",
                             "v6": True, "backend": "firewalld", "raw": line})
        else:
            for cmd in ("iptables", "ip6tables"):
                rc, out, _ = sh([cmd, "-S", "INPUT"], timeout=15)
                for line in (out or "").splitlines():
                    if not line.startswith("-A"):
                        continue
                    m = re.search(r"--dport\s+(\d+)", line)
                    if not m:
                        continue
                    proto = re.search(r"-p\s+(\w+)", line)
                    act = "allow" if "-j ACCEPT" in line else ("deny" if "-j DROP" in line else "other")
                    rows.append({"port": int(m.group(1)), "proto": (proto.group(1) if proto else "all"),
                                 "action": act, "from": "any", "v6": cmd == "ip6tables",
                                 "backend": cmd, "raw": line})
        return {"backend": b, "rules": rows}

    # ---------------- rules ----------------
    def open_port(self, port, proto="tcp", source="any", comment=PANEL_COMMENT):
        return self.add_rule(port, proto, source=source, action="allow")

    def add_rule(self, port, proto="tcp", source="any", action="allow"):
        port = int(port)
        proto = (proto or "tcp").lower()
        action = (action or "allow").lower()
        if action not in ("allow", "deny"):
            raise ValueError("策略仅支持 allow/deny")
        if proto in ("both", "all", "tcp+udp", "any"):
            msgs, ok = [], True
            for p in ("tcp", "udp"):
                r = self.add_rule(port, p, source, action)
                ok = ok and r.get("ok")
                msgs.append(r.get("message", ""))
            return {"ok": ok, "message": " | ".join(m for m in msgs if m)}
        if proto not in ("tcp", "udp"):
            raise ValueError("协议仅支持 tcp/udp/both")
        self.refresh()
        b = self.backend
        spec = "%d/%s" % (port, proto)
        if source and source not in ("any", "0.0.0.0/0", "::/0"):
            cmd = ["ufw", action, "from", source, "to", "any", "port", spec]
        else:
            cmd = ["ufw", action, spec]
        if b == "ufw":
            rc, out, e = sh(cmd)
            return {"ok": rc == 0, "message": "%s %s%s: %s" % (action, spec,
                    (" from " + source if source and source != "any" else ""), (out or e or "ok")[:160])}
        if b == "firewalld":
            if source and source not in ("any", "0.0.0.0/0", "::/0"):
                fam = "ipv6" if ":" in source else "ipv4"
                rule = "rule family=%s source address=%s port port=%d protocol=%s %s" % (
                    fam, source, port, proto, "accept" if action == "allow" else "drop")
                rc, out, e = sh(["firewall-cmd", "--permanent", "--add-rich-rule=" + rule])
            elif action == "allow":
                rc, out, e = sh(["firewall-cmd", "--permanent", "--add-port=%d/%s" % (port, proto)])
            else:
                rule = "rule family=ipv4 port port=%d protocol=%s drop" % (port, proto)
                rc, out, e = sh(["firewall-cmd", "--permanent", "--add-rich-rule=" + rule])
            sh(["firewall-cmd", "--reload"])
            return {"ok": rc == 0, "message": "firewalld %s %s: %s" % (action, spec, (out or e or "ok")[:160])}
        if b == "iptables" and action == "allow":
            logs, ok_all = [], True
            for c in ("iptables", "ip6tables"):
                if sh([c, "-S", "INPUT"])[0] != 0:
                    continue
                base = [c, "-I", "INPUT", "1", "-p", proto, "--dport", str(port)]
                if source and source not in ("any", "0.0.0.0/0", "::/0"):
                    base += ["-s", source]
                r = sh(base + ["-j", "ACCEPT"])
                logs.append("%s rc=%d" % (c, r[0]))
                ok_all = ok_all and r[0] == 0
            return {"ok": ok_all, "message": "%s %s" % (spec, "; ".join(logs))}
        return {"ok": False, "message": "后端 %s 不支持该操作（请先安装 ufw）" % b}

    def close_port(self, port, proto="tcp"):
        port = int(port)
        proto = (proto or "tcp").lower()
        if proto in ("both", "all", "tcp+udp", "any"):
            msgs, ok = [], True
            for p in ("tcp", "udp"):
                r = self.close_port(port, p)
                ok = ok and r.get("ok")
                msgs.append(r.get("message", ""))
            return {"ok": ok, "message": " | ".join(m for m in msgs if m)}
        self.refresh()
        b = self.backend
        spec = "%d/%s" % (port, proto)
        if b == "ufw":
            msgs = []
            for act in ("allow", "deny"):
                rc, out, e = sh(["ufw", "--force", "delete", act, spec])
                if rc == 0:
                    msgs.append("已删除 %s %s" % (act, spec))
            return {"ok": True, "message": "; ".join(msgs) or "无匹配规则"}
        if b == "firewalld":
            sh(["firewall-cmd", "--permanent", "--remove-port=%d/%s" % (port, proto)])
            sh(["firewall-cmd", "--reload"])
            return {"ok": True, "message": "firewalld 删除 %s" % spec}
        if b == "iptables":
            n = 0
            for c in ("iptables", "ip6tables"):
                rc, out, _ = sh([c, "-S", "INPUT"], timeout=15)
                for line in (out or "").splitlines():
                    if line.startswith("-A INPUT") and ("--dport %d " % port) in line + " ":
                        if sh([c, "-D"] + line[3:].split(), timeout=10)[0] == 0:
                            n += 1
            return {"ok": True, "message": "删除 %d 条 %s" % (n, spec)}
        return {"ok": False, "message": "无可用防火墙后端"}

    def ensure_open(self, port):
        return self.open_port(port, "tcp")

    def ensure_ssh(self):
        out = []
        for p in self.ssh_ports():
            r = self.open_port(p, "tcp")
            out.append({"port": p, "ok": r.get("ok"), "message": r.get("message")})
        return {"ok": all(o["ok"] for o in out), "ports": out}

    # ---------------- switch ----------------
    def _essential_ports(self):
        ports = []
        try:
            p = int(conf.load().get("port") or 0)
        except (TypeError, ValueError):
            p = 0
        if p > 0:
            ports.append((p, "tcp"))
        for sp in self.ssh_ports():
            ports.append((int(sp), "tcp"))
        return ports

    def enable(self):
        """Turn whitelist mode on - AFTER allowing and verifying the ports
        that must stay reachable. Any failure rolls back to the switch
        staying off; this sequence must never end half-done."""
        self.refresh()
        b = self.backend
        if b == "none":
            return {"ok": False, "message": "未检测到防火墙，请先安装 ufw / firewalld"}
        if b == "iptables":
            return {"ok": False, "message": "裸 iptables 无开关语义，请先安装 ufw"}
        logs = []
        ess = self._essential_ports()
        for port, proto in ess:
            r = self.open_port(port, proto)
            logs.append("%s/%s %s" % (port, proto, "ok" if r.get("ok") else "fail"))
            if not r.get("ok"):
                return {"ok": False, "message": "放行 %s/%s 失败，已中止开启防火墙：%s"
                        % (port, proto, (r.get("message") or "")[:160])}
        if b == "ufw":
            sh(["ufw", "--force", "default", "deny", "incoming"])
            sh(["ufw", "--force", "default", "allow", "outgoing"])
            rc, out, e = sh(["ufw", "--force", "enable"])
            if rc != 0:
                sh(["ufw", "--force", "disable"])
                return {"ok": False, "message": "ufw enable 失败，已回滚为关闭：%s" % (e or out or "")[:200]}
            st = self.state()
            if not st["enabled"]:
                sh(["ufw", "--force", "disable"])
                return {"ok": False, "message": "ufw 状态校验失败，已回滚为关闭"}
            missing = [p for p, _ in ess if not re.search(
                r"^\s*%d/\w+\s+ALLOW" % p, sh(["ufw", "status"])[1] or "", re.M)]
            if missing:
                sh(["ufw", "--force", "disable"])
                return {"ok": False, "message": "端口 %s 未出现在白名单，已回滚为关闭" % missing}
            logs.append("ufw 已开启：白名单模式，未放行端口不通")
        else:
            rc, out, e = sh(["systemctl", "enable", "--now", "firewalld"])
            if rc != 0:
                rc, out, e = sh(["rc-service", "firewalld", "start"])
            logs.append("firewalld 启动 rc=%d" % rc)
            if rc != 0:
                return {"ok": False, "message": "firewalld 启动失败：%s" % (e or out or "")[:200]}
        return {"ok": True, "message": "; ".join(logs)}

    def disable(self):
        """Turn whitelist mode off - everything becomes reachable again."""
        self.refresh()
        b = self.backend
        if b == "ufw":
            rc, out, e = sh(["ufw", "--force", "disable"])
            return {"ok": rc == 0, "message": "ufw 已关闭，全部端口放行" if rc == 0 else (e or out or "")[:200]}
        if b == "firewalld":
            sh(["systemctl", "disable", "--now", "firewalld"])
            return {"ok": True, "message": "firewalld 已停止，全部端口放行"}
        return {"ok": True, "message": "该后端无开关，当前即全放行"}

    # ---------------- ssh ----------------
    @staticmethod
    def ssh_ports():
        """Every port sshd may be reachable on."""
        import glob
        ports = set()
        for path in ["/etc/ssh/sshd_config"] + sorted(glob.glob("/etc/ssh/sshd_config.d/*.conf")):
            try:
                with open(path, "r", errors="replace") as f:
                    for line in f:
                        s = line.strip()
                        if not s or s.startswith("#"):
                            continue
                        if s.lower().startswith("port "):
                            for tok in s.split()[1:]:
                                if tok.isdigit():
                                    ports.add(int(tok))
            except OSError:
                pass
        rc, out, _ = sh(["ss", "-lntp"], timeout=10)
        for line in (out or "").splitlines():
            if "sshd" not in line:
                continue
            m = re.search(r":(\d+)\s", line)
            if m:
                ports.add(int(m.group(1)))
        val = os.environ.get("SSH_CONNECTION", "").split()
        if len(val) >= 4 and val[3].isdigit():
            ports.add(int(val[3]))
        val = os.environ.get("SSH_CLIENT", "").split()
        if len(val) >= 3 and val[2].isdigit():
            ports.add(int(val[2]))
        return sorted(ports) or [22]


FW = Firewall()


class _TakeoverStub:
    """The takeover feature is gone - whitelist mode is the enable switch."""

    def state(self):
        return {"active": False, "confirmed": True, "deadline": 0, "left": 0,
                "grace": 0, "safety_ip": ""}

    def resume(self):
        return self.state()

    def apply(self, fw=None, ports=None, safety_ip=""):
        return {"ok": False, "error": "接管功能已移除：请使用防火墙开关（开启=白名单模式）",
                "message": ""}

    def confirm(self):
        return {"ok": True, "message": "无接管在进行"}

    def revert(self, fw=None, reason="manual"):
        res = cleanup_legacy()
        return {"ok": True, "message": "已清理旧接管残留（%s）：%s" % (reason, res.get("message", "")),
                "error": ""}


TAKEOVER = _TakeoverStub()


# ---------------- one click install ----------------
def install_plan():
    """Prefer ufw everywhere it is installable (1Panel's Debian path); fall
    back to firewalld on the RHEL family."""
    if _has("ufw"):
        return {"needed": False, "message": "ufw 已就绪"}
    if _has("firewall-cmd"):
        return {"needed": False, "message": "firewalld 已就绪"}
    if _has("apt-get"):
        return {"needed": True, "manager": "apt", "package": "ufw",
                "cmds": [["apt-get", "update", "-y"],
                         ["apt-get", "install", "-y", "ufw"]]}
    if _has("dnf"):
        return {"needed": True, "manager": "dnf", "package": "firewalld",
                "cmds": [["dnf", "install", "-y", "firewalld"]]}
    if _has("yum"):
        return {"needed": True, "manager": "yum", "package": "firewalld",
                "cmds": [["yum", "install", "-y", "firewalld"]]}
    if _has("apk"):
        return {"needed": True, "manager": "apk", "package": "ufw",
                "cmds": [["apk", "add", "--no-cache", "ufw"]]}
    if _has("zypper"):
        return {"needed": True, "manager": "zypper", "package": "ufw",
                "cmds": [["zypper", "--non-interactive", "install", "ufw"]]}
    return {"needed": False, "error": "无法识别的包管理器，请手动安装 ufw 或 firewalld"}


def install():
    plan = install_plan()
    if not plan.get("needed"):
        if plan.get("error"):
            return {"ok": False, "error": plan["error"]}
        return {"ok": True, "message": plan.get("message", "无需安装")}
    logs = []
    for c in plan["cmds"]:
        rc, out, err = sh(c, timeout=600)
        logs.append("%s -> rc=%d" % (" ".join(c), rc))
        if rc != 0:
            return {"ok": False, "error": (err or out or "安装失败")[-400:], "log": logs,
                    "manager": plan["manager"]}
    FW.refresh()
    return {"ok": FW.backend in ("ufw", "firewalld"),
            "message": "已安装 %s（%s），当前后端：%s" % (plan.get("package"), plan["manager"], FW.backend),
            "log": logs, "backend": FW.backend}
