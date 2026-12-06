"""About page data: project links plus README.md, GitHub first, local fallback.

Fetching on the server keeps the browser from needing raw.githubusercontent.com
(which is often unreachable from mainland networks); the packaged README.md is
used when the fetch fails, so the page is never empty.
"""

import os
import time
import urllib.request

from . import __version__, conf

REPO = "https://github.com/QsSama-W/BKDashboard"
PROFILE = "https://github.com/QsSama-W"
RAW = "https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/README.md"
TTL = 600

_cache = {"ts": 0.0, "text": "", "source": ""}


def _local_readme():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for path in (os.path.join(conf.HOME, "README.md"), os.path.join(root, "README.md")):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read(), path
        except OSError:
            continue
    return "", ""


def readme():
    now = time.time()
    if _cache["text"] and now - _cache["ts"] < TTL:
        return _payload()
    text, source = "", ""
    try:
        req = urllib.request.Request(RAW, headers={"User-Agent": "BKDashboard"})
        with urllib.request.urlopen(req, timeout=10) as r:
            text = r.read(512 * 1024).decode("utf-8", "replace")
        source = "github"
    except Exception:
        text, _ = _local_readme()
        source = "local" if text else ""
    if text:
        _cache.update({"ts": now, "text": text, "source": source})
    return _payload()


def _payload():
    return {"version": __version__, "repo": REPO, "profile": PROFILE,
            "source": _cache["source"], "readme": _cache["text"],
            "fetched": int(_cache["ts"])}
