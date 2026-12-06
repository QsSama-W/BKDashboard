"""Region based access control for the panel.

Rule lives in data/config.json under "geo":

    {
      "enabled": true,
      "mode": "allow",                 # allow = only these regions, deny = everything but
      "regions": ["中国", "中国|某省"],
      "allow_ips": ["1.2.3.4", "10.0.0.0/8"],
      "bypass_private": true           # loopback / RFC1918 always pass
    }

A region entry is a path of at most three levels, separated by "|" (or "/" or
spaces): country | province | city. Matching is prefix based, so "中国" covers
every Chinese province and "中国|某省" covers one province only. The two-letter
country code from the database ("CN", "US") also matches the country level.

Because a wrong rule locks the operator out, applying one starts a countdown:
unless the change is confirmed in time it reverts by itself. `bk geo clear`
from SSH always works and is the way back in.
"""

import ipaddress
import os
import threading
import time

from . import conf
from . import geo_dict
from .geoip import DB_NAMES, HEADER_LENGTH, GeoIP

DB_DIR = os.path.join(conf.DATA_DIR, "geoip")
ROLLBACK_SECONDS = 120
# The countdown lives in a file, not in memory: `bk geo clear` runs in another
# process and must be able to cancel it, otherwise the panel would roll the
# old rule back in after the operator already let themselves in.
PENDING_PATH = os.path.join(conf.DATA_DIR, "geo-pending.json")

# mirrors tried in order when downloading the databases
DB_SOURCES = [
    "https://gh-proxy.com/https://raw.githubusercontent.com/lionsoul2014/ip2region/master/data/{name}",
    "https://cdn.jsdelivr.net/gh/lionsoul2014/ip2region@master/data/{name}",
    "https://fastly.jsdelivr.net/gh/lionsoul2014/ip2region@master/data/{name}",
    "https://raw.githubusercontent.com/lionsoul2014/ip2region/master/data/{name}",
]
MIN_DB_SIZE = 1024 * 1024

# sha256 of the database files this build was verified against. A downloaded
# file that matches one of these is trusted; anything else is still installed
# (the upstream project publishes new builds regularly) but reported as
# unverified, because a tampered database could relabel an attacker's address
# as an allowed region.
KNOWN_SHA256 = {
    "ip2region_v4.xdb": "a29fb3e8b204dfdf45b9bc082e12845b5eaac18cd467849d2888baa9fde383c8",
    "ip2region_v6.xdb": "1f0be1ffbbc3e4eeef10f354e01355f22f57ec649a496a17fd602539f3d384c1",
}

_geo = GeoIP(DB_DIR)
_lock = threading.Lock()
_watch_started = False


# ---------------- rule ----------------
def default_rule():
    return {"enabled": False, "mode": "allow", "regions": [], "allow_ips": [],
            "bypass_private": True}


def rule():
    cfg = conf.load().get("geo") or {}
    r = default_rule()
    for k in ("enabled", "mode", "regions", "allow_ips", "bypass_private"):
        if k in cfg:
            r[k] = cfg[k]
    r["enabled"] = bool(r["enabled"])
    r["mode"] = "deny" if r["mode"] == "deny" else "allow"
    r["regions"] = [str(x).strip() for x in (r["regions"] or []) if str(x).strip()]
    r["allow_ips"] = [str(x).strip() for x in (r["allow_ips"] or []) if str(x).strip()]
    r["bypass_private"] = bool(r["bypass_private"])
    return r


def _backup_rule(r):
    """Keep the previous rule next to the config, so a careless edit is one
    step away from being undone."""
    try:
        import json
        os.makedirs(conf.BACKUP_DIR, exist_ok=True)
        name = "geo-%s.json" % time.strftime("%Y%m%d-%H%M%S")
        with open(os.path.join(conf.BACKUP_DIR, name), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
        # keep the last 20 snapshots only
        snaps = sorted(x for x in os.listdir(conf.BACKUP_DIR) if x.startswith("geo-"))
        for old in snaps[:-20]:
            try:
                os.remove(os.path.join(conf.BACKUP_DIR, old))
            except OSError:
                pass
        return name
    except Exception:
        return ""


def _save_rule(r):
    conf.update(geo=r)


def normalise_region(text):
    """'中国 / 某省' -> '中国|某省'. Spaces are kept: "United States" is one
    level, so a space must not split it."""
    t = str(text or "").strip()
    for sep in ("/", "／", ">"):
        t = t.replace(sep, "|")
    parts = [p.strip() for p in t.split("|") if p.strip()]
    return "|".join(parts[:3])


def _match_path(want, info):
    have = [info.get("country") or "", info.get("province") or "", info.get("city") or ""]
    cc = (info.get("cc") or "").lower()
    if len(want) == 1:
        # a bare token matches the country, the country code, or a province/city
        token = want[0]
        if token.lower() == cc:
            return True
        return token == have[0] or token in have[1:]
    for i, part in enumerate(want):
        if i >= len(have):
            return False
        if i == 0 and part.lower() == cc:
            continue
        if have[i] != part:
            return False
    return True


def _match_region(entry, info):
    text = normalise_region(entry)
    if not text:
        return False
    if _match_path(text.split("|"), info):
        return True
    # "中国 某省" typed with a space instead of a separator
    if " " in text and "|" not in text:
        return _match_path([p for p in text.split(" ") if p], info)
    return False


def _ip_in_list(ip, entries):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for item in entries:
        try:
            if "/" in item:
                if addr in ipaddress.ip_network(item, strict=False):
                    return True
            elif addr == ipaddress.ip_address(item):
                return True
        except ValueError:
            continue
    return False


def _normalise(ip):
    """::ffff:a.b.c.d is really an IPv4 client seen through a dual stack
    socket; the databases are keyed by the real address."""
    ip = (ip or "").strip()
    if ip.startswith("::ffff:") and ip.count(".") == 3:
        return ip[7:]
    return ip


def _is_private(ip):
    try:
        addr = ipaddress.ip_address(_normalise(ip))
    except ValueError:
        return True                      # unparseable: never lock ourselves out
    return addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_unspecified


def check(ip):
    """Decide one request. Returns (allowed, reason)."""
    ip = _normalise(ip)
    r = rule()
    if not r["enabled"]:
        return True, "未启用"
    if r["bypass_private"] and _is_private(ip):
        return True, "内网/本机放行"
    if _ip_in_list(ip, r["allow_ips"]):
        return True, "白名单"
    info = _geo.lookup(ip)
    if not info.get("found"):
        # unknown address: allow in deny mode, block in allow mode
        return (r["mode"] == "deny"), "无法识别归属地"
    hit = any(_match_region(e, info) for e in r["regions"])
    if r["mode"] == "allow":
        return (hit, "命中允许地区" if hit else "不在允许地区")
    return (not hit, "未命中禁止地区" if not hit else "命中禁止地区")


def allowed(ip):
    return check(ip)[0]


# ---------------- rollback countdown ----------------
def _read_pending():
    try:
        import json
        with open(PENDING_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("deadline"):
            return d
    except Exception:
        pass
    return None


def _write_pending(d):
    import json
    try:
        if d is None:
            if os.path.exists(PENDING_PATH):
                os.remove(PENDING_PATH)
            return
        tmp = PENDING_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, PENDING_PATH)
    except Exception:
        pass


def _start_watch():
    global _watch_started
    if _watch_started:
        return
    _watch_started = True
    threading.Thread(target=_watch, name="geo-watch", daemon=True).start()


def _watch():
    while True:
        time.sleep(3)
        with _lock:
            d = _read_pending()
            if not d or time.time() < d["deadline"]:
                continue
            old = d.get("rule")
            _write_pending(None)
        if old:
            _save_rule(old)
        try:
            from . import db
            db.log_event("system", "geo", "region rule auto-reverted (not confirmed)", {})
        except Exception:
            pass


def pending():
    d = _read_pending()
    if not d:
        return None
    return {"left": max(0, int(d["deadline"] - time.time())),
            "seconds": ROLLBACK_SECONDS}


def apply(new_rule, confirm_now=False):
    """Save a new rule. Without confirm_now it reverts after ROLLBACK_SECONDS."""
    clean = default_rule()
    clean["enabled"] = bool(new_rule.get("enabled"))
    clean["mode"] = "deny" if new_rule.get("mode") == "deny" else "allow"
    clean["regions"] = sorted({normalise_region(x) for x in (new_rule.get("regions") or [])
                               if normalise_region(x)})
    clean["allow_ips"] = [str(x).strip() for x in (new_rule.get("allow_ips") or []) if str(x).strip()]
    clean["bypass_private"] = bool(new_rule.get("bypass_private", True))
    old = rule()
    snap = _backup_rule(old)
    _save_rule(clean)
    with _lock:
        if confirm_now or not clean["enabled"]:
            _write_pending(None)
        else:
            _write_pending({"rule": old, "deadline": time.time() + ROLLBACK_SECONDS})
            _start_watch()
    return {"rule": clean, "pending": pending(), "backup": snap}


def confirm():
    with _lock:
        _write_pending(None)
    return {"rule": rule(), "pending": None}


def revert():
    with _lock:
        d = _read_pending()
        _write_pending(None)
    if d and d.get("rule"):
        _save_rule(d["rule"])
    return {"rule": rule(), "pending": None}


def clear():
    """Turn the restriction off immediately (the way back in)."""
    r = rule()
    snap = _backup_rule(r)
    r["enabled"] = False
    _save_rule(r)
    with _lock:
        _write_pending(None)
    return {"rule": r, "pending": None, "backup": snap}


def resume():
    """Called at boot: keep the countdown alive across a restart."""
    st = pending()
    if st:
        _start_watch()
    return st


# ---------------- database management ----------------
def db_status():
    out = _geo.status()
    for ver, path in _geo.files().items():
        key = "v%d" % ver
        name = DB_NAMES.get(ver, "")
        if out.get(key, {}).get("installed"):
            out[key]["sha256"] = _sha256(path)
            out[key]["verified"] = out[key]["sha256"] == KNOWN_SHA256.get(name)
    return out


def _sha256(path):
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def db_ready():
    return _geo.installed()


def lookup(ip):
    ip = _normalise(ip)
    return _geo.lookup(ip)


def region_text(ip):
    """'中国 / 某省 / 某市' for display."""
    return _geo.path_of(_normalise(ip))


def update_db(versions=(4, 6), on_progress=None):
    """Download the xdb files, trying each mirror. Returns a per-version report."""
    import urllib.request
    os.makedirs(DB_DIR, exist_ok=True)
    report = {}
    for ver in versions:
        name = DB_NAMES.get(ver)
        if not name:
            continue
        dest = os.path.join(DB_DIR, name)
        ok, err, used = False, "", ""
        for tpl in DB_SOURCES:
            url = tpl.format(name=name)
            tmp = dest + ".part"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "BKDashboard"})
                with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
                    while True:
                        chunk = r.read(262144)
                        if not chunk:
                            break
                        f.write(chunk)
                size = os.path.getsize(tmp)
                if size < MIN_DB_SIZE:
                    os.remove(tmp)
                    err = "文件过小（%d 字节）" % size
                    continue
                os.replace(tmp, dest)
                ok, used = True, url
                break
            except Exception as e:
                err = str(e)
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass
        item = {"ok": ok, "error": "" if ok else err, "source": used,
                "size": os.path.getsize(dest) if ok and os.path.exists(dest) else 0}
        if ok:
            import hashlib
            h = hashlib.sha256()
            with open(dest, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            item["sha256"] = h.hexdigest()
            item["verified"] = item["sha256"] == KNOWN_SHA256.get(name)
        report["v%d" % ver] = item
    _geo.forget()
    return report


# ---------------- region catalogue ----------------
# Continents follow geography; Russia and Cyprus sit where most lists put them.
# Hong Kong / Macao / Taiwan are listed under Asia as 中国香港 / 中国澳门 / 中国台湾,
# never inside the mainland tab.
CONTINENTS = [
    ("cn", "中国大陆"),
    ("asia", "亚洲"),
    ("europe", "欧洲"),
    ("africa", "非洲"),
    ("north_america", "北美洲"),
    ("south_america", "南美洲"),
    ("oceania", "大洋洲"),
    ("antarctica", "南极洲"),
]

CONTINENT_OF = {
    "asia": """Afghanistan Armenia Azerbaijan Bahrain Bangladesh Bhutan Brunei Darussalam Cambodia
        Cyprus Georgia India 印度 Indonesia Iran Iraq Israel Japan Jordan Kazakhstan Kuwait Kyrgyzstan
        Laos Lebanon Malaysia Maldives Mongolia Myanmar Nepal North Korea Oman Pakistan Palestine
        Philippines Qatar Saudi Arabia Singapore South Korea Sri Lanka Syria Tajikistan Thailand
        Timor-Leste Türkiye Turkmenistan United Arab Emirates Uzbekistan Viet Nam Yemen""",
    "europe": """Albania Andorra Austria Belarus Belgium Bosnia and Herzegovina Bulgaria Croatia Czechia
        Denmark Estonia Faroe Islands Finland France Germany Gibraltar Greece Guernsey Holy See
        Hungary Iceland Ireland Isle of Man Italy Jersey Kosovo Latvia Liechtenstein Lithuania
        Luxembourg Malta Moldova Monaco Montenegro Netherlands North Macedonia Norway Poland Portugal
        Romania Russia San Marino Serbia Slovakia Slovenia Spain Svalbard and Jan Mayen Sweden
        Switzerland Ukraine United Kingdom Åland""",
    "africa": """Algeria Angola Benin Botswana Burkina Faso Burundi Cabo Verde Cameroon
        Central African Republic Chad Comoros Congo Côte d'Ivoire DR Congo Djibouti Egypt
        Equatorial Guinea Eritrea Eswatini Ethiopia Gabon Gambia Ghana Guinea Guinea-Bissau Kenya
        Lesotho Liberia Libya Madagascar Malawi Mali Mauritania Mauritius Mayotte Morocco
        Mozambique Namibia Niger Nigeria Réunion Rwanda Sao Tome and Principe Senegal Seychelles
        Sierra Leone Somalia South Africa South Sudan Sudan Tanzania Togo Tunisia Uganda Zambia
        Zimbabwe""",
    "north_america": """Anguilla Antigua and Barbuda Aruba Bahamas Barbados Belize Bermuda
        British Virgin Islands Canada Caribbean Netherlands Cayman Islands Costa Rica Cuba Curaçao
        Dominica Dominican Republic El Salvador Greenland Grenada Guadeloupe Guatemala Haiti
        Honduras Jamaica Martinique Mexico Montserrat Nicaragua Panama Puerto Rico Saint Barthélemy
        Saint Kitts and Nevis Saint Lucia Saint Martin Saint Pierre and Miquelon
        Saint Vincent and the Grenadines Sint Maarten Trinidad and Tobago Turks and Caicos Islands
        United States United States Virgin Islands 美国""",
    "south_america": """Argentina Bolivia Brazil Chile Colombia Ecuador Falkland Islands
        French Guiana Guyana Paraguay Peru Suriname Uruguay Venezuela""",
    "oceania": """American Samoa Australia Cook Islands Fiji French Polynesia Guam Kiribati
        Marshall Islands Micronesia Nauru New Caledonia New Zealand Niue Norfolk Island
        Northern Mariana Islands Palau Papua New Guinea Pitcairn Samoa Solomon Islands Tokelau
        Tonga Tuvalu Vanuatu Wallis and Futuna""",
    "antarctica": "Antarctica",
}

# Display names and sort keys come from bkdashboard/geo_dict.py, which the user can
# extend through data/geo-dict.json without touching the IP database.
CN_NAME = {k: v["zh"] for k, v in geo_dict.PROVINCES.items()}
CN_SPECIAL = {k: (v["zh"], v["value"]) for k, v in geo_dict.SPECIAL.items()}
CN_MUNICIPAL = {k for k, v in geo_dict.PROVINCES.items() if v.get("municipal")}
CN_PY = {k: v.get("py", "") for k, v in geo_dict.PROVINCES.items()}

# Only real provincial level divisions belong in the mainland tab. A few rows in
# the database put a city name in the province field (广州, 武汉), which would
# otherwise show up as a "province".
CN_PROVINCES = {
    "北京市", "天津市", "上海市", "重庆市", "河北省", "山西省", "辽宁省", "吉林省",
    "黑龙江省", "江苏省", "浙江省", "安徽省", "福建省", "江西省", "山东省", "河南省",
    "湖北省", "湖南省", "广东省", "海南省", "四川省", "贵州省", "云南省", "陕西省",
    "甘肃省", "青海省", "台湾省", "内蒙古", "广西", "西藏", "宁夏", "新疆",
    "香港特别行政区", "澳门特别行政区",
}

REGION_INDEX = os.path.join(DB_DIR, "regions.json")


def _scan_db(path):
    """Every distinct region string in an xdb file."""
    import struct
    out = set()
    try:
        f = open(path, "rb")
    except OSError:
        return out
    with f:
        head = f.read(HEADER_LENGTH)
        if len(head) < HEADER_LENGTH:
            return out
        s_ptr = struct.unpack("<I", head[8:12])[0]
        e_ptr = struct.unpack("<I", head[12:16])[0]
        if not s_ptr or e_ptr <= s_ptr or e_ptr - s_ptr > 64 << 20:
            return out
        # an index entry is 14 bytes for IPv4 and 38 for IPv6, and the length /
        # pointer fields always sit in its last six bytes
        ipver = struct.unpack("<H", head[16:18])[0]
        step = 14 if ipver == 4 else 38
        if (e_ptr - s_ptr) % step:
            return out
        f.seek(s_ptr)
        idx = f.read(e_ptr - s_ptr)
        seen = set()
        off = step - 6
        for i in range(0, len(idx) - step + 1, step):
            d_len = struct.unpack("<H", idx[i + off:i + off + 2])[0]
            d_ptr = struct.unpack("<I", idx[i + off + 2:i + off + 6])[0]
            if not d_len or d_ptr in seen:
                continue
            seen.add(d_ptr)
            f.seek(d_ptr)
            out.add(f.read(d_len).decode("utf-8", "replace"))
    return out


def _build_index():
    """country -> province -> [cities], from both databases."""
    tree = {}
    for path in _geo.files().values():
        for region in _scan_db(path):
            parts = (region.split("|") + ["", "", "", "", ""])[:5]
            country, province, city = parts[0].strip(), parts[1].strip(), parts[2].strip()
            if not country or country in ("0", "Reserved"):
                continue
            node = tree.setdefault(country, {})
            if province and province != "0":
                cities = node.setdefault(province, [])
                if city and city != "0" and city not in cities:
                    cities.append(city)
    for node in tree.values():
        for cities in node.values():
            cities.sort()
    return tree


def region_index():
    """Cached country/province/city tree; rebuilt when a database changes."""
    import json
    stamp = 0.0
    for path in _geo.files().values():
        try:
            stamp = max(stamp, os.path.getmtime(path))
        except OSError:
            pass
    if not stamp:
        return {}
    try:
        if os.path.isfile(REGION_INDEX):
            with open(REGION_INDEX, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if abs(float(cached.get("stamp") or 0) - stamp) < 1:
                return cached.get("tree") or {}
    except (OSError, ValueError, TypeError):
        pass
    tree = _build_index()
    try:
        os.makedirs(DB_DIR, exist_ok=True)
        tmp = REGION_INDEX + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"stamp": stamp, "tree": tree}, f, ensure_ascii=False)
        os.replace(tmp, REGION_INDEX)
    except OSError:
        pass
    return tree


def regions_tree():
    """Grouped catalogue for the picker: mainland provinces first, then the
    continents with their countries, and 中国香港/澳门/台湾 inside Asia.

    Display names come from the dictionary, not from the database, so renaming
    a place never needs a new IP database.
    """
    tree = region_index()
    if not tree:
        return {"tabs": [], "count": 0, "ready": False}
    countries, provinces, cities = geo_dict.load()

    continent_of = {}
    for key, names in CONTINENT_OF.items():
        for n in names.split():
            continent_of[n] = key

    cn = tree.get("中国") or {}
    mainland = []
    special = []
    for province in cn.keys():
        if province not in CN_PROVINCES:
            continue
        if province in CN_SPECIAL:
            label, value = CN_SPECIAL[province]
            special.append({"label": label, "value": value, "children": []})
            continue
        children = [{"label": "%s－%s" % (CN_NAME.get(province, province),
                                         geo_dict.zh_of(cities, c, c)),
                     "value": "中国|%s|%s" % (province, c)}
                    for c in sorted(cn.get(province, []), key=lambda x: geo_dict.zh_of(cities, x, x))]
        mainland.append({
            "label": CN_NAME.get(province, province),
            "value": "中国|" + province,
            "children": children,
            "py": CN_PY.get(province, ""),
            "municipal": province in CN_MUNICIPAL,
        })
    # municipalities first, then provinces; both by pinyin
    mainland.sort(key=lambda it: (0 if it["municipal"] else 1, it["py"] or it["label"]))

    groups = {key: [] for key, _ in CONTINENTS}
    groups["cn"] = mainland
    for country in tree.keys():
        if country == "中国":
            continue
        key = continent_of.get(country)
        if not key:
            continue        # not a country we know: leave it out of the picker
        zh = geo_dict.zh_of(countries, country, country)
        groups[key].append({"label": zh, "value": country, "children": [],
                            "py": zh, "raw": country})
    for key in groups:
        if key != "cn":
            groups[key].sort(key=lambda it: (it["py"] or it["label"]))
    groups["asia"] = special + groups["asia"]

    tabs = [{"key": key, "label": label, "items": groups.get(key, [])}
            for key, label in CONTINENTS]
    total = sum(len(t["items"]) for t in tabs)
    return {"tabs": tabs, "count": total, "ready": True}
