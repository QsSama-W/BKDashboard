"""Inbound firewall takeover that cannot lock this box out of itself.

What went wrong in the old implementation (2.0.10 - 2.0.21), and what is done
differently here:

* The old code flipped INPUT's default policy to DROP.  A dropped policy
  survives a crash, a half-applied rule set, and a missing allow rule, so one
  mistake cut SSH off for good.  This module **never changes a policy**.
  Every rule lives in our own chain (``BKFW``) and INPUT only carries one
  jump to it.  Deleting that jump restores the previous firewall exactly.
* The old code "verified" the rules with a local connect, but a localhost
  connect is loopback traffic (already allowed) and proves nothing.  Here
  activation is only accepted when the operator's browser provably opens a
  **new** TCP connection to the panel after the rules are live.  Responses
  are closed during the check so HTTP keep-alive cannot hide a blocked port.
* The old code trusted the rule build.  Here the chain is rebuilt allow-first
  and deny-last, then read back and verified before the jump is inserted;
  any failure aborts and removes everything.
* If the operator cannot come back within the window the jump is removed
  automatically (dead man switch).  Confirmation is proof of connectivity,
  not a click.
* A confirmed takeover is never re-applied after a panel restart: the startup
  code removes the jump first.  A stale rule can therefore never survive a
  reboot, which is the one lockout that no timer can repair.
"""

import ipaddress
import json
import os
import shutil
import subprocess
import threading
import time

from . import conf, db, sshaudit

CHAIN = "BKFW"
LEGACY_CHAINS = ("BKD_IN",)
STATE_NAME = "firewall.json"
DEFAULT_ALLOW = [80, 443]      # harmless when nothing listens, saves web boxes
CONFIRM_WINDOW = 30            # seconds to prove a new connection (UI)
CLI_WINDOW = 90                # seconds for `bk fw on` to be confirmed
MAX_PORTS = 128
MAX_DENY = 256
INTEGRITY_EVERY = 5

_lock = threading.RLock()
_apply_lock = threading.RLock()
_rt = {"pending": None, "enabled": False}
_accepts = {}                                             # (peer_ip, sport) -> accept ts
_probe_cache = {"ts": 0, "val": None}
_policy_cache = {"ts": 0, "val": {}}
_ssh_cache = {"ts": 0, "val": None}
_watch = {"thread": None, "last": 0}


# --------------------------------------------------------------------------
# low level
# --------------------------------------------------------------------------
def _runner(family):
    return "ip6tables" if family == 6 else "iptables"


def _exec(family, args, timeout=12):
    """Run iptables.  Split out so tests can replace the whole backend."""
    last = (0, "", "")
    for attempt in range(3):
        try:
            p = subprocess.run([_runner(family)] + list(args), capture_output=True,
                               text=True, timeout=timeout)
            last = (p.returncode, (p.stdout or ""), (p.stderr or "").strip())
        except FileNotFoundError:
            return 127, "", "not installed"
        except Exception as e:                            # pragma: no cover
            return 126, "", str(e)
        # another manager (ufw / firewalld) can hold the xtables lock briefly
        if last[0] != 0 and "xtables lock" in last[2].lower() and attempt < 2:
            time.sleep(0.35)
            continue
        return last
    return last


def _is_root():
    fn = getattr(os, "geteuid", None)
    return bool(fn and fn() == 0)


def _has_bin(name):
    return bool(shutil.which(name))


def _service_active(name):
    if not _has_bin("systemctl"):
        return False
    try:
        p = subprocess.run(["systemctl", "is-active", name], capture_output=True,
                           text=True, timeout=6)
        return p.stdout.strip() == "active"
    except Exception:                                     # pragma: no cover
        return False


def ipv6_in_use():
    """True when the host has a globally routable IPv6 address."""
    try:
        with open("/proc/net/if_inet6", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 6:
                    continue
                addr = parts[0].strip().lower()
                if addr == "0" * 32:
                    continue
                try:
                    scope = int(parts[3], 16)
                except ValueError:
                    continue
                if scope == 0:                 # global, not ::1 / fe80::
                    return True
    except OSError:
        return False
    return False


def probe(refresh=False):
    """Backend capability.  Cached for a minute: this runs on every poll."""
    now = time.time()
    if not refresh and _probe_cache["val"] is not None and now - _probe_cache["ts"] < 60:
        return dict(_probe_cache["val"])
    linux = bool(getattr(conf, "IS_LINUX", False))
    root = _is_root()
    v4 = _has_bin("iptables")
    v6 = _has_bin("ip6tables")
    supported = linux and root and v4
    reason = ""
    if not linux:
        reason = "仅支持 Linux 服务器"
    elif not root:
        reason = "需要 root 权限运行面板"
    elif not v4:
        reason = "未找到 iptables"
    val = {"linux": linux, "root": root, "v4": v4, "v6": v6,
           "supported": supported, "reason": reason,
           "firewalld": _service_active("firewalld"), "ufw": _service_active("ufw"),
           "ipv6": ipv6_in_use()}
    _probe_cache["ts"], _probe_cache["val"] = now, val
    return dict(val)


def panel_port():
    try:
        return int(conf.load().get("port") or 0)
    except (TypeError, ValueError):
        return 0


def ssh_ports(refresh=False):
    """Every port sshd could be reached on: config, live listeners, 22 fallback."""
    now = time.time()
    if not refresh and _ssh_cache["val"] is not None and now - _ssh_cache["ts"] < 30:
        return list(_ssh_cache["val"])
    found = set()
    try:
        for p in sshaudit.ports():
            n = int(p)
            if 0 < n < 65536:
                found.add(n)
    except Exception:
        pass
    try:
        for item in sshaudit.listen():
            n = int(item.get("port") or 0)
            if 0 < n < 65536:
                found.add(n)
    except Exception:
        pass
    # a config-less sshd still answers on 22 right after boot
    if (os.path.exists("/etc/ssh/sshd_config") or _has_bin("sshd")
            or os.path.exists("/usr/sbin/sshd")):
        found.add(22)
    val = sorted(found)
    _ssh_cache["ts"], _ssh_cache["val"] = now, val
    return list(val)


# --------------------------------------------------------------------------
# state
# --------------------------------------------------------------------------
def _state_path():
    return os.path.join(conf.DATA_DIR, STATE_NAME)


def _empty_state():
    return {
        "enabled": False,
        "allow_ports": list(DEFAULT_ALLOW),
        "deny_ips": [],
        "panel_port": 0,
        "ssh_ports": [],
        "active_since": 0,
        "updated_at": 0,
        "pending": None,
        "last": {"event": "", "reason": "", "ts": 0},
    }


def read_state():
    st = _empty_state()
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k in st:
                if k in raw:
                    st[k] = raw[k]
    except (OSError, ValueError):
        pass
    st["allow_ports"] = _norm_ports(st.get("allow_ports"))
    st["deny_ips"] = _norm_ips(st.get("deny_ips"))
    if not isinstance(st.get("last"), dict):
        st["last"] = {"event": "", "reason": "", "ts": 0}
    if not isinstance(st.get("pending"), dict):
        st["pending"] = None
    return st


def write_state(st):
    path = _state_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
            f.write("\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except OSError as e:                                  # pragma: no cover
        return str(e)
    return ""


def _remember(st):
    with _lock:
        _rt["enabled"] = bool(st.get("enabled"))
        _rt["pending"] = st.get("pending")


def _load():
    st = read_state()
    _remember(st)
    return st


def _sync():
    """Pick up state written by another process (`bk fw confirm` / `bk fw off`).

    The file is read unconditionally: it is tiny, and file mtimes on Windows
    have a coarse clock, so two writes inside one tick would otherwise look
    identical and a CLI confirm could be missed (which would turn a confirmed
    takeover into an automatic revert).  In-memory confirmation progress is
    merged back so a sync does not wipe the new-connection counter.
    """
    st = read_state()
    with _lock:
        pending = _rt.get("pending")
        fresh = st.get("pending")
        if pending and fresh and pending.get("id") == fresh.get("id"):
            fresh["new_ports"] = list(pending.get("new_ports") or [])
        _rt["pending"] = fresh
        _rt["enabled"] = bool(st.get("enabled"))
    return st


def save_lists(allow_ports=None, deny_ips=None, operator_ip=""):
    """Validate and persist the lists without touching the live rules."""
    st = _load()
    ports, deny, err = _check_inputs(
        st["allow_ports"] if allow_ports is None else allow_ports,
        st["deny_ips"] if deny_ips is None else deny_ips,
        operator_ip)
    if err:
        return {"ok": False, "error": err}
    st["allow_ports"], st["deny_ips"] = ports, deny
    st["updated_at"] = int(time.time())
    we = write_state(st)
    if we:
        return {"ok": False, "error": "写入状态失败：%s" % we}
    _remember(st)
    return {"ok": True, "allow_ports": ports, "deny_ips": deny}


def _log(action, detail=""):
    try:
        actor = (conf.load().get("user") or {}).get("name") or "admin"
        db.log_event(actor, "firewall", action,
                     detail if isinstance(detail, dict) else {})
    except Exception:
        pass


# --------------------------------------------------------------------------
# validation / planning
# --------------------------------------------------------------------------
def _norm_ports(values):
    out = []
    for v in values or []:
        try:
            n = int(str(v).strip())
        except (TypeError, ValueError):
            continue
        if 1 <= n <= 65535 and n not in out:
            out.append(n)
    return sorted(out)[:MAX_PORTS]


def _norm_ips(values):
    out = []
    for v in values or []:
        s = str(v).strip()
        if not s:
            continue
        try:
            net = ipaddress.ip_network(s, strict=False)
        except ValueError:
            continue
        text = str(net.network_address) if net.num_addresses == 1 else str(net)
        if text not in out:
            out.append(text)
    return out[:MAX_DENY]


def _is_blanket(entry):
    try:
        net = ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return False
    return net.prefixlen == 0


def _own_ip_hit(entries, ip):
    if not ip:
        return ""
    try:
        me = ipaddress.ip_address(ip)
    except ValueError:
        return ""
    for e in entries:
        try:
            net = ipaddress.ip_network(e, strict=False)
        except ValueError:
            continue
        if me in net:
            return e
    return ""


def _parse_ports(values):
    out, bad = [], []
    for v in values or []:
        s = str(v).strip()
        try:
            n = int(s)
        except (TypeError, ValueError):
            bad.append(s)
            continue
        if not 1 <= n <= 65535:
            bad.append(s)
            continue
        if n not in out:
            out.append(n)
    return sorted(out)[:MAX_PORTS], bad


def _parse_ips(values):
    out, bad = [], []
    for v in values or []:
        s = str(v).strip()
        if not s:
            continue
        try:
            net = ipaddress.ip_network(s, strict=False)
        except ValueError:
            bad.append(s)
            continue
        text = str(net.network_address) if net.num_addresses == 1 else str(net)
        if text not in out:
            out.append(text)
    return out[:MAX_DENY], bad


def _check_inputs(allow_ports, deny_ips, operator_ip):
    ports, bad_ports = _parse_ports(allow_ports)
    if bad_ports:
        return ports, [], "端口不合法：%s" % ", ".join(bad_ports[:6])
    deny, bad_ips = _parse_ips(deny_ips)
    if bad_ips:
        return ports, deny, "IP / CIDR 不合法：%s" % ", ".join(bad_ips[:6])
    for e in deny:
        if _is_blanket(e):
            return ports, deny, "不能封禁整个地址空间（%s）：面板自己也会被挡住" % e
    hit = _own_ip_hit(deny, operator_ip)
    if hit:
        return ports, deny, "封禁列表 %s 包含你当前登录的 IP（%s），已拒绝" % (hit, operator_ip)
    return ports, deny, ""


def _uniq(*lists):
    out = []
    for lst in lists:
        for v in lst or []:
            n = int(v)
            if n not in out:
                out.append(n)
    return out


def _specs(family, panel, ssh, allow, deny):
    """Order: loopback, explicit denies, established, ports, icmp, verdict.
    Denies come before everything except loopback, so a blocked address cannot
    ride an already-established connection."""
    s = [["-i", "lo", "-j", "ACCEPT"]]
    for ip in deny:
        s.append(["-s", ip, "-j", "DROP"])
    s.append(["-p", "tcp", "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED",
              "-j", "ACCEPT"])
    for port in _uniq([panel], ssh, allow):
        s.append(["-p", "tcp", "--dport", str(port), "-j", "ACCEPT"])
    for port in _uniq(allow):
        s.append(["-p", "udp", "--dport", str(port), "-j", "ACCEPT"])
    s.append(["-p", "ipv6-icmp" if family == 6 else "icmp", "-j", "ACCEPT"])
    s.append(["-j", "DROP"])
    return s


def _tokens(line):
    return line.split()


def _rule_has(tokens, *words):
    return all(w in tokens for w in words)


def _port_of(tokens):
    try:
        i = tokens.index("--dport")
        return int(tokens[i + 1])
    except (ValueError, IndexError):
        return 0


def _chain(family):
    rc, out, _ = _exec(family, ["-S", CHAIN])
    if rc != 0:
        return None
    return [ln.strip() for ln in out.splitlines() if ln.strip().startswith("-A ")]


def _chain_exists(family):
    rc, _, _ = _exec(family, ["-S", CHAIN])
    return rc == 0


def _input_jump(family):
    """Index of our jump in INPUT, or -1."""
    rc, out, _ = _exec(family, ["-S", "INPUT"])
    if rc != 0:
        return -1
    for i, line in enumerate(out.splitlines()):
        t = _tokens(line.strip())
        if len(t) == 4 and t[0] == "-A" and t[1] == "INPUT" and t[2] == "-j" and t[3] == CHAIN:
            return i
    return -1


def _verify(family, panel, ssh, allow, deny):
    """Read the chain back and prove the rules that keep us alive are present."""
    lines = _chain(family)
    if lines is None:
        return "规则链不存在"
    toks = [_tokens(ln) for ln in lines]
    if not toks:
        return "规则链为空"
    if toks[-1][-2:] != ["-j", "DROP"]:
        return "规则链末尾不是 DROP（会放行未列出的端口）"
    if not any(_rule_has(t, "-i", "lo", "-j", "ACCEPT") for t in toks):
        return "缺少回环放行"
    if not any("ESTABLISHED,RELATED" in t for t in toks):
        return "缺少已建立连接放行"
    tcp = {_port_of(t) for t in toks if "tcp" in t and "ACCEPT" in t}
    for port in _uniq([panel], ssh, allow):
        if port not in tcp:
            return "端口 %d 未在规则中放行" % port
    udp = {_port_of(t) for t in toks if "udp" in t and "ACCEPT" in t}
    for port in _uniq(allow):
        if port not in udp:
            return "UDP 端口 %d 未在规则中放行" % port
    if not any(("icmp" in t or "ipv6-icmp" in t) and "ACCEPT" in t for t in toks):
        return "缺少 ICMP 放行（IPv6 会直接不可用）"
    dropped = [i for i, t in enumerate(toks) if "-j" in t and "DROP" in t and "-s" in t]
    if len(dropped) < len(deny):
        return "封禁规则没有全部写入"
    established = [i for i, t in enumerate(toks) if "ESTABLISHED,RELATED" in t]
    if dropped and established and max(dropped) > min(established):
        return "封禁规则排在已建立连接之后（会漏放）"
    return ""


def _rebuild(family, specs):
    """Build the chain from scratch.  It is flushed first and the DROP rule
    appended last: an empty or partial chain returns to the previous firewall
    (fail-open), so a failed rebuild cannot black-hole traffic."""
    rc, _, err = _exec(family, ["-N", CHAIN])
    if rc != 0 and "exist" not in err.lower():
        return "创建规则链失败：%s" % (err or "iptables -N")
    rc, _, err = _exec(family, ["-F", CHAIN])
    if rc != 0:
        return "清空规则链失败：%s" % (err or "iptables -F")
    for spec in specs:
        rc, _, err = _exec(family, ["-A", CHAIN] + spec)
        if rc != 0 and "conntrack" in spec:
            # old images ship state without the conntrack extension
            alt, i = [], 0
            while i < len(spec):
                if spec[i] == "-m" and i + 1 < len(spec) and spec[i + 1] == "conntrack":
                    alt += ["-m", "state"]
                    i += 2
                    continue
                alt.append("--state" if spec[i] == "--ctstate" else spec[i])
                i += 1
            rc, _, err = _exec(family, ["-A", CHAIN] + alt)
        if rc != 0:
            return "写入规则失败：%s" % (err or " ".join(spec))
    return ""


def _ensure_jump(family):
    if _input_jump(family) == 0:
        return ""
    for _ in range(4):
        rc, _, _ = _exec(family, ["-D", "INPUT", "-j", CHAIN])
        if rc != 0:
            break
    rc, _, err = _exec(family, ["-I", "INPUT", "1", "-j", CHAIN])
    if rc != 0:
        return "挂载规则链失败：%s" % (err or "iptables -I INPUT")
    if _input_jump(family) != 0:
        return "规则链没有挂到 INPUT 首位"
    return ""


def _remove_chain(family):
    _exec(family, ["-F", CHAIN])
    _exec(family, ["-X", CHAIN])
    return not _chain_exists(family)


def _detach(family):
    """Remove the jump first (traffic is back on the system rules), then the
    chain itself.  Never touches a policy or a system chain.

    Last resort: if the jump cannot be removed (xtables lock held by another
    manager for a long time), flush the chain instead.  An empty chain returns
    to the caller, so the firewall fails open even with the jump still in place.
    """
    for _ in range(4):
        if _input_jump(family) < 0:
            break
        _exec(family, ["-D", "INPUT", "-j", CHAIN])
        if _input_jump(family) < 0:
            break
        time.sleep(0.25)
    jump_gone = _input_jump(family) < 0
    if not jump_gone:
        _exec(family, ["-F", CHAIN])
    chain_gone = _remove_chain(family)
    return {"jump": jump_gone, "chain": chain_gone}


# --------------------------------------------------------------------------
# activation
# --------------------------------------------------------------------------
def _families(info):
    fams = [4]
    if info.get("ipv6"):
        fams.append(6)
    return fams


def apply(allow_ports=None, deny_ips=None, operator_ip="", sid="", source="ui"):
    """Arm the takeover.  Returns {"ok": bool, ...}; never raises."""
    info = probe(refresh=True)
    if not info["supported"]:
        return {"ok": False, "error": info["reason"] or "防火墙不可用"}
    panel = panel_port()
    if not panel:
        return {"ok": False, "error": "面板端口未配置，拒绝接管"}
    fams = _families(info)
    if 6 in fams and not info["v6"]:
        return {"ok": False, "error": "本机启用了 IPv6 但没有 ip6tables；接管会只挡 IPv4，已取消"}
    ssh = ssh_ports(refresh=True)
    if not ssh:
        return {"ok": False, "error": "检测不到 SSH 端口；接管会把 SSH 挡在外面，已取消"}

    st = _load()
    aports, deny, err = _check_inputs(
        st["allow_ports"] if allow_ports is None else allow_ports,
        st["deny_ips"] if deny_ips is None else deny_ips,
        operator_ip)
    if err:
        return {"ok": False, "error": err}

    with _apply_lock:
        touched = []

        def fail(msg, code="apply"):
            for fam in touched:
                _detach(fam)
            _log("takeover aborted", {"reason": msg, "code": code})
            return {"ok": False, "error": msg}

        for fam in fams:
            touched.append(fam)
            err = _rebuild(fam, _specs(fam, panel, ssh, aports, deny))
            if err:
                return fail(err)
            err = _verify(fam, panel, ssh, aports, deny)
            if err:
                return fail(err)
            err = _ensure_jump(fam)
            if err:
                return fail(err)

        # dead man switch: the browser must prove a NEW connection within the window
        now_f = time.time()
        token = "%x" % int(now_f * 1000)
        now = int(now_f)
        pending = {
            "id": token,
            "started": now_f,
            "deadline": now + (CLI_WINDOW if source == "cli" else CONFIRM_WINDOW),
            "ip": operator_ip if source != "cli" else "",
            "sid": sid or "",
            "source": source,
            "new_ports": [],
        }
        st.update({
            "enabled": False,
            "pending": pending,
            "allow_ports": aports,
            "deny_ips": deny,
            "panel_port": panel,
            "ssh_ports": ssh,
            "updated_at": now,
            "last": {"event": "armed", "reason": source, "ts": now},
        })
        we = write_state(st)
        if we:
            for fam in touched:
                _detach(fam)
            return {"ok": False, "error": "写入状态失败：%s" % we}
        _remember(st)
        _log("takeover armed", {"ports": aports, "deny": deny, "source": source})
        return {"ok": True, "pending": pending, "status": status(operator_ip)}


def confirm(reason="verified"):
    with _apply_lock:
        return _confirm_locked(reason)


def _confirm_locked(reason):
    with _lock:
        st = _load()
        if not st.get("pending"):
            return {"ok": True, "message": "没有待确认的接管", "status": status()}
        now = int(time.time())
        st["enabled"] = True
        st["pending"] = None
        st["active_since"] = now
        st["updated_at"] = now
        st["last"] = {"event": "confirmed", "reason": reason, "ts": now}
        we = write_state(st)
        if we:
            # keep the pending state: if the state cannot be persisted the
            # dead-man switch will still remove the rules on time
            return {"ok": False, "error": "写入状态失败：%s" % we}
        _remember(st)
    _log("takeover confirmed", {"reason": reason})
    return {"ok": True, "message": "接管已确认", "status": status()}


def disable(reason="manual"):
    with _apply_lock:
        info = probe()
        removed = {}
        if info["supported"]:
            for fam in (4, 6):
                if _chain_exists(fam) or _input_jump(fam) >= 0:
                    removed["v%d" % fam] = _detach(fam)
            _cleanup_legacy()
        with _lock:
            st = _load()
            st["enabled"] = False
            st["pending"] = None
            st["active_since"] = 0
            st["updated_at"] = int(time.time())
            st["last"] = {"event": "off", "reason": reason, "ts": int(time.time())}
            write_state(st)
            _remember(st)
        _log("takeover off", {"reason": reason})
        return {"ok": True, "message": "接管已解除，系统原有的防火墙规则没有改动",
                "removed": removed, "status": status()}


def _pending_revert():
    with _lock:
        pending = _rt.get("pending")
        deadline = int((pending or {}).get("deadline") or 0)
    if pending and time.time() >= deadline:
        return disable("确认超时，已自动解除")
    return None


def _integrity():
    if not _rt.get("enabled"):
        return None
    info = probe()
    if not info["supported"]:
        return None
    if info["ipv6"] and not info["v6"]:
        return disable("新出现全局 IPv6 但没有 ip6tables，已自动解除")
    for fam in _families(info):
        if _input_jump(fam) < 0 or not _chain_exists(fam):
            with _lock:
                st = _load()
                if not st.get("enabled"):
                    return None
                st["enabled"] = False
                st["updated_at"] = int(time.time())
                st["last"] = {"event": "dropped", "reason": "规则被外部清除",
                              "ts": int(time.time())}
                write_state(st)
                _remember(st)
            _log("takeover lost", {"reason": "external flush"})
            return None
    return None


def tick():
    """Watchdog body, called once a second from the panel process."""
    if not _apply_lock.acquire(blocking=False):
        return None             # a takeover is being applied right now
    try:
        return _tick_locked()
    finally:
        _apply_lock.release()


def _tick_locked():
    _sync()
    _pending_revert()
    now = time.time()
    if now - _watch["last"] >= INTEGRITY_EVERY:
        _watch["last"] = now
        _integrity()


def start_watchdog():
    with _lock:
        if _watch["thread"] and _watch["thread"].is_alive():
            return
        t = threading.Thread(target=_watch_loop, name="bk-fw-watch", daemon=True)
        _watch["thread"] = t
    t.start()


def _watch_loop():
    while True:
        time.sleep(1)
        try:
            tick()
        except Exception:
            pass


# --------------------------------------------------------------------------
# connection tracking used to prove the operator can reach us
# --------------------------------------------------------------------------
def note_accept(peer_ip, sport):
    """Called from Handler.setup(): one record per accepted TCP connection."""
    try:
        key = (peer_ip, int(sport))
    except (TypeError, ValueError):
        return
    now = time.time()
    with _lock:
        _accepts[key] = now
        if len(_accepts) > 2000:
            for k in [k for k, ts in _accepts.items() if now - ts > 600]:
                _accepts.pop(k, None)


def note_request(ip, sport, authed=False, sid="", peer_ip=None):
    """Called by the HTTP layer for every request.

    A request only counts as proof when its TCP connection was *accepted* after
    the takeover started.  A request that rides a socket opened before the
    rules existed proves nothing, which is exactly how HTTP keep-alive hides a
    blocked panel port.
    """
    try:
        sport = int(sport)
    except (TypeError, ValueError):
        return
    key = (peer_ip or ip, sport)
    due = False
    with _lock:
        accepted = _accepts.get(key, 0)
        pending = _rt.get("pending")
        if not pending or not authed:
            return
        if not pending.get("ip"):
            return                      # CLI arming is confirmed by the CLI only
        if pending["ip"] != ip:
            return
        if accepted < int(pending.get("started") or 0):
            return
        fresh = pending.setdefault("new_ports", [])
        if sport not in fresh:
            fresh.append(sport)
            due = True
    if due:
        threading.Thread(target=confirm, kwargs={"reason": "new connection"},
                         daemon=True).start()


def should_close(ip):
    with _lock:
        pending = _rt.get("pending")
        return bool(pending and pending.get("ip") and pending["ip"] == ip)


def pending_info(ip="", st=None):
    with _lock:
        pending = _rt.get("pending")
        if not pending and st:
            pending = st.get("pending")
        if not pending:
            return None
        left = max(0, int(pending.get("deadline") or 0) - int(time.time()))
        new = len(pending.get("new_ports") or [])
        return {"left": left, "new": new, "ip": pending.get("ip") or "",
                "source": pending.get("source") or "",
                "id": pending.get("id") or ""}


# --------------------------------------------------------------------------
# startup / legacy
# --------------------------------------------------------------------------
def _cleanup_legacy():
    """Remove the 2.0.21-and-earlier chain.

    If the legacy chain is present, its takeover may have left INPUT on DROP.
    Removing the chain then would cut the box off completely, so the policy is
    restored to ACCEPT in that one case.  Without a legacy chain no policy is
    ever touched, so a deliberate DROP setup is left alone.
    """
    found = []
    for fam in (4, 6):
        for name in LEGACY_CHAINS:
            hit = False
            rc, out, _ = _exec(fam, ["-S", "INPUT"])
            if rc == 0:
                for line in out.splitlines():
                    if line.strip().endswith("-j " + name):
                        _exec(fam, ["-D", "INPUT", "-j", name])
                        hit = True
            rc2, _, _ = _exec(fam, ["-S", name])
            if rc2 == 0:
                hit = True
                _exec(fam, ["-F", name])
                _exec(fam, ["-X", name])
            if hit:
                found.append(fam)
    for fam in found:
        rc, out, _ = _exec(fam, ["-S"])
        if rc != 0:
            continue
        for line in out.splitlines():
            t = line.split()
            if len(t) == 3 and t[0] == "-P" and t[1] == "INPUT" and t[2] == "DROP":
                _exec(fam, ["-P", "INPUT", "ACCEPT"])
                _log("legacy policy rescued", {"family": fam})
                break


def on_start():
    """Fail-open at every panel start.  Also reachable as `bk fw off`."""
    info = probe(refresh=True)
    if info["supported"]:
        for fam in (4, 6):
            if _chain_exists(fam) or _input_jump(fam) >= 0:
                _detach(fam)
        _cleanup_legacy()
    st = read_state()
    was = bool(st.get("enabled") or st.get("pending"))
    st["enabled"] = False
    st["pending"] = None
    st["active_since"] = 0
    if was:
        st["last"] = {"event": "auto_cleared", "reason": "panel_start",
                      "ts": int(time.time())}
    st["updated_at"] = int(time.time())
    write_state(st)
    _remember(st)
    if was:
        _log("takeover cleared on start")
    return {"ok": True, "cleared": was}


def cli_guard(token):
    """Detached `bk fw on` safety: revert unless confirmed in time."""
    for _ in range(CLI_WINDOW + 15):
        st = read_state()
        pending = st.get("pending") or {}
        if not pending or pending.get("id") != token:
            return
        if time.time() >= int(pending.get("deadline") or 0):
            disable("命令行未确认，已自动解除")
            return
        time.sleep(1)


# --------------------------------------------------------------------------
# status for the UI / CLI
# --------------------------------------------------------------------------
def _policies():
    now = time.time()
    if now - _policy_cache["ts"] < 30 and _policy_cache["val"]:
        return dict(_policy_cache["val"])
    out = {}
    for fam in (4, 6):
        rc, lines, _ = _exec(fam, ["-S"])
        if rc != 0:
            continue
        for line in lines.splitlines():
            t = line.split()
            if len(t) == 3 and t[0] == "-P" and t[1] == "INPUT":
                out["v%d" % fam] = t[2]
    _policy_cache["ts"], _policy_cache["val"] = now, out
    return out


def status(operator_ip=""):
    st = _sync()
    info = probe()
    pending = pending_info(operator_ip, st)
    warns = []
    if info["firewalld"]:
        warns.append("firewalld 正在运行；它 reload 时会重建 INPUT，接管会随之失效")
    if info["ufw"]:
        warns.append("ufw 正在运行；它 reload 时会重建 INPUT，接管会随之失效")
    if info["ipv6"] and not info["v6"]:
        warns.append("本机有全局 IPv6 但缺少 ip6tables：接管会被拒绝，避免只挡一半")
    if (st.get("last") or {}).get("reason") == "panel_start":
        warns.insert(0, "面板重启已自动解除上次接管：这是防锁死设计，重新启用即可")
    fams = _families(info) if info["supported"] else []
    rules, jump = {}, {}
    if info["supported"]:
        for fam in (4, 6):
            if fam == 6 and not info["v6"]:
                continue
            rules["v%d" % fam] = _chain(fam) or []
            jump["v%d" % fam] = _input_jump(fam)
    live = bool(st.get("enabled") and fams and all(jump.get("v%d" % f) == 0 for f in fams))
    if st.get("enabled") and not live and fams:
        warns.append("接管处于已确认状态，但规则链已不在 INPUT 首位；可能被系统防火墙重建过")
    return {
        "supported": bool(info["supported"]),
        "reason": info["reason"],
        "backend": "iptables",
        "root": info["root"],
        "v4": info["v4"], "v6": info["v6"],
        "ipv6": bool(info["ipv6"]),
        "panel_port": panel_port(),
        "ssh_ports": ssh_ports(),
        "allow_ports": st.get("allow_ports") or [],
        "deny_ips": st.get("deny_ips") or [],
        "enabled": bool(st.get("enabled")),
        "pending": pending,
        "live": live,
        "rules": rules,
        "jump": jump,
        "policy": _policies() if info["supported"] else {},
        "active_since": st.get("active_since") or 0,
        "updated_at": st.get("updated_at") or 0,
        "last": st.get("last") or {},
        "warnings": warns,
        "suggest": _suggest(info),
    }


def _suggest(info):
    if not info["linux"] or not info["root"] or info["v4"]:
        return ""
    return ("Debian/Ubuntu: apt install -y iptables\n"
            "RHEL/CentOS/Fedora: dnf install -y iptables-nft\n"
            "Alpine: apk add iptables")
