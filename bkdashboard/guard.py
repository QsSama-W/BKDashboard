"""Detect already-installed hosting panels; refuse to install on top of them."""

import os
import shutil
import subprocess

PANELS = [
    {"name": "宝塔面板 / aaPanel", "cmd": ["bt"], "paths": ["/www/server/panel"],
     "ports": [8888, 888], "proc": ["BT-Panel"]},
    {"name": "1Panel", "cmd": ["1pctl"], "paths": ["/usr/local/1panel", "/opt/1panel", "/etc/1panel"],
     "ports": [15321, 8080], "proc": []},
    {"name": "AMH", "cmd": ["amh"], "paths": ["/usr/local/amh", "/home/amh"], "ports": [8888], "proc": []},
    {"name": "小皮面板 phpstudy", "cmd": ["xp"], "paths": ["/usr/local/phpstudy", "/www/server/phpstudy"],
     "ports": [9080], "proc": []},
    {"name": "WDCP", "cmd": ["wdcp"], "paths": ["/www/wdlinux/wdcp"], "ports": [8080], "proc": []},
    {"name": "EasyPanel", "cmd": ["easypanel"], "paths": ["/usr/local/easypanel"], "ports": [3000], "proc": []},
    {"name": "Webmin", "cmd": ["webmin"], "paths": ["/etc/webmin"], "ports": [10000], "proc": []},
    {"name": "Cockpit", "cmd": ["cockpit-bridge"], "paths": ["/usr/lib/cockpit", "/usr/share/cockpit"],
     "ports": [9090], "proc": []},
    {"name": "VestaCP", "paths": ["/usr/local/vesta"], "ports": [8083], "cmd": []},
    {"name": "HestiaCP", "cmd": ["v-add-user"], "paths": ["/usr/local/hestia"], "ports": [8083], "proc": []},
    {"name": "ISPConfig", "paths": ["/usr/local/ispconfig"], "ports": [8080], "cmd": []},
    {"name": "Plesk", "cmd": ["plesk"], "paths": ["/opt/psa", "/usr/local/psa"], "ports": [8443], "proc": []},
    {"name": "DirectAdmin", "paths": ["/usr/local/directadmin"], "ports": [2222], "cmd": []},
    {"name": "CWP", "paths": ["/usr/local/cwpsrv"], "ports": [2030, 2087], "cmd": []},
    {"name": "Ajenti", "cmd": ["ajenti"], "paths": ["/etc/ajenti"], "ports": [8000], "proc": []},
    {"name": "CloudPanel", "cmd": ["clpctl"], "paths": ["/home/clp"], "ports": [8443], "proc": []},
    {"name": "Nginx Proxy Manager", "paths": ["/opt/nginx-proxy-manager", "/data/nginx"],
     "ports": [8181], "cmd": []},
    {"name": "RunCloud", "paths": ["/etc/runcloud"], "ports": [], "cmd": []},
    {"name": "Froxlor", "paths": ["/var/www/froxlor"], "ports": [], "cmd": []},
    {"name": "Baota Windows 残留", "paths": ["/www/server/panel/BT-Panel.exe"], "ports": [], "cmd": []},
]


def listening_ports():
    ports = set()
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(fn, "r") as f:
                lines = f.read().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 4 or parts[3] != "0A":
                continue
            try:
                ports.add(int(parts[1].split(":")[1], 16))
            except (IndexError, ValueError):
                continue
    return ports


def processes():
    names = set()
    if not os.path.isdir("/proc"):
        return names
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % pid, "r") as f:
                names.add(f.read().strip())
        except OSError:
            continue
    return names


def find(ports=None, procs=None):
    ports = listening_ports() if ports is None else ports
    procs = processes() if procs is None else procs
    hits = []
    for p in PANELS:
        reasons = []
        for cmd in p.get("cmd", []):
            if shutil.which(cmd):
                reasons.append("命令 %s 存在" % cmd)
        for path in p.get("paths", []):
            if os.path.exists(path):
                reasons.append("目录 %s 存在" % path)
        for port in p.get("ports", []):
            if port in ports:
                reasons.append("端口 %d 正在监听" % port)
        for proc in p.get("proc", []):
            if proc in procs:
                reasons.append("进程 %s 运行中" % proc)
        if reasons:
            hits.append({"name": p["name"], "reasons": reasons})
    return hits


def panel_running(name):
    try:
        out = subprocess.run(["systemctl", "is-active", name], capture_output=True,
                             text=True, timeout=5).stdout.strip()
        return out == "active"
    except Exception:
        return False
