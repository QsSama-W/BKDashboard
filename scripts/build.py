"""Build dist tarball + manifest.json (stdlib only, works on any OS).

usage: python3 scripts/build.py ["release notes"]
"""

import datetime
import hashlib
import json
import os
import shutil
import sys
import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "dist")
ITEMS = ["bkdashboard", "web", "modules", "systemd", "docs", "VERSION", "bk", "install.sh", "uninstall.sh",
         "README.md", "PLAN.md"]
SKIP_DIRS = {"__pycache__", ".git", "data", "dist"}
SKIP_EXT = {".pyc", ".pyo"}


def version():
    with open(os.path.join(ROOT, "VERSION"), "r", encoding="utf-8") as f:
        return f.read().strip()


def _filter(ti):
    parts = ti.name.replace("\\", "/").split("/")
    if any(p in SKIP_DIRS for p in parts):
        return None
    if any(ti.name.endswith(ext) for ext in SKIP_EXT):
        return None
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = "root"
    base = os.path.basename(ti.name)
    if ti.isdir():
        ti.mode = 0o755
    elif base in ("bk", "install.sh", "uninstall.sh", "build.sh") or ti.name.endswith(".sh"):
        ti.mode = 0o755
    else:
        ti.mode = 0o644
    return ti


TEXT_EXT = {".py", ".js", ".css", ".html", ".json", ".md", ".sh", ".service", ".txt"}
TEXT_NAMES = {"bk", "VERSION", "install.sh", "uninstall.sh"}


def normalise_newlines():
    """Force LF everywhere: the package is deployed on Linux, and a CRLF
    shebang turns `bk` into `env: 'bash\r': No such file or directory`."""
    fixed = 0
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and d != "__pycache__"]
        for f in files:
            if f not in TEXT_NAMES and os.path.splitext(f)[1].lower() not in TEXT_EXT:
                continue
            path = os.path.join(base, f)
            with open(path, "rb") as fh:
                raw = fh.read()
            if b"\r\n" in raw:
                with open(path, "wb") as fh:
                    fh.write(raw.replace(b"\r\n", b"\n"))
                fixed += 1
    return fixed


def check_package(path):
    """Refuse to ship a package whose scripts carry CR in their shebang."""
    with tarfile.open(path, "r:gz") as tf:
        for m in tf.getmembers():
            base = os.path.basename(m.name)
            if not m.isfile() or base not in ("bk", "install.sh", "uninstall.sh"):
                continue
            head = tf.extractfile(m).read(64)
            if head.startswith(b"#!") and b"\r" in head.split(b"\n")[0]:
                sys.exit("CRLF shebang in %s - package rejected" % m.name)


def stamp_assets(ver):
    """Keep cache-busting query in index.html in sync with VERSION."""
    path = os.path.join(ROOT, "web", "index.html")
    with open(path, "r", encoding="utf-8") as f:
        html = f.read()
    import re
    html = re.sub(r"(app\.js\?v=)[^\"']*", r"\g<1>" + ver, html)
    html = re.sub(r"(style\.css\?v=)[^\"']*", r"\g<1>" + ver, html)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)


def main():
    ver = version()
    n = normalise_newlines()
    if n:
        print("normalised newlines in %d file(s)" % n)
    stamp_assets(ver)
    notes = sys.argv[1] if len(sys.argv) > 1 else "BKDashboard " + ver
    os.makedirs(OUT, exist_ok=True)
    name = "bkdashboard-%s.tar.gz" % ver
    path = os.path.join(OUT, name)
    if os.path.exists(path):
        os.remove(path)

    with tarfile.open(path, "w:gz") as tf:
        for item in ITEMS:
            src = os.path.join(ROOT, item)
            if os.path.exists(src):
                tf.add(src, arcname="./" + item, filter=_filter)

    check_package(path)
    data = open(path, "rb").read()
    sha = hashlib.sha256(data).hexdigest()
    manifest = {
        "version": ver,
        "date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "url": "https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/dist/" + name,
        "sha256": sha,
        "size": len(data),
        "notes": notes,
    }
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    # stable alias used by install.sh one-liner (versioned file keeps integrity)
    shutil.copyfile(path, os.path.join(OUT, "bkdashboard.tar.gz"))
    print("built", path, len(data), "bytes")
    print("alias", os.path.join(OUT, "bkdashboard.tar.gz"))
    print("sha256", sha)
    print("manifest", os.path.join(OUT, "manifest.json"))


if __name__ == "__main__":
    main()
