"""Firewall takeover API."""

from . import conf, db, firewall, web


def _actor():
    return ((conf.load().get("user") or {}).get("name")) or "admin"


@web.route("GET", r"/api/fw")
def fw_status(ctx):
    return firewall.status(ctx.ip)


@web.route("POST", r"/api/fw/on")
def fw_on(ctx):
    b = ctx.json()
    r = firewall.apply(allow_ports=b.get("allow_ports"), deny_ips=b.get("deny_ips"),
                       operator_ip=ctx.ip, sid=(ctx.session or {}).get("sid", ""),
                       source="ui")
    if not r.get("ok"):
        return web.err(r.get("error") or "接管失败", 400)
    db.log_event(_actor(), "firewall", "takeover armed",
                 {"ip": ctx.ip, "ports": b.get("allow_ports")})
    return {"pending": r.get("pending"), "status": r.get("status")}


@web.route("POST", r"/api/fw/off")
def fw_off(ctx):
    r = firewall.disable("operator")
    db.log_event(_actor(), "firewall", "takeover off", {"ip": ctx.ip})
    return r


@web.route("POST", r"/api/fw/save")
def fw_save(ctx):
    b = ctx.json()
    st = firewall.read_state()
    if st.get("enabled") or st.get("pending"):
        # a live takeover must be re-verified after any rule change
        return fw_on(ctx)
    r = firewall.save_lists(allow_ports=b.get("allow_ports"),
                            deny_ips=b.get("deny_ips"), operator_ip=ctx.ip)
    if not r.get("ok"):
        return web.err(r.get("error") or "保存失败", 400)
    db.log_event(_actor(), "firewall", "rules saved", {"ip": ctx.ip})
    return r


@web.route("POST", r"/api/fw/confirm")
def fw_confirm(ctx):
    r = firewall.confirm("operator")
    db.log_event(_actor(), "firewall", "takeover confirmed", {"ip": ctx.ip})
    return r
