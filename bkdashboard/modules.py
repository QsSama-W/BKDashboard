"""User extension modules: drop a .py file into <home>/modules/.

Contract:
    NAME  = "模块名称"           # optional
    MENU  = "扩展"               # optional nav group hint
    DESC  = "说明"               # optional
    UI    = "ui/xxx.html"        # optional page, relative to <home>/modules/
    def setup():                 # optional, called at import
        from bkdashboard.web import route   # register extra /api/... routes

Module tables should use their own prefix; upgrades never touch this directory.
"""

import hashlib
import importlib.util
import os
import re
import shutil
import tarfile
import tempfile
import time
import traceback
import zipfile

from . import conf

LOADED = []
SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
# a module file name must survive load_all() (which skips leading "_") and be a
# safe path component
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MAX_UPLOAD = 5 * 1024 * 1024
ALLOWED_EXT = {".py", ".html", ".md", ".json", ".txt"}
UI_DIR = "ui"


class ModuleError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.msg = msg
        self.code = code


def _ui_path(stem):
    return os.path.join(conf.MODULE_DIR, "ui", stem + ".html")


def _drop_routes():
    """Reloading must retire the previous handlers, otherwise the first match wins."""
    from . import web
    web.ROUTES[:] = [r for r in web.ROUTES
                     if not getattr(r["fn"], "__module__", "").startswith("bkmod_")]


def load_all():
    del LOADED[:]
    _drop_routes()
    if not os.path.isdir(conf.MODULE_DIR):
        return LOADED
    for fn in sorted(os.listdir(conf.MODULE_DIR)):
        if not fn.endswith(".py") or fn.startswith("_"):
            continue
        path = os.path.join(conf.MODULE_DIR, fn)
        name = "bkmod_" + fn[:-3]
        item = {"file": fn, "name": fn[:-3], "desc": "", "menu": "", "ok": False,
                "error": "", "ui": "", "group": "扩展", "slug": fn[:-3]}
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            item["name"] = getattr(mod, "NAME", item["name"])
            item["desc"] = getattr(mod, "DESC", "")
            item["group"] = getattr(mod, "MENU", "") or "扩展"
            item["menu"] = item["group"]
            ui = getattr(mod, "UI", "") or (
                "ui/%s.html" % fn[:-3] if os.path.isfile(_ui_path(fn[:-3])) else "")
            if ui and os.path.isfile(os.path.join(conf.MODULE_DIR, ui)):
                item["ui"] = ui.replace("\\", "/")
            if hasattr(mod, "setup"):
                mod.setup()
            item["ok"] = True
        except Exception as e:
            item["error"] = "%s: %s" % (e.__class__.__name__, e)
            item["trace"] = traceback.format_exc()[-800:]
        LOADED.append(item)
    return LOADED


def listing():
    return LOADED


def page(slug):
    """Absolute path of a loaded module's UI html, or None (traversal-safe)."""
    if not slug or not SAFE_NAME.match(slug):
        return None
    root = os.path.realpath(os.path.join(conf.MODULE_DIR, "ui"))
    for item in LOADED:
        if item.get("slug") != slug or not item.get("ui"):
            continue
        rel = item["ui"].lstrip("/")
        path = os.path.realpath(os.path.join(conf.MODULE_DIR, rel))
        if path.startswith(root + os.sep) and os.path.isfile(path):
            return path
    return None


# ---------------- install / remove / toggle ----------------
def _backup_dir():
    d = os.path.join(conf.BACKUP_DIR, "modules-%s" % time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(d, exist_ok=True)
    return d


def _backup(slug):
    """Keep the files we are about to replace, so a bad plugin is one step away."""
    moved = []
    dst = _backup_dir()
    for path in (os.path.join(conf.MODULE_DIR, slug + ".py"),
                 os.path.join(conf.MODULE_DIR, UI_DIR, slug + ".html")):
        if os.path.isfile(path):
            shutil.copy2(path, os.path.join(dst, os.path.basename(path)))
            moved.append(path)
    return dst, moved


def _check_slug(slug):
    s = str(slug or "").strip()
    if not SLUG_RE.match(s):
        raise ModuleError("插件名只能包含字母、数字、点、下划线、连字符，且以字母或数字开头")
    if s in ("ui", "data", "__pycache__"):
        raise ModuleError("插件名不能是 %s" % s)
    return s


def install_py(filename, data):
    """Install a single .py module from raw bytes."""
    if not filename.endswith(".py"):
        raise ModuleError("单文件插件必须是 .py")
    slug = _check_slug(filename[:-3])
    if len(data) > MAX_UPLOAD:
        raise ModuleError("文件过大（%d 字节，上限 %d）" % (len(data), MAX_UPLOAD))
    if b"\x00" in data[:4096]:
        raise ModuleError("文件看起来不是文本")
    os.makedirs(conf.MODULE_DIR, exist_ok=True)
    dst = os.path.join(conf.MODULE_DIR, slug + ".py")
    if os.path.isfile(dst):
        _backup(slug)
    tmp = dst + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dst)
    try:
        os.chmod(dst, 0o644)
    except OSError:
        pass
    return {"slug": slug, "files": [dst], "kind": "py"}


def install_zip(data, sha256=""):
    """Install a packaged module: <slug>.py plus optional ui/<slug>.html."""
    if len(data) > MAX_UPLOAD:
        raise ModuleError("压缩包过大（%d 字节，上限 %d）" % (len(data), MAX_UPLOAD))
    if sha256:
        got = hashlib.sha256(data).hexdigest()
        if got.lower() != str(sha256).lower():
            raise ModuleError("sha256 校验失败：期望 %s，实际 %s" % (sha256, got))
    tmp = tempfile.mkdtemp(prefix="modzip-")
    try:
        zp = os.path.join(tmp, "p.zip")
        with open(zp, "wb") as f:
            f.write(data)
        try:
            zf = zipfile.ZipFile(zp)
        except zipfile.BadZipFile:
            raise ModuleError("不是有效的 zip 文件")
        with zf:
            names = [i.filename for i in zf.infolist() if not i.is_dir()]
            if not names:
                raise ModuleError("压缩包是空的")
            total = sum(i.file_size for i in zf.infolist())
            if total > MAX_UPLOAD * 4:
                raise ModuleError("解压后过大（%d 字节）" % total)
            entries = []
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise ModuleError("压缩包里有越界路径：%s" % name)
                parts = name.split("/")
                if os.path.splitext(parts[-1])[1].lower() not in ALLOWED_EXT:
                    raise ModuleError("不允许的文件类型：%s" % name)
                entries.append((parts, info))
            # a zip downloaded from a repository usually wraps everything in one
            # top level directory (repo-main/...): peel it off, but only when
            # every nested path really sits under that single directory
            tops = {p[0] for p, _ in entries if len(p) > 1}
            if len(tops) == 1 and UI_DIR not in tops:
                entries = [(p[1:] if len(p) > 1 else p, i) for p, i in entries]
            # shape check runs on the peeled paths: <slug>.py and ui/<slug>.html
            for parts, _ in entries:
                if len(parts) > 2 or (len(parts) == 2 and parts[0] != UI_DIR):
                    raise ModuleError("压缩包结构不对（只允许 <名>.py 与 ui/<名>.html）：%s" % "/".join(parts))
            pys = [p for p, _ in entries if len(p) == 1 and p[0].endswith(".py")]
            if len(pys) != 1:
                raise ModuleError("压缩包里必须恰好有一个顶层 .py（当前 %d 个）" % len(pys))
            slug = _check_slug(pys[0][0][:-3])
            for parts, _ in entries:
                if len(parts) == 2 and parts[1] != slug + ".html":
                    raise ModuleError("ui/ 下只能是 %s.html，发现 %s" % (slug, parts[1]))
            os.makedirs(conf.MODULE_DIR, exist_ok=True)
            os.makedirs(os.path.join(conf.MODULE_DIR, UI_DIR), exist_ok=True)
            _backup(slug)
            written = []
            for parts, info in entries:
                target = os.path.join(conf.MODULE_DIR, *parts)
                base = os.path.realpath(os.path.dirname(target))
                root = os.path.realpath(conf.MODULE_DIR)
                if not (base == root or base.startswith(root + os.sep)):
                    raise ModuleError("路径越界：%s" % "/".join(parts))
                with zf.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                try:
                    os.chmod(target, 0o644)
                except OSError:
                    pass
                written.append(target)
            return {"slug": slug, "files": written, "kind": "zip",
                    "sha256": hashlib.sha256(data).hexdigest()}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def toggle(slug, enabled):
    slug = _check_slug(slug)
    src = os.path.join(conf.MODULE_DIR, slug + ".py")
    off = src + ".disabled"
    if enabled:
        if os.path.isfile(src):
            raise ModuleError("插件已启用")
        if not os.path.isfile(off):
            raise ModuleError("找不到插件文件")
        os.replace(off, src)
        return {"slug": slug, "enabled": True, "file": src}
    if not os.path.isfile(src):
        raise ModuleError("插件未启用或不存在")
    os.replace(src, off)
    return {"slug": slug, "enabled": False, "file": off}


def remove(slug, keep_ui=False):
    slug = _check_slug(slug)
    paths = [os.path.join(conf.MODULE_DIR, slug + ".py"),
             os.path.join(conf.MODULE_DIR, slug + ".py.disabled")]
    ui = os.path.join(conf.MODULE_DIR, UI_DIR, slug + ".html")
    if os.path.isfile(ui) and not keep_ui:
        paths.append(ui)
    existed = [p for p in paths if os.path.isfile(p)]
    if not existed:
        raise ModuleError("找不到插件 %s" % slug, 404)
    backup, _ = _backup(slug)
    for p in existed:
        try:
            os.remove(p)
        except OSError as e:
            raise ModuleError("删除失败：%s" % e, 500)
    return {"slug": slug, "removed": existed, "backup": backup}


def disabled_list():
    out = []
    if not os.path.isdir(conf.MODULE_DIR):
        return out
    for fn in sorted(os.listdir(conf.MODULE_DIR)):
        if fn.endswith(".py.disabled"):
            out.append(fn[:-len(".py.disabled")])
    return out


def inventory():
    """Installed + disabled modules with their file state."""
    rows = []
    seen = set()
    for item in LOADED:
        slug = item.get("slug", "")
        seen.add(slug)
        path = os.path.join(conf.MODULE_DIR, slug + ".py")
        rows.append({
            "slug": slug, "name": item.get("name", slug), "desc": item.get("desc", ""),
            "group": item.get("group", "扩展"), "ui": item.get("ui", ""),
            "ok": item.get("ok", False), "error": item.get("error", ""),
            "enabled": True, "size": os.path.getsize(path) if os.path.isfile(path) else 0,
        })
    for slug in disabled_list():
        if slug in seen:
            continue
        path = os.path.join(conf.MODULE_DIR, slug + ".py.disabled")
        rows.append({
            "slug": slug, "name": slug, "desc": "（已停用）", "group": "扩展", "ui": "",
            "ok": False, "error": "", "enabled": False,
            "size": os.path.getsize(path) if os.path.isfile(path) else 0,
        })
    return rows
