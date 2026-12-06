"""File manager backend (root-scoped, bounded reads)."""

import os
import shutil
import stat

try:
    import grp
    import pwd
except ImportError:  # non-unix dev host
    grp = pwd = None

from . import conf

MAX_EDIT = 512 * 1024
MAX_LIST = 2000
PROTECTED = {os.path.realpath(conf.CONFIG_PATH), os.path.realpath(conf.DB_PATH)}
DENY_DIRS = ("/proc/sysrq-trigger", "/proc/kcore", "/dev/mem")


def real(path):
    p = os.path.abspath(path or "/")
    rp = os.path.realpath(p)
    if rp in PROTECTED:
        raise ValueError("该文件受面板保护，不允许通过文件管理器访问")
    for d in DENY_DIRS:
        if rp == d or rp.startswith(d + "/"):
            raise ValueError("该路径被系统保护")
    return rp


def _owner(st):
    u = str(st.st_uid)
    g = str(st.st_gid)
    if pwd:
        try:
            u = pwd.getpwuid(st.st_uid).pw_name
        except Exception:
            pass
    if grp:
        try:
            g = grp.getgrgid(st.st_gid).gr_name
        except Exception:
            pass
    return u, g


def listing(path="/"):
    rp = real(path)
    if not os.path.isdir(rp):
        raise ValueError("不是目录")
    rows = []
    total = 0
    try:
        with os.scandir(rp) as it:
            for e in it:
                total += 1
                if len(rows) >= MAX_LIST:
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                is_dir = e.is_dir(follow_symlinks=False)
                u, g = _owner(st)
                rows.append({
                    "name": e.name, "path": os.path.join(rp, e.name), "dir": is_dir,
                    "link": e.is_symlink(), "size": st.st_size if not is_dir else 0,
                    "mtime": int(st.st_mtime), "mode": stat.filemode(st.st_mode),
                    "perm": oct(st.st_mode & 0o777)[2:].zfill(3), "user": u, "group": g,
                })
    except PermissionError:
        raise ValueError("无权限读取该目录")
    rows.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    parent = os.path.dirname(rp.rstrip("/")) or "/"
    total_bytes = 0
    free_bytes = 0
    statvfs = getattr(os, "statvfs", None)
    if statvfs:
        try:
            sv = statvfs(rp)
            total_bytes = sv.f_blocks * sv.f_frsize
            free_bytes = sv.f_bavail * sv.f_frsize
        except OSError:
            pass
    if not total_bytes:
        try:
            u = shutil.disk_usage(rp)
            total_bytes, free_bytes = u.total, u.free
        except OSError:
            pass
    return {"path": rp, "parent": parent, "total": total, "truncated": total > len(rows),
            "free": free_bytes, "size": total_bytes, "entries": rows,
            "writable": os.access(rp, os.W_OK)}


def read_text(path):
    rp = real(path)
    st = os.stat(rp)
    if stat.S_ISDIR(st.st_mode):
        raise ValueError("这是一个目录")
    if st.st_size > MAX_EDIT:
        raise ValueError("文件超过 %d KB，请下载后编辑" % (MAX_EDIT // 1024))
    try:
        with open(rp, "rb") as f:
            raw = f.read()
    except PermissionError:
        raise ValueError("无权限读取")
    if b"\x00" in raw[:2048]:
        raise ValueError("二进制文件，不支持在线编辑")
    return {"path": rp, "content": raw.decode("utf-8", "replace"),
            "size": st.st_size, "mtime": int(st.st_mtime),
            "mode": stat.filemode(st.st_mode), "perm": oct(st.st_mode & 0o777)[2:].zfill(3)}


def save_text(path, content, backup=True):
    rp = real(path)
    if os.path.isdir(rp):
        raise ValueError("目标是目录")
    os.makedirs(os.path.dirname(rp) or "/", exist_ok=True)
    if backup and os.path.exists(rp) and os.path.getsize(rp) < 8 * 1024 * 1024:
        try:
            shutil.copy2(rp, rp + ".bak")
        except OSError:
            pass
    tmp = rp + ".bk_tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    if os.path.exists(rp):
        try:
            shutil.copystat(rp, tmp)
        except OSError:
            pass
    os.replace(tmp, rp)
    return {"path": rp, "size": os.path.getsize(rp)}


def mkdir(path):
    rp = real(path)
    os.makedirs(rp, exist_ok=True)
    return {"path": rp}


def rename(src, dst):
    a, b = real(src), real(dst)
    if os.path.exists(b):
        raise ValueError("目标已存在")
    os.rename(a, b)
    return {"path": b}


def delete(path, recursive=False):
    rp = real(path)
    if rp in ("/", "/root", "/etc", "/usr", "/var", "/home", "/opt"):
        raise ValueError("拒绝删除系统关键目录")
    if os.path.isdir(rp) and not os.path.islink(rp):
        if recursive:
            shutil.rmtree(rp)
        else:
            os.rmdir(rp)
    else:
        os.remove(rp)
    return {"path": rp}


def chmod(path, mode):
    rp = real(path)
    m = int(str(mode), 8)
    os.chmod(rp, m)
    return {"path": rp, "perm": oct(m)[2:].zfill(3)}


def chown(path, user, group=None):
    if not pwd:
        raise ValueError("当前系统不支持 chown")
    rp = real(path)
    uid = pwd.getpwnam(user).pw_uid
    gid = grp.getgrnam(group).gr_gid if (group and grp) else -1
    os.chown(rp, uid, gid)
    return {"path": rp}


def upload_target(path, name):
    if not name or "/" in name or name in (".", ".."):
        raise ValueError("非法文件名")
    d = real(path)
    if not os.path.isdir(d):
        raise ValueError("目标不是目录")
    return os.path.join(d, name)


def disk_free(path):
    statvfs = getattr(os, "statvfs", None)
    if statvfs:
        try:
            sv = statvfs(path)
            return sv.f_bavail * sv.f_frsize
        except OSError:
            return 0
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0
