"""Offline IP geolocation (ip2region xdb), stdlib only.

The xdb reader below is a trimmed copy of the official ip2region Python
binding (https://github.com/lionsoul2014/ip2region, Apache-2.0) so the panel
keeps its "no third-party packages" rule. Only the read path is kept: file
handle + vector-index cache, which costs ~512 KB of RAM per database instead
of loading 11 MB / 37 MB into memory.

Region strings in xdb v3 look like:

    中国|江苏省|南京市|南京新锋信息|CN
    United States|California|Mountain View|Google LLC|US

so the fields are country / province / city / isp / country-code.
"""

import ipaddress
import io
import os
import threading

# --- xdb layout constants (from the official binding) -------------------------
# one place for the file names: geo.py builds its download list from here
DB_NAMES = {4: "ip2region_v4.xdb", 6: "ip2region_v6.xdb"}

HEADER_LENGTH = 256
VECTOR_ROWS = 256
VECTOR_COLS = 256
VECTOR_SIZE = 8
VECTOR_LENGTH = VECTOR_ROWS * VECTOR_COLS * VECTOR_SIZE


def _u32(buf, off):
    return (buf[off] & 0xFF) | ((buf[off + 1] << 8) & 0xFF00) \
        | ((buf[off + 2] << 16) & 0xFF0000) | ((buf[off + 3] << 24) & 0xFF000000)


def _u16(buf, off):
    return (buf[off] & 0xFF) | ((buf[off + 1] << 8) & 0xFF00)


class _V4:
    name = "IPv4"
    byte_num = 4
    index_size = 14

    @staticmethod
    def sub_compare(ip1, buff, offset):
        # the index stores IPv4 little-endian, the input is big-endian
        j = offset + len(ip1) - 1
        for i in range(len(ip1)):
            a, b = ip1[i], buff[j]
            if a < b:
                return -1
            if a > b:
                return 1
            j -= 1
        return 0


class _V6:
    name = "IPv6"
    byte_num = 16
    index_size = 38

    @staticmethod
    def sub_compare(ip1, buff, offset):
        ip2 = buff[offset:offset + len(ip1)]
        if ip1 > ip2:
            return 1
        if ip1 < ip2:
            return -1
        return 0


VERSIONS = {4: _V4, 6: _V6}


class XdbReader:
    """One open xdb file. Not thread safe on its own; GeoIP serialises access."""

    def __init__(self, path):
        self.path = path
        self.version = None
        self.created = 0
        self.handle = io.open(path, "rb")
        head = self.handle.read(HEADER_LENGTH)
        if len(head) < HEADER_LENGTH:
            raise ValueError("xdb 文件头不完整")
        struct_ver = _u16(head, 0)
        self.created = _u32(head, 4)
        ip_ver = _u16(head, 16) if struct_ver >= 3 else 4
        self.version = VERSIONS.get(ip_ver)
        if self.version is None:
            raise ValueError("不支持的 xdb IP 版本：%s" % ip_ver)
        self.handle.seek(HEADER_LENGTH)
        self.vector = self.handle.read(VECTOR_LENGTH)
        if len(self.vector) < VECTOR_LENGTH:
            raise ValueError("xdb 向量索引不完整")

    def search(self, ip):
        try:
            raw = ipaddress.ip_address(ip).packed
        except ValueError:
            return ""
        if len(raw) != self.version.byte_num:
            return ""
        idx = raw[0] * VECTOR_COLS * VECTOR_SIZE + raw[1] * VECTOR_SIZE
        s_ptr = _u32(self.vector, idx)
        e_ptr = _u32(self.vector, idx + 4)
        if s_ptr == 0 or e_ptr == 0:
            return ""
        size = self.version.index_size
        n = len(raw)
        low, high = 0, int((e_ptr - s_ptr) / size)
        d_len = d_ptr = 0
        while low <= high:
            mid = (low + high) >> 1
            self.handle.seek(int(s_ptr + mid * size))
            buff = self.handle.read(size)
            if len(buff) < size:
                return ""
            if self.version.sub_compare(raw, buff, 0) < 0:
                high = mid - 1
            elif self.version.sub_compare(raw, buff, n) > 0:
                low = mid + 1
            else:
                d_len = _u16(buff, n * 2)
                d_ptr = _u32(buff, n * 2 + 2)
                break
        if d_len == 0:
            return ""
        self.handle.seek(d_ptr)
        return self.handle.read(d_len).decode("utf-8", "replace")

    def close(self):
        try:
            self.handle.close()
        except Exception:
            pass


class GeoIP:
    """Lazy, thread-safe access to the v4/v6 databases under one directory."""

    def __init__(self, directory):
        self.dir = directory
        self._lock = threading.Lock()
        self._readers = {}
        self._failed = {}

    # ---- database files ----
    def files(self):
        return {ver: os.path.join(self.dir, name) for ver, name in DB_NAMES.items()}

    def status(self):
        out = {}
        for ver, path in self.files().items():
            item = {"path": path, "installed": os.path.isfile(path), "size": 0}
            if item["installed"]:
                try:
                    item["size"] = os.path.getsize(path)
                except OSError:
                    pass
            out["v%d" % ver] = item
        return out

    def installed(self):
        return any(v["installed"] for v in self.status().values())

    def _reader(self, ver):
        with self._lock:
            if ver in self._readers:
                return self._readers[ver]
            if self._failed.get(ver):
                return None
            path = self.files()[ver]
            if not os.path.isfile(path):
                self._failed[ver] = "missing"
                return None
            try:
                r = XdbReader(path)
            except Exception as e:           # corrupt file, unreadable, ...
                self._failed[ver] = str(e)
                return None
            self._readers[ver] = r
            return r

    def forget(self):
        """Drop open handles (call after replacing a database file)."""
        with self._lock:
            for r in self._readers.values():
                r.close()
            self._readers.clear()
            self._failed.clear()

    # ---- lookup ----
    def lookup(self, ip):
        """Return a dict; `found` is False when no database could answer."""
        try:
            ver = ipaddress.ip_address(ip).version
        except ValueError:
            return {"ip": ip, "found": False, "error": "无效的 IP 地址"}
        r = self._reader(ver)
        if r is None:
            return {"ip": ip, "found": False, "version": ver,
                    "error": "未安装 IPv%d 归属地库" % ver}
        region = r.search(ip)
        if not region:
            return {"ip": ip, "found": False, "version": ver, "region": "",
                    "error": "库中无此 IP"}
        parts = (region.split("|") + ["", "", "", "", ""])[:5]
        country, province, city, isp, cc = [p.strip() for p in parts]
        return {
            "ip": ip, "found": True, "version": ver, "region": region,
            "country": country, "province": province, "city": city,
            "isp": isp, "cc": cc,
        }

    # placeholders the database uses for "no data" / reserved ranges
    BLANK = {"0", "Reserved", "内网IP", "未知", ""}

    def path_of(self, ip):
        """Human readable "国家 / 省 / 市"; empty when nothing is known."""
        d = self.lookup(ip)
        if not d.get("found"):
            return ""
        bits = [d.get("country") or "", d.get("province") or "", d.get("city") or ""]
        out = [b for b in bits if b and b not in self.BLANK]
        return " / ".join(out)
