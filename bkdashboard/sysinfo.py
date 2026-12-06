"""System metrics collected straight from /proc (no third-party deps).

A single background thread samples every 2s and keeps one snapshot in memory;
all HTTP handlers read that snapshot, so panel load does not scale with
monitoring cost. On non-Linux hosts (dev/demo) synthetic data is produced so
the UI can be exercised.
"""

import os
import platform
import random
import shutil
import threading
import time
from collections import deque

from . import conf, db

CLK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
REAL_FS = {
    "ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "zfs", "jfs", "reiserfs",
    "vfat", "ntfs", "ntfs3", "exfat", "overlay", "aufs", "bcachefs",
}
SKIP_DEV = ("loop", "ram", "sr", "fd", "dm-")


def read_text(path, default=""):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return default


def _cpu_times():
    per = []
    total = idle = 0
    for line in read_text("/proc/stat").splitlines():
        if not line.startswith("cpu"):
            continue
        parts = line.split()
        name = parts[0]
        vals = [int(x) for x in parts[1:9]] if len(parts) > 8 else [int(x) for x in parts[1:]] + [0] * 8
        vals = (vals + [0] * 8)[:8]
        t = sum(vals)
        i = vals[3] + vals[4]
        if name == "cpu":
            total, idle = t, i
        else:
            per.append({"name": name, "total": t, "idle": i})
    return total, idle, per


def _summary():
    vals = {}
    for line in read_text("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        vals[k] = int(v.split()[0]) if v.strip() else 0
    total = vals.get("MemTotal", 0) * 1024
    avail = vals.get("MemAvailable", vals.get("MemFree", 0)) * 1024
    swap_total = vals.get("SwapTotal", 0) * 1024
    swap_free = vals.get("SwapFree", 0) * 1024
    return {
        "total": total,
        "used": max(0, total - avail),
        "avail": avail,
        "free": vals.get("MemFree", 0) * 1024,
        "buffers": vals.get("Buffers", 0) * 1024,
        "cached": (vals.get("Cached", 0) + vals.get("SReclaimable", 0)) * 1024,
        "swap_total": swap_total,
        "swap_used": max(0, swap_total - swap_free),
        "percent": round((total - avail) * 100.0 / total, 1) if total else 0.0,
    }


def _netdev():
    out = {}
    for line in read_text("/proc/net/dev").splitlines()[2:]:
        if ":" not in line:
            continue
        name, _, rest = line.partition(":")
        f = rest.split()
        if len(f) < 9:
            continue
        out[name.strip()] = {"rx": int(f[0]), "tx": int(f[8])}
    return out


def _diskstats():
    out = {}
    for line in read_text("/proc/diskstats").splitlines():
        f = line.split()
        if len(f) < 10:
            continue
        name = f[2]
        if name.startswith(SKIP_DEV):
            continue
        if not os.path.isdir("/sys/block/" + name):  # partitions of sda count twice
            continue
        out[name] = {"r": int(f[5]) * 512, "w": int(f[9]) * 512}
    return out


def _mounts():
    seen = set()
    out = []
    for line in read_text("/proc/mounts").splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        dev, mnt, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fstype not in REAL_FS or dev in seen:
            continue
        if mnt.startswith(("/sys", "/proc", "/dev", "/run")) and mnt != "/":
            continue
        seen.add(dev)
        try:
            u = shutil.disk_usage(mnt)
            if u.total <= 0:
                continue
        except OSError:
            continue
        out.append({
            "device": dev, "mount": mnt, "fstype": fstype,
            "total": u.total, "used": u.used, "free": u.free,
            "percent": round(u.used * 100.0 / u.total, 1),
        })
    out.sort(key=lambda x: x["mount"])
    return out


def _proc_detail(pid, total_delta, ncpu):
    base = "/proc/%d" % pid
    stat = read_text(base + "/stat")
    if not stat or ")" not in stat:
        return None
    comm = stat[stat.find("(") + 1:stat.rfind(")")]
    rest = stat[stat.rfind(")") + 2:].split()
    try:
        state = rest[0]
        ppid = int(rest[1])
        utime = int(rest[11])
        stime = int(rest[12])
        threads = int(rest[17])
        starttime = int(rest[19])
        rss_pages = int(rest[21])
    except (IndexError, ValueError):
        return None
    status = read_text(base + "/status")
    uid = 0
    name = comm
    for line in status.splitlines():
        if line.startswith("Uid:"):
            uid = int(line.split()[1])
        elif line.startswith("Name:"):
            name = line.split(":", 1)[1].strip()
    try:
        user = _uid_name(uid)
    except Exception:
        user = str(uid)
    cmd = read_text(base + "/cmdline").replace("\x00", " ").strip() or "[%s]" % name
    if pid == os.getpid():
        name = "BKDashboard"  # our own process, whatever prctl managed to set
    else:
        # /proc/<pid>/status Name: is capped at 15 chars by the kernel; recover
        # the real program name from argv[0] when the comm value was truncated.
        argv0 = cmd.split(" ", 1)[0]
        if argv0 and not argv0.startswith("[") and not argv0.startswith("-"):
            base_name = argv0.rstrip("/").rsplit("/", 1)[-1]
            if base_name and len(base_name) > len(name) and base_name.startswith(name[:15]):
                name = base_name
    rss = rss_pages * PAGE
    return {
        "pid": pid, "ppid": ppid, "name": name[:40], "user": user, "state": state,
        "threads": threads, "rss": rss, "start": starttime,
        "ticks": utime + stime,
        "cpu": 0.0,  # filled by caller from tick deltas
        "cmd": cmd[:300],
    }


_uids = {}


def _uid_name(uid):
    if uid in _uids:
        return _uids[uid]
    try:
        import pwd
        name = pwd.getpwuid(uid).pw_name
    except Exception:
        name = str(uid)
    _uids[uid] = name
    return name


class SysInfo:
    def __init__(self):
        self.lock = threading.RLock()
        self.snap = {}
        self.ov = {}
        self.demo = not conf.IS_LINUX
        self._prev = {}
        self._proc_prev = {}
        self._prev_total = 0
        self._prev_ts = 0
        self._thread = None
        self._stop = False
        self.started_at = int(time.time())
        self._last_metric = 0
        self.ncpu = os.cpu_count() or 1
        # second-level ring for the live chart: 180 x 2s = 6 minutes
        self.live = deque(maxlen=180)

    # ---------------- sampling ----------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="sampler", daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop:
            try:
                self.sample()
            except Exception:
                pass
            time.sleep(2)

    def sample(self):
        now = time.time()
        if self.demo:
            snap = self._demo_sample(now)
        else:
            snap = self._real_sample(now)
        ov = self._build_overview(snap)
        row = {
            "ts": int(now), "cpu": snap["cpu"]["percent"],
            "mem": snap["mem"]["percent"],
            "disk_pct": (snap["disks"][0]["percent"] if snap["disks"] else 0),
            "net_rx": snap["net"]["rx_rate"], "net_tx": snap["net"]["tx_rate"],
            "io_r": snap["io"]["r_rate"], "io_w": snap["io"]["w_rate"],
            "load1": snap["load"][0],
        }
        with self.lock:
            self.snap = snap
            self.ov = ov
            self.live.append(row)
        if now - self._last_metric >= 60:
            self._last_metric = now
            db.add_metric(row)
        return snap

    def _build_overview(self, snap):
        """Everything /api/overview needs, precomputed in the sampler thread.

        Doing the SSH log scan (or a `last` call) on the request path made the
        dashboard feel slow on 1-core boxes; it now runs at most once a minute.
        """
        from . import fail2ban as f2b, sshaudit
        data = dict(snap)
        data["ssh"] = sshaudit.summary()
        data["f2b"] = f2b.service_state()
        data["version"] = __import__("bkdashboard").__version__
        return data

    def _real_sample(self, now):
        total, idle, per = _cpu_times()
        ncpu = len(per) or self.ncpu
        prev = self._prev.get("cpu")
        dt = total - prev[0] if prev else 0
        di = idle - prev[1] if prev else 0
        cpu_pct = round(max(0.0, min(100.0, 100.0 * (dt - di) / dt)), 1) if dt > 0 else 0.0
        cores = []
        prev_per = prev[2] if prev and len(prev) > 2 else None
        for i, c in enumerate(per):
            if prev_per and i < len(prev_per):
                p = prev_per[i]
                d1 = c["total"] - p["total"]
                d2 = c["idle"] - p["idle"]
                cores.append(round(max(0.0, min(100.0, 100.0 * (d1 - d2) / d1)), 1) if d1 > 0 else 0.0)
            else:
                cores.append(0.0)
        self._prev["cpu"] = (total, idle, per)

        mem = _summary()
        load = [float(x) for x in read_text("/proc/loadavg").split()[:3]] or [0, 0, 0]
        uptime = float((read_text("/proc/uptime").split() or ["0"])[0] or 0)

        net = _netdev()
        nr = nt = 0
        ifaces = []
        prev_net = self._prev.get("net")
        elapsed = max(0.5, now - (self._prev_ts or now - 2))
        for name, v in net.items():
            prx = ptx = 0
            if prev_net and name in prev_net:
                prx, ptx = prev_net[name]["rx"], prev_net[name]["tx"]
            rxr = max(0, (v["rx"] - prx) / elapsed) if prx else 0
            txr = max(0, (v["tx"] - ptx) / elapsed) if ptx else 0
            nr += rxr
            nt += txr
            if name != "lo":
                ifaces.append({"name": name, "rx": v["rx"], "tx": v["tx"],
                               "rx_rate": round(rxr, 1), "tx_rate": round(txr, 1)})
        self._prev["net"] = net
        total_rx = sum(v["rx"] for k, v in net.items() if k != "lo")
        total_tx = sum(v["tx"] for k, v in net.items() if k != "lo")

        ds = _diskstats()
        prev_io = self._prev.get("io")
        devs = []
        io_r = io_w = 0
        for name, v in ds.items():
            pr = pw = 0
            if prev_io and name in prev_io:
                pr, pw = prev_io[name]["r"], prev_io[name]["w"]
            rr = max(0, (v["r"] - pr) / elapsed) if pr else 0
            ww = max(0, (v["w"] - pw) / elapsed) if pw else 0
            if v["r"] > 0 or v["w"] > 0:
                devs.append({"name": name, "r": v["r"], "w": v["w"],
                             "r_rate": round(rr, 1), "w_rate": round(ww, 1)})
            io_r += rr
            io_w += ww
        self._prev["io"] = ds
        self._prev_ts = now
        devs.sort(key=lambda x: x["r_rate"] + x["w_rate"], reverse=True)

        info = platform.uname()
        model = ""
        for line in read_text("/proc/cpuinfo").splitlines():
            if line.startswith("model name") or line.startswith("Model"):
                model = line.split(":", 1)[1].strip()
                break
        return {
            "ts": int(now),
            "host": {"hostname": info.node, "kernel": info.release, "arch": info.machine,
                     "os": _os_name(), "uptime": int(uptime)},
            "cpu": {"percent": cpu_pct, "cores": cores, "count": ncpu, "model": model or info.machine,
                    "load": load, "user": round(100.0 * (dt - di) / dt, 1) if dt else 0},
            "mem": mem,
            "load": load,
            "disks": _mounts(),
            "net": {"rx_rate": round(nr, 1), "tx_rate": round(nt, 1),
                    "rx_total": total_rx, "tx_total": total_tx, "ifaces": ifaces},
            "io": {"r_rate": round(io_r, 1), "w_rate": round(io_w, 1), "devs": devs[:8]},
            "conn": _conn_count(),
        }

    def _demo_sample(self, now):
        import math
        t = now / 7.0
        base = 8 + 12 * (math.sin(t) + 1) / 2 + random.random() * 6
        ncpu = 1
        mem = {
            "total": 200 * 1024 * 1024, "used": int(110 * 1024 * 1024 + random.random() * 8e6),
            "avail": 0, "free": 0, "buffers": 0, "cached": 0,
            "swap_total": 0, "swap_used": 0, "percent": 0,
        }
        mem["percent"] = round(mem["used"] * 100.0 / mem["total"], 1)
        mem["avail"] = mem["total"] - mem["used"]
        elapsed = max(0.5, now - (self._prev_ts or now - 2))
        net = {"rx_rate": round(abs(math.sin(t)) * 90000 + random.random() * 2000, 1),
               "tx_rate": round(abs(math.cos(t * 0.7)) * 40000, 1),
               "rx_total": int(now - self.started_at) * 9000 % 999999999,
               "tx_total": int(now - self.started_at) * 4000 % 999999999,
               "ifaces": [{"name": "eth0", "rx": 123456789, "tx": 98765432,
                           "rx_rate": 51200.0, "tx_rate": 12800.0}]}
        self._prev_ts = now
        return {
            "ts": int(now),
            "host": {"hostname": "demo-host", "kernel": "6.1.0-demo", "arch": "x86_64",
                     "os": "Debian GNU/Linux 12 (demo)", "uptime": 86400 * 3 + int(now % 3600)},
            "cpu": {"percent": round(base, 1), "cores": [round(base + random.random() * 5, 1)],
                    "count": ncpu, "model": "Demo vCPU (1 core)", "load": [round(base / 40, 2), 0.28, 0.2],
                    "user": round(base - 3, 1)},
            "mem": mem,
            "load": [round(base / 40, 2), 0.28, 0.2],
            "disks": [{"device": "/dev/vda1", "mount": "/", "fstype": "ext4",
                       "total": 20 * 1024 ** 3, "used": int(6.4 * 1024 ** 3),
                       "free": 13 * 1024 ** 3, "percent": 32.7}],
            "net": net,
            "io": {"r_rate": round(abs(math.sin(t * 1.3)) * 2.2e5, 1),
                   "w_rate": round(abs(math.cos(t * 0.9)) * 9e4, 1),
                   "devs": [{"name": "vda", "r": 1234567890, "w": 987654321,
                             "r_rate": 204800.0, "w_rate": 81920.0}]},
            "conn": {"established": 12, "listen": 6},
        }

    # ---------------- readers ----------------
    def overview(self):
        with self.lock:
            data = dict(self.ov) if self.ov else None
        if not data:
            self.sample()
            with self.lock:
                data = dict(self.ov)
        data["panel"] = {
            "version": data.get("version") or __import__("bkdashboard").__version__,
            "pid": os.getpid(),
            "uptime": int(time.time()) - self.started_at,
            "rss": _self_rss(),
            "started": self.started_at,
        }
        return data

    def procs(self, sort="cpu", limit=50, query=""):
        if self.demo:
            return self._demo_procs(sort, limit, query)
        pids = [int(p) for p in os.listdir("/proc") if p.isdigit()] if os.path.isdir("/proc") else []
        total, idle, _per = _cpu_times()
        dt = total - self._prev_total if self._prev_total else 0
        ncpu = self.ncpu
        rows = []
        newprev = {}
        ql = query.lower()
        for pid in pids:
            d = _proc_detail(pid, dt, ncpu)
            if not d:
                continue
            ticks = d["ticks"]
            old = self._proc_prev.get(pid)
            pct = 0.0
            if old is not None and dt > 0 and ticks >= old:
                pct = 100.0 * (ticks - old) / dt * ncpu
            elif old is not None and dt > 0:
                pct = 0.0
            d["cpu"] = round(min(pct, 100.0 * ncpu), 1)
            newprev[pid] = ticks
            if ql and ql not in d["name"].lower() and ql not in d["cmd"].lower():
                continue
            rows.append(d)
        self._proc_prev = newprev
        self._prev_total = total
        key = {"cpu": lambda x: x["cpu"], "mem": lambda x: x["rss"]}.get(sort, lambda x: x["cpu"])
        rows.sort(key=key, reverse=True)
        return {"total": len(rows), "rows": rows[:max(1, min(limit, 500))]}

    def _demo_procs(self, sort, limit, query):
        names = [("nginx", "www-data", "nginx: worker process"), ("python3", "root", "python3 /opt/bkdashboard/bkdashboard/main.py serve"),
                 ("sshd", "root", "sshd: root@pts/0"), ("systemd", "root", "/sbin/init"),
                 ("cron", "root", "/usr/sbin/cron -f"), ("fail2ban", "root", "fail2ban-server -xf start"),
                 ("sing-box", "root", "/usr/local/bin/sing-box run -c /etc/sing-box/config.json"),
                 ("bash", "root", "-bash"), ("mysql", "mysql", "/usr/sbin/mysqld")]
        rows = []
        for i, (n, u, c) in enumerate(names):
            rows.append({"pid": 100 + i * 37, "ppid": 1, "name": n, "user": u, "state": "S",
                         "threads": 1, "rss": (6 + i * 3) * 1024 * 1024,
                         "cpu": round(max(0.0, 9.5 - i * 1.1), 1), "start": i * 100, "cmd": c})
        ql = query.lower()
        if ql:
            rows = [r for r in rows if ql in r["name"] or ql in r["cmd"]]
        rows.sort(key=lambda x: x["cpu"] if sort == "cpu" else x["rss"], reverse=True)
        return {"total": len(rows), "rows": rows[:limit]}

    def live_rows(self):
        with self.lock:
            return list(self.live)

    def history(self, hours=6):
        since = int(time.time()) - int(hours) * 3600
        rows = db.q("SELECT * FROM metrics WHERE ts>=? ORDER BY ts", (since,))
        return [dict(r) for r in rows]

    def kill(self, pid, sig=15):
        if pid <= 1 or pid == os.getpid():
            raise ValueError("拒绝操作该进程")
        os.kill(pid, sig)


def _os_name():
    txt = read_text("/etc/os-release")
    for line in txt.splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return platform.system() + " " + platform.release()


def _conn_count():
    est = 0
    listen = 0
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        for line in read_text(fn).splitlines()[1:]:
            f = line.split()
            if len(f) < 4:
                continue
            st = f[3]
            if st == "01":
                est += 1
            elif st == "0A":
                listen += 1
    return {"established": est, "listen": listen}


def _self_rss():
    for line in read_text("/proc/self/status").splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) * 1024
    return 0


SYS = SysInfo()
