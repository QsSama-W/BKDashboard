"""Region restriction API."""

import ipaddress

from . import db, geo, web


def _actor():
    try:
        from . import auth
        return (auth.current_user() or {}).get("name") or "admin"
    except Exception:
        return "admin"


@web.route("GET", r"/api/geo")
def geo_status(ctx):
    ip = ctx.ip
    info = geo.lookup(ip)
    return {
        "rule": geo.rule(),
        "pending": geo.pending(),
        "db": geo.db_status(),
        "db_ready": geo.db_ready(),
        "me": {"ip": ip, "found": info.get("found"),
               "region": geo.region_text(ip),
               "country": info.get("country", ""), "province": info.get("province", ""),
               "city": info.get("city", ""), "isp": info.get("isp", ""),
               "cc": info.get("cc", ""), "error": info.get("error", "")},
        "decision": dict(zip(("allowed", "reason"), geo.check(ip))),
        "rollback_seconds": geo.ROLLBACK_SECONDS,
    }


@web.route("GET", r"/api/geo/regions")
def geo_regions(ctx):
    """Region catalogue grouped by continent, for the picker."""
    return geo.regions_tree()


@web.route("POST", r"/api/geo/rule")
def geo_rule(ctx):
    b = ctx.json()
    res = geo.apply({
        "enabled": b.get("enabled"),
        "mode": b.get("mode"),
        "regions": b.get("regions") or [],
        "allow_ips": b.get("allow_ips") or [],
        "bypass_private": b.get("bypass_private", True),
    }, confirm_now=bool(b.get("confirm")))
    db.log_event(_actor(), "geo", "rule applied (enabled=%s mode=%s regions=%d)" % (
        res["rule"]["enabled"], res["rule"]["mode"], len(res["rule"]["regions"])),
        {"ip": ctx.ip})
    return res


@web.route("POST", r"/api/geo/confirm")
def geo_confirm(ctx):
    res = geo.confirm()
    db.log_event(_actor(), "geo", "rule confirmed", {"ip": ctx.ip})
    return res


@web.route("POST", r"/api/geo/revert")
def geo_revert(ctx):
    res = geo.revert()
    db.log_event(_actor(), "geo", "rule reverted", {"ip": ctx.ip})
    return res


@web.route("POST", r"/api/geo/clear")
def geo_clear(ctx):
    res = geo.clear()
    db.log_event(_actor(), "geo", "restriction cleared", {"ip": ctx.ip})
    return res


@web.route("POST", r"/api/geo/lookup")
def geo_lookup(ctx):
    ip = str(ctx.json().get("ip") or "").strip()
    if not ip:
        return web.err("请输入 IP 地址")
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        return web.err("无效的 IP 地址")
    info = geo.lookup(ip)
    info["decision"] = dict(zip(("allowed", "reason"), geo.check(ip)))
    return info


@web.route("POST", r"/api/geo/db")
def geo_db(ctx):
    b = ctx.json()
    vers = b.get("versions") or [4, 6]
    vers = [int(v) for v in vers if str(v) in ("4", "6")] or [4, 6]
    rep = geo.update_db(tuple(vers))
    ok = all(v.get("ok") for v in rep.values())
    db.log_event(_actor(), "geo", "ip database %s" % ("updated" if ok else "update failed"),
                 {"ip": ctx.ip})
    return {"report": rep, "ok": ok, "db": geo.db_status()}
