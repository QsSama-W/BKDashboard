/* BKDashboard front-end (no framework, no build step) */
(function () {
  "use strict";

  var BASE = location.pathname.replace(/[^/]*$/, "");
  if (!BASE.endsWith("/")) BASE += "/";
  var state = { session: null, page: "", timer: null, token: 0, term: null };
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  /* ---------------- helpers ---------------- */
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function num(n, d) {
    if (n == null || isNaN(n)) return "-";
    return Number(n).toFixed(d == null ? 1 : d);
  }
  function bytes(n) {
    n = Number(n || 0);
    if (n < 1024) return n + " B";
    var u = ["KB", "MB", "GB", "TB", "PB"], i = -1;
    do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
    return (n >= 100 ? n.toFixed(0) : n.toFixed(n >= 10 ? 1 : 2)) + " " + u[i];
  }
  function rate(n) { return bytes(n) + "/s"; }
  function pct(v) { return num(v, 1) + "%"; }
  var AUTH_LABEL = { publickey: "公钥", password: "密码", "keyboard-interactive": "键盘交互", hostbased: "主机认证" };
  function authLabel(m) {
    var s = String(m || "");
    return AUTH_LABEL[s.toLowerCase()] || s;
  }
  var SVC_STATE = { active: "运行中", inactive: "未运行", failed: "启动失败", activating: "启动中",
    deactivating: "停止中", reloading: "重载中", unknown: "未知" };
  function svcState(s) { return SVC_STATE[s] || s || "未知"; }
  function dt(ts) {
    if (!ts) return "-";
    var d = new Date(ts * 1000), p = function (x) { return x < 10 ? "0" + x : x; };
    return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + p(d.getHours()) + ":" + p(d.getMinutes());
  }
  function uptime(s) {
    s = Math.max(0, Math.floor(s || 0));
    var d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    if (d) return d + " 天 " + h + " 小时";
    if (h) return h + " 小时 " + m + " 分";
    return m + " 分";
  }
  function toast(msg, bad) {
    var t = $("#toast");
    t.textContent = msg;
    t.className = "toast" + (bad ? " bad" : "");
    clearTimeout(t._t);
    t._t = setTimeout(function () { t.className = "toast hidden"; }, 2600);
  }
  function fail(e) {
    if (e && e.message === "unauth") return;
    var m = (e && e.message) || String(e);
    if (/Failed to fetch|Load failed|NetworkError|network error/i.test(m)) m = "连接中断，请刷新页面重试";
    toast(m, true);
  }

  function entryPath() {
    var m = document.cookie.match(/(?:^|;\s*)bk_entry=([^;]*)/);
    if (m && m[1]) return decodeURIComponent(m[1]);
    return localStorage.getItem("bk-entry") || "";
  }

  /* The secret entry never has to appear in the address bar: the browser that
     already knew it keeps it in a cookie/localStorage and posts the login form
     straight to the entry path. On a first visit the entry is the first path
     segment of the URL, which is exactly what the user typed. */
  function currentEntry() {
    // The URL wins. A cached entry from a previous install is stale: every
    // request would go to a path that no longer exists, the server answers a
    // plain 404, and the page shows "网络错误" instead of a login form.
    var m = location.pathname.match(/^\/([^/]+)\/?(?:index\.html)?$/);
    if (m && m[1] !== "static" && m[1] !== "api") return m[1];
    var e = entryPath();
    if (e) return e;
    return "";
  }

  function loginUrl() {
    var e = currentEntry();
    if (!e) return BASE + "api/login";
    if (location.pathname.indexOf("/" + e + "/") === 0) return BASE + "api/login";
    return "/" + e + "/api/login";
  }

  function hideEntry() {
    if (location.pathname === "/" || location.pathname === "/index.html") return;
    try { history.replaceState(null, "", "/" + (location.search || "") + (location.hash || "")); } catch (x) {}
    BASE = "/";
  }

  function needLogin() {
    if (state.term) { try { state.term.destroy(); } catch (x) {} state.term = null; }
    clearInterval(state.timer);
    state.timer = null;
    state.session = null;
    state.token++;
    showLogin();
  }

  function api(path, opt) {
    opt = opt || {};
    var o = { method: opt.method || "GET", credentials: "same-origin", headers: { "X-BK": "1" } };
    if (opt.idle) o.headers["X-BK-Idle"] = "1";
    if (opt.body != null) {
      if (opt.body instanceof Blob) { o.body = opt.body; }
      else { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opt.body); }
    }
    // A request that never answers must not leave the page on "加载中…": give
    // every call a deadline (uploads and the slow install jobs get more).
    var slow = /install|update|backup|restore/.test(path);
    var limit = slow ? 180000 : (o.method === "GET" ? 12000 : 45000);
    var isGet = o.method === "GET";

    function once() {
      var ctl = window.AbortController ? new AbortController() : null;
      var timer = ctl ? setTimeout(function () { ctl.abort(); }, limit) : null;
      var req = ctl ? Object.assign({}, o, { signal: ctl.signal }) : o;
      var done = function () { if (timer) clearTimeout(timer); };
      return fetch(BASE + "api/" + path, req).then(function (r) {
        done();
        if (r.status === 401) {
          needLogin();
          throw new Error("会话已过期，请重新登录");
        }
        var ct = r.headers.get("Content-Type") || "";
        if (ct.indexOf("json") < 0) {
          throw new Error("服务器响应异常 (" + r.status + ")，请刷新页面重试");
        }
        return r.json();
      }).then(function (j) {
        if (!j || !j.ok) throw new Error((j && j.error) || "请求失败");
        return j.data;
      }).catch(function (e) {
        done();
        // only transport failures are worth another try; a real API error is not
        var net = e && (e.name === "AbortError" || e instanceof TypeError);
        e.__retryable = !!net;
        if (e.name === "AbortError") e = new Error("请求超时，请重试");
        throw e;
      });
    }

    // Over the public internet a single SYN can get dropped and the request
    // then waits for a timeout that never comes. Reads are safe to repeat, so
    // try again before giving up — that is what stops a page from looking
    // frozen. Writes are never retried.
    function attempt(n) {
      return once().catch(function (e) {
        if (isGet && e.__retryable && n < 2) {
          return new Promise(function (res) { setTimeout(res, 400 * (n + 1)); }).then(function () { return attempt(n + 1); });
        }
        throw e;
      });
    }
    return attempt(0);
  }

  /* ---------------- modal ---------------- */
  function modal(title, body, foot) {
    $("#modal-title").textContent = title || "";
    $("#modal-body").innerHTML = body || "";
    $("#modal-foot").innerHTML = foot || "";
    $("#modal").classList.remove("hidden");
    return $("#modal-body");
  }
  function closeModal() { $("#modal").classList.add("hidden"); $("#modal-body").innerHTML = ""; }
  function copyText(text) {
    if (!text) return;
    var done = function () { toast("已复制"); };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done).catch(function () { legacyCopy(text); done(); });
    } else {
      legacyCopy(text); done();
    }
  }
  function legacyCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (e) {}
    document.body.removeChild(ta);
  }

  function confirmBox(text, onYes, danger) {    modal("确认", '<p style="margin:0">' + esc(text) + "</p>",
      '<button class="btn" data-x="no">取消</button>' +
      '<button class="btn ' + (danger ? "danger" : "primary") + '" data-x="yes">确定</button>');
    $("#modal-foot").onclick = function (e) {
      var x = e.target.getAttribute("data-x");
      if (!x) return;
      closeModal();
      if (x === "yes") onYes();
    };
  }

  /* ---------------- charts ---------------- */
  function chartSVG(rows, series, opts) {
    opts = opts || {};
    var W = 100, H = 34, pad = 1;
    var vals = [];
    series.forEach(function (s) {
      rows.forEach(function (r) { var v = Number(r[s.key] || 0); if (v > 0) vals.push(v); });
    });
    var max = opts.max || (vals.length ? Math.max.apply(null, vals) : 1) * 1.15 || 1;
    if (max <= 0) max = 1;
    var paths = "", legends = "";
    series.forEach(function (s, si) {
      var pts = [], n = rows.length, lastT = rows.length ? rows[rows.length - 1].ts : 0, firstT = rows.length ? rows[0].ts : 0;
      var span = Math.max(1, lastT - firstT);
      rows.forEach(function (r, i) {
        var x = ((r.ts - firstT) / span) * (W - pad * 2) + pad;
        var y = H - pad - Math.min(1, (Number(r[s.key] || 0) / max)) * (H - pad * 2);
        pts.push(x.toFixed(2) + "," + y.toFixed(2));
      });
      if (!pts.length) return;
      var id = "g" + si + Math.random().toString(36).slice(2, 6);
      paths += '<defs><linearGradient id="' + id + '" x1="0" y1="0" x2="0" y2="1">' +
        '<stop offset="0%" stop-color="' + s.color + '" stop-opacity=".45"/>' +
        '<stop offset="100%" stop-color="' + s.color + '" stop-opacity="0"/></linearGradient></defs>' +
        '<polygon fill="url(#' + id + ')" points="' + pad + "," + (H - pad) + " " + pts.join(" ") + " " + (W - pad) + "," + (H - pad) + '"/>' +
        '<polyline fill="none" stroke="' + s.color + '" stroke-width="1.1" stroke-linejoin="round" points="' + pts.join(" ") + '"/>';
      legends += '<span><i style="background:' + s.color + '"></i>' + esc(s.label) + "</span>";
    });
    var grid = "";
    [0.25, 0.5, 0.75].forEach(function (p) {
      var y = (H - pad - p * (H - pad * 2)).toFixed(2);
      grid += '<line class="axis" x1="0" x2="' + W + '" y1="' + y + '" y2="' + y + '" stroke-dasharray="2 3"/>';
    });
    var peak = vals.length ? Math.max.apply(null, vals) : 0;
    return '<svg class="chart" viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none">' + grid + paths + "</svg>" +
      '<div class="chart-legend">' + legends + '<span class="spacer"></span><span>峰值 ' +
      esc(opts.fmt ? opts.fmt(peak) : num(peak, 0)) + "</span></div>";
  }

  /* ---------------- icons ---------------- */
  var ICON = {
    dash: "M3 3h7v7H3zM14 3h7v4h-7zM14 10h7v11h-7zM3 13h7v8H3z",
    pulse: "M2 12h4l2-7 4 14 2-7h6",
    list: "M4 6h16M4 12h10M4 18h13",
    globe: "M12 3a9 9 0 100 18 9 9 0 000-18zM3 12h18M12 3c3 4 3 14 0 18",
    folder: "M3 6a2 2 0 012-2h4l2 2h8a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2z",
    clock: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 7v5l3 2",
    doc: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
    key: "M15 7a4 4 0 11-3.5 6H7l-2 2v3H3v-3l5-5",
    shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z",
    ban: "M12 21a9 9 0 100-18 9 9 0 000 18zM5.6 5.6l12.8 12.8",
    term: "M3 5h18v14H3zM7 10l3 3-3 3M13 16h4",
    box: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM12 12l8-4.5M12 12v9M12 12L4 7.5",
    gear: "M12 15.5a3.5 3.5 0 100-7 3.5 3.5 0 000 7zM19.4 15a7.9 7.9 0 000-6l1.7-1-2-3.4-1.7 1a8 8 0 00-5.2-2.9L12 1h-4l-.2 1.7A8 8 0 002.6 5.6l-1.7-1-2 3.4 1.7 1a7.9 7.9 0 000 6",
    sun: "M12 17a5 5 0 100-10 5 5 0 000 10zM12 1v3M12 20v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M1 12h3M20 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1",
    moon: "M21 12.8A9 9 0 1111.2 3a7 7 0 009.8 9.8z",
    auto: "M12 3a9 9 0 100 18 9 9 0 000-18zM12 3v18",
    out: "M15 3h4a2 2 0 012 2v14a2 2 0 01-2 2h-4M10 17l5-5-5-5M15 12H3",
    refresh: "M21 12a9 9 0 11-3-6.7M21 3v6h-6",
    upload: "M12 16V4M7 9l5-5 5 5M4 20h16",
    plug: "M9 3v5M15 3v5M6 8h12v4a6 6 0 01-12 0zM12 18v3",
    info: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 11v6M12 7.5v.01",
    close: "M6 6l12 12M18 6l-12 12"
  };
  function icon(name, cls) {
    return '<svg class="' + (cls || "") + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="' + (ICON[name] || ICON.dash) + '"/></svg>';
  }

  /* ---------------- navigation ---------------- */
  var NAV = [
    ["运行", [["dashboard", "概览", "dash"], ["monitor", "监控", "pulse"], ["procs", "进程", "list"], ["net", "网络", "globe"]]],
    ["运维", [["files", "文件", "folder"], ["cron", "计划任务", "clock"], ["logs", "日志", "doc"], ["ssh", "SSH 记录", "key"]]],
    ["安全", [["fw", "防火墙", "shield"], ["f2b", "Fail2ban", "ban"], ["geo", "地区限制", "globe"], ["term", "终端", "term"]]],
    ["系统", [["mods", "插件", "plug"], ["settings", "设置", "gear"], ["about", "关于", "info"]]]
  ];

  function buildNav() {
    var html = "";
    NAV.forEach(function (g) {
      html += '<div class="nav-group">' + g[0] + "</div>";
      g[1].forEach(function (it) {
        html += '<button class="nav-item" data-page="' + it[0] + '">' + icon(it[2]) + "<span>" + it[1] + "</span></button>";
      });
    });
    $("#nav").innerHTML = html;
    $("#nav").onclick = function (e) {
      var b = e.target.closest(".nav-item");
      if (b) setPage(b.getAttribute("data-page"));
    };
  }

  /* Extension modules that ship their own page (modules/ui/<slug>.html) get a
     nav entry; the page runs inside an iframe on the same origin. */
  function mountModules(mods) {
    var added = 0;
    (mods || []).forEach(function (m) {
      if (!m.ok || !m.ui) return;
      var id = "mod-" + m.slug;
      if (PAGES[id]) return;
      PAGES[id] = {
        title: m.name,
        render: function () {
          return '<iframe class="mod-frame" src="' + BASE + "api/modules/" +
            encodeURIComponent(m.slug) + '/page" title="' + esc(m.name) + '"></iframe>';
        }
      };
      var grpName = m.group || "扩展", g = null;
      NAV.forEach(function (x) { if (x[0] === grpName) g = x; });
      if (!g) { g = [grpName, []]; NAV.push(g); }
      g[1].push([id, m.name, "box"]);
      added++;
    });
    if (added) buildNav();
  }

  function syncModules() {
    return api("modules").then(function (d) { mountModules(d.modules); }).catch(function () {});
  }

  function setPage(id) {
    if (!PAGES[id]) id = "dashboard";
    if (state.term) { try { state.term.destroy(); } catch (x) {} state.term = null; }
    clearInterval(state.timer);
    state.timer = null;
    state.page = id;
    $$(".nav-item").forEach(function (b) { b.classList.toggle("active", b.getAttribute("data-page") === id); });
    var p = PAGES[id];
    $("#page-title").textContent = p.title;
    $("#page-sub").textContent = "";
    $("#top-actions").innerHTML = "";
    history.replaceState(null, "", "#" + id);
    var tok = ++state.token;
    $("#view").innerHTML = '<div class="empty">加载中…</div>';
    Promise.resolve(p.render()).then(function (html) {
      if (tok !== state.token) return;
      if (typeof html !== "string") {
        html = '<div class="empty bad">页面渲染失败，请刷新</div>';
      }
      $("#view").innerHTML = html;
      scheduleLayout();
      setTimeout(scheduleLayout, 80);
      if (p.after) p.after(tok);
      if (p.timer) state.timer = setInterval(function () {
        if (tok === state.token && p.refresh) p.refresh(tok);
      }, p.timer);
    }).catch(function (e) {
      // needLogin() bumps the token, so a strict token check would swallow the
      // error and leave the page on "加载中…" forever. When the session is gone
      // the login screen is already up; still say what happened.
      if (tok !== state.token && state.session) return;
      $("#view").innerHTML = '<div class="empty bad">' + esc(e.message || e) + "</div>";
    });
  }

  /* ---------------- masonry ----------------
     Real waterfall: every card keeps its own height and the next one is placed
     into the earliest free slot, so a short card never leaves a hole under it
     (which is what a fixed-row CSS grid does). Column count comes from the
     --cols custom property of the container, so breakpoints stay in CSS. */
  var MS_GAP = 14, msRaf = 0;

  function msCols(el) {
    var v = (getComputedStyle(el).getPropertyValue("--cols") || "").trim();
    var n = parseInt(v, 10);
    return isNaN(n) || n < 1 ? 1 : n;
  }

  function layoutGrid(el) {
    var W = el.clientWidth;
    if (!W) return;
    var kids = [];
    for (var i = 0; i < el.children.length; i++) if (el.children[i].nodeType === 1) kids.push(el.children[i]);
    if (!kids.length) return;
    var cols = msCols(el);
    var colW = (W - MS_GAP * (cols - 1)) / cols;
    if (colW <= 0) return;
    el.classList.add("ms");
    var h = [], c;
    for (c = 0; c < cols; c++) h.push(0);
    kids.forEach(function (k) {
      var span = parseInt(k.getAttribute("data-span") || "1", 10) || 1;
      if (span > cols) span = cols;
      k.style.position = "absolute";
      k.style.margin = "0";
      k.style.width = (colW * span + MS_GAP * (span - 1)) + "px";
      var kh = k.offsetHeight;
      var bestY = Infinity, bestS = 0;
      for (var s = 0; s + span <= cols; s++) {
        var y = 0;
        for (var j = s; j < s + span; j++) if (h[j] > y) y = h[j];
        if (y < bestY) { bestY = y; bestS = s; }
      }
      k.style.left = (bestS * (colW + MS_GAP)) + "px";
      k.style.top = bestY + "px";
      for (var j2 = bestS; j2 < bestS + span; j2++) h[j2] = bestY + kh + MS_GAP;
    });
    var total = 0;
    h.forEach(function (v) { if (v > total) total = v; });
    el.style.height = Math.max(0, total - MS_GAP) + "px";
  }

  function layoutAll() {
    $$("#view .grid:not(.no-ms)").forEach(layoutGrid);
  }

  function scheduleLayout() {
    if (msRaf) return;
    msRaf = requestAnimationFrame(function () { msRaf = 0; layoutAll(); });
  }

  if (window.MutationObserver) {
    var mo = new MutationObserver(function (muts) {
      for (var i = 0; i < muts.length; i++) {
        if (muts[i].addedNodes.length || muts[i].removedNodes.length || muts[i].type === "characterData") {
          scheduleLayout();
          return;
        }
      }
    });
    mo.observe($("#view"), { childList: true, subtree: true, characterData: true });
  }
  window.addEventListener("resize", scheduleLayout);

  /* ---------------- pages ---------------- */
  var PAGES = {};

  PAGES.dashboard = {
    title: "概览", timer: 3000,
    render: function () { return api("overview").then(drawDashboard); },
    refresh: function () { api("overview", { idle: true }).then(function (d) { if (state.page === "dashboard") $("#view").innerHTML = drawDashboard(d); }).catch(function () {}); }
  };

  function ioTotal(io, key) {
    return ((io && io.devs) || []).reduce(function (s, d) { return s + (d[key] || 0); }, 0);
  }

  function gaugeColor(v) {
    return v > 90 ? "var(--danger)" : v > 75 ? "var(--warn)" : "var(--primary)";
  }

  /* One stat card: label + context on top, hero number with a 270 degree gauge
     on the right, one full-width detail line under the rule. */
  function statCard(o) {
    var ratio = (o.ratio == null || isNaN(o.ratio)) ? null : Math.max(0, Math.min(100, o.ratio));
    return '<div class="card stat">' +
      '<div class="stat-head"><span class="stat-label">' + esc(o.label) + '</span>' +
        '<span class="stat-aux">' + esc(o.aux) + "</span></div>" +
      '<div class="stat-main"><div class="stat-value">' + esc(o.value) + "</div>" +
        (ratio == null ? "" : '<span class="gauge" style="--pct:' + num(ratio, 1) +
          ";--bar-color:" + gaugeColor(ratio) + '"></span>') +
      "</div>" +
      '<div class="stat-detail">' + esc(o.detail) + "</div></div>";
  }

  function drawDashboard(d) {
    var c = d.cpu, m = d.mem, disks = d.disks || [], net = d.net, io = d.io, host = d.host;
    $("#page-sub").textContent = host.hostname + " · " + host.os + " · 内核 " + host.kernel + " · 运行 " + uptime(host.uptime);
    var coreList = c.cores || [];
    var cores;
    if (coreList.length <= 4) {
      cores = coreList.map(function (v, i) {
        return '<div class="core-row"><span>CPU' + i + '</span><div class="bar ' +
          (v > 90 ? "bad" : v > 75 ? "warn" : "") + '"><i style="width:' + Math.min(100, v) + '%"></i></div>' +
          "<b>" + num(v, 1) + "%</b></div>";
      }).join("");
    } else {
      cores = '<div class="cores">' + coreList.map(function (v) {
        return '<span title="' + num(v, 1) + '%"><i style="height:' + Math.max(6, Math.min(100, v)) + '%"></i></span>';
      }).join("") + "</div>";
    }
    var first = disks[0];
    var cardsHtml = [
      statCard({
        label: "CPU", aux: c.count + " 核", value: pct(c.percent), ratio: c.percent,
        detail: "负载 " + num(c.load[0], 2) + " / " + num(c.load[1], 2) + " / " + num(c.load[2], 2)
      }),
      statCard({
        label: "内存", aux: pct(m.percent) + " 已用", value: bytes(m.used), ratio: m.percent,
        detail: bytes(m.used) + " / " + bytes(m.total) +
          (m.swap_total ? " · 交换 " + bytes(m.swap_used) + " / " + bytes(m.swap_total) : " · 无交换")
      }),
      statCard({
        label: "磁盘", aux: first ? first.mount : "无挂载", value: first ? bytes(first.used) : "-",
        ratio: first ? first.percent : null,
        detail: first ? pct(first.percent) + " 已用 · 容量 " + bytes(first.total) + " · " + first.fstype : "未读取到磁盘"
      }),
      statCard({
        label: "网络", aux: "下行", value: rate(net.rx_rate),
        detail: "上行 " + rate(net.tx_rate) + " · 累计 下行 " + bytes(net.rx_total) + " · 上行 " + bytes(net.tx_total)
      }),
      statCard({
        label: "磁盘 IO", aux: "读取", value: rate(io.r_rate),
        detail: "写入 " + rate(io.w_rate) + " · 累计 读 " + bytes(ioTotal(io, "r")) + " · 写 " + bytes(ioTotal(io, "w"))
      }),
      statCard({
        label: "面板", aux: "PID " + d.panel.pid, value: bytes(d.panel.rss),
        detail: "v" + d.panel.version + " · 已运行 " + uptime(d.panel.uptime)
      })
    ].join("");

    var diskRows = disks.map(function (k) {
      return "<tr><td class='mono'>" + esc(k.mount) + "</td><td class='dim'>" + esc(k.fstype) + "</td><td class='right num nowrap'>" +
        bytes(k.used) + " / " + bytes(k.total) + "</td><td class='right num nowrap'>" + pct(k.percent) + "</td></tr>";
    }).join("");

    var ssh = d.ssh || { items: [] };
    var sshRows = (ssh.items || []).slice(0, 6).map(function (it) {
      return "<tr><td><span class='chip " + (it.ok ? "ok" : "bad") + "'>" + (it.ok ? "成功" : "失败") + "</span></td><td class='mono'>" +
        esc(it.user) + "</td><td class='mono'>" + esc(it.ip) + "</td><td class='dim nowrap'>" + esc(it.time || "") + "</td></tr>";
    }).join("") || "<tr><td colspan='4' class='empty'>暂无记录</td></tr>";

    return '<div class="grid g-3 no-ms">' + cardsHtml + "</div>" +
      '<div class="grid g-2" style="margin-top:14px">' +
        '<div class="card"><h3>CPU 核心</h3>' + cores +
          '<dl class="kv" style="margin-top:14px">' +
            "<dt>型号</dt><dd class='mono'>" + esc(c.model || "-") + "</dd>" +
            "<dt>核心数</dt><dd>" + num(c.count, 0) + "</dd>" +
            "<dt>负载</dt><dd class='mono'>" + num(c.load[0], 2) + " / " + num(c.load[1], 2) + " / " + num(c.load[2], 2) + " <span class='dim'>（1 / 5 / 15 分钟）</span></dd>" +
            "</dl></div>" +
        '<div class="card flush"><div class="card-head"><h3>磁盘</h3></div><div class="tbl-wrap" style="max-height:200px"><table class="tbl">' +
          "<thead><tr><th>挂载点</th><th>类型</th><th class='right'>已用</th><th class='right'>占比</th></tr></thead><tbody>" +
          (diskRows || "<tr><td colspan='4' class='empty'>无数据</td></tr>") + "</tbody></table></div>" +
          '<div class="card-body"><dl class="kv">' +
            "<dt>读取</dt><dd class='mono'>" + rate(io.r_rate) + " <span class='dim'>累计 " + bytes(ioTotal(io, "r")) + "</span></dd>" +
            "<dt>写入</dt><dd class='mono'>" + rate(io.w_rate) + " <span class='dim'>累计 " + bytes(ioTotal(io, "w")) + "</span></dd>" +
          "</dl></div></div>" +
        '<div class="card flush"><div class="card-head"><h3>最近 SSH 登录</h3></div><div class="tbl-wrap" style="max-height:236px"><table class="tbl"><tbody>' +
          sshRows + "</tbody></table></div></div>" +
        '<div class="card"><h3>系统</h3><dl class="kv">' +
          "<dt>主机名</dt><dd>" + esc(host.hostname) + "</dd>" +
          "<dt>系统</dt><dd>" + esc(host.os) + "</dd>" +
          "<dt>内核 / 架构</dt><dd>" + esc(host.kernel) + " / " + esc(host.arch) + "</dd>" +
          "<dt>运行时间</dt><dd>" + uptime(host.uptime) + "</dd>" +
          "<dt>内存</dt><dd>" + bytes(m.used) + " / " + bytes(m.total) + (m.swap_total ? " · 交换 " + bytes(m.swap_used) + " / " + bytes(m.swap_total) : "") + "</dd>" +
          "<dt>已建立连接</dt><dd>" + num((d.conn || {}).established, 0) + " · 监听 " + num((d.conn || {}).listen, 0) + "</dd>" +
          "<dt>Fail2ban</dt><dd>" + esc(d.f2b || "-") + "</dd></dl></div>" +
      "</div>";
  }

  var MON_RANGES = [["live", "实时"], ["1", "1 小时"], ["6", "6 小时"], ["24", "24 小时"], ["168", "7 天"]];
  function monUrl(h) { return h === "live" ? "metrics?live=1" : "metrics?hours=" + h; }

  PAGES.monitor = {
    // one interval for every range; refresh() throttles the history views itself
    title: "监控", timer: 1000,
    render: function () {
      var h = state.monRange || "live";
      state.monRange = h;
      return api(monUrl(h)).then(function (r) {
        state.metrics = {};
        state.metrics[h] = r.rows;
        return monitorHtml(h);
      });
    },
    refresh: function (tok) {
      // nothing polls while the tab is hidden or another page is open
      if (document.hidden || state.page !== "monitor") return;
      var h = state.monRange || "live", now = Date.now();
      // history is sampled once a minute; polling it every second just burns memory
      if (h !== "live" && now - (state.monLast || 0) < 30000) return;
      state.monLast = now;
      api(monUrl(h), { idle: true }).then(function (r) {
        if (tok !== state.token || state.page !== "monitor" || state.monRange !== h) return;
        state.metrics[h] = r.rows;
        var box = $("#charts");
        if (box) box.innerHTML = chartsInner(r.rows, h === "live");
      }).catch(function () {});
    },
    after: function () { bindRange(); }
  };

  function monitorHtml(range) {
    state.monRange = range;
    return '<div class="toolbar"><div class="seg" id="range-seg">' +
      MON_RANGES.map(function (x) {
        return '<button data-h="' + x[0] + '" class="' + (x[0] === range ? "on" : "") + '">' + x[1] + "</button>";
      }).join("") + "</div></div>" +
      '<div class="charts" id="charts">' + chartsInner(state.metrics[range] || [], range === "live") + "</div>";
  }
  function bindRange() {
    var seg = $("#range-seg");
    if (!seg) return;
    seg.onclick = function (e) {
      var b = e.target.closest("button"); if (!b) return;
      var h = b.getAttribute("data-h");
      if (h === state.monRange) return;
      $$("#range-seg button").forEach(function (x) { x.classList.toggle("on", x === b); });
      state.monRange = h;
      state.monLast = Date.now();
      var box = $("#charts");
      if (box) box.innerHTML = '<div class="empty">读取中…</div>';
      api(monUrl(h)).then(function (r) {
        if (state.monRange !== h) return;
        state.metrics[h] = r.rows;
        if (box) box.innerHTML = chartsInner(r.rows, h === "live");
      }).catch(fail);
    };
  }
  function chartsInner(rows, live) {
    if (!rows || !rows.length) return '<div class="empty">' + (live ? "正在采样…" : "暂无采样数据，约 1 分钟后生成") + "</div>";
    return '<div class="card"><h3>CPU</h3>' + chartSVG(rows, [{ key: "cpu", color: "var(--series-1)", label: "使用率" }], { max: 100, unit: "%", fmt: function (v) { return num(v, 0) + "%"; } }) + "</div>" +
      '<div class="card"><h3>内存</h3>' + chartSVG(rows, [{ key: "mem", color: "var(--series-2)", label: "使用率" }], { max: 100, unit: "%", fmt: function (v) { return num(v, 0) + "%"; } }) + "</div>" +
      '<div class="card"><h3>网络</h3>' + chartSVG(rows, [{ key: "net_rx", color: "var(--series-3)", label: "入" }, { key: "net_tx", color: "var(--series-4)", label: "出" }], { fmt: rate }) + "</div>" +
      '<div class="card"><h3>磁盘 IO</h3>' + chartSVG(rows, [{ key: "io_r", color: "var(--series-5)", label: "读" }, { key: "io_w", color: "var(--series-6)", label: "写" }], { fmt: rate }) + "</div>" +
      '<div class="card"><h3>负载</h3>' + chartSVG(rows, [{ key: "load1", color: "var(--series-7)", label: "1 分钟" }], { fmt: function (v) { return num(v, 2); } }) + "</div>" +
      '<div class="card"><h3>磁盘占用</h3>' + chartSVG(rows, [{ key: "disk_pct", color: "var(--series-3)", label: "根分区" }], { max: 100, unit: "%", fmt: function (v) { return num(v, 0) + "%"; } }) + "</div>";
  }

  PAGES.procs = {
    title: "进程", timer: 5000,
    render: function () {
      state.procSort = state.procSort || "cpu";
      state.procQ = state.procQ || "";
      return api("procs?limit=120&sort=" + state.procSort + "&q=" + encodeURIComponent(state.procQ)).then(function (d) {
        return '<div class="toolbar">' +
          '<input id="proc-q" placeholder="搜索进程" style="width:200px" value="' + esc(state.procQ) + '">' +
          '<div class="seg" id="proc-sort">' +
          [["cpu", "CPU"], ["mem", "内存"]].map(function (x) {
            return '<button data-s="' + x[0] + '" class="' + (state.procSort === x[0] ? "on" : "") + '">' + x[1] + "</button>";
          }).join("") + "</div>" +
          '<span class="spacer"></span><span class="dim" id="proc-count">' + d.total + " 个进程</span></div>" +
          '<div class="card flush"><div class="tbl-wrap" style="max-height:calc(100vh - 230px)"><table class="tbl" id="proc-tbl">' +
          "<thead><tr><th class='right'>PID</th><th>名称</th><th>用户</th><th class='right'>CPU</th><th class='right'>内存</th><th>状态</th><th>命令</th><th></th></tr></thead>" +
          "<tbody>" + procRows(d.rows) + "</tbody></table></div></div>";
      });
    },
    after: function (tok) {
      var q = $("#proc-q");
      var timer = null;
      q.oninput = function () {
        clearTimeout(timer);
        timer = setTimeout(function () { state.procQ = q.value.trim(); PAGES.procs.refresh(tok, true); }, 280);
      };
      $("#proc-sort").onclick = function (e) {
        var b = e.target.closest("button"); if (!b) return;
        state.procSort = b.getAttribute("data-s");
        $$("#proc-sort button").forEach(function (x) { x.classList.toggle("on", x === b); });
        PAGES.procs.refresh(tok);
      };
      $("#proc-tbl").onclick = function (e) {
        var b = e.target.closest("button[data-kill]"); if (!b) return;
        var pid = b.getAttribute("data-kill"), name = b.getAttribute("data-name");
        confirmBox("结束进程 " + name + " (PID " + pid + ")？默认发送 TERM。", function () {
          api("proc/kill", { method: "POST", body: { pid: pid, signal: 15 } }).then(function () { toast("已发送终止信号"); PAGES.procs.refresh(tok); }).catch(fail);
        }, true);
      };
    },
    refresh: function (tok, isSearch) {
      api("procs?limit=120&sort=" + state.procSort + "&q=" + encodeURIComponent(state.procQ), { idle: !isSearch }).then(function (d) {
        if (tok !== state.token) return;
        var tb = $("#proc-tbl tbody");
        if (tb) { tb.innerHTML = procRows(d.rows); $("#proc-count").textContent = d.total + " 个进程"; }
      }).catch(function () {});
    }
  };
  function procRows(rows) {
    return (rows || []).map(function (p) {
      return "<tr><td class='right mono'>" + p.pid + "</td>" +
        "<td class='mono nowrap' title='" + esc(p.name) + "'>" + esc(p.name) + "</td>" +
        "<td class='mono dim'>" + esc(p.user) + "</td>" +
        "<td class='right num nowrap " + (p.cpu > 50 ? "warn" : "") + "'>" + num(p.cpu, 1) + "%</td>" +
        "<td class='right num nowrap'>" + bytes(p.rss) + "</td><td class='mono dim'>" + esc(p.state) + "</td>" +
        "<td class='mono' style='max-width:520px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap' title='" + esc(p.cmd) + "'>" + esc(p.cmd) + "</td>" +
        "<td class='actions'><button class='btn sm ghost' data-kill='" + p.pid + "' data-name='" + esc(p.name) + "'>结束</button></td></tr>";
    }).join("") || "<tr><td colspan='8' class='empty'>无匹配进程</td></tr>";
  }

  PAGES.net = {
    title: "网络", timer: 4000,
    render: function () { return api("overview").then(netHtml); },
    refresh: function (tok) { api("overview", { idle: true }).then(function (d) { if (tok === state.token) $("#view").innerHTML = netHtml(d); }).catch(function () {}); }
  };
  function netHtml(d) {
    var ifs = (d.net && d.net.ifaces) || [];
    var devs = (d.io && d.io.devs) || [];
    var rows = ifs.map(function (i) {
      return "<tr><td class='mono'>" + esc(i.name) + "</td><td class='right num'>" + rate(i.rx_rate) + "</td><td class='right num'>" +
        rate(i.tx_rate) + "</td><td class='right num dim'>" + bytes(i.rx) + "</td><td class='right num dim'>" + bytes(i.tx) + "</td></tr>";
    }).join("") || "<tr><td colspan='5' class='empty'>无网卡</td></tr>";
    var ioRows = devs.map(function (v) {
      return "<tr><td class='mono'>" + esc(v.name) + "</td><td class='right num'>" + rate(v.r_rate) + "</td><td class='right num'>" +
        rate(v.w_rate) + "</td><td class='right num dim'>" + bytes(v.r) + " / " + bytes(v.w) + "</td></tr>";
    }).join("") || "<tr><td colspan='4' class='empty'>无数据</td></tr>";
    return '<div class="grid g-4">' +
      '<div class="card stat"><div class="label"><span>下行</span></div><div class="v">' + rate(d.net.rx_rate) + '</div></div>' +
      '<div class="card stat"><div class="label"><span>上行</span></div><div class="v">' + rate(d.net.tx_rate) + '</div></div>' +
      '<div class="card stat"><div class="label"><span>已建立连接</span></div><div class="v">' + num(d.conn.established, 0) + "</div></div>" +
      '<div class="card stat"><div class="label"><span>监听端口</span></div><div class="v">' + num(d.conn.listen, 0) + "</div></div></div>" +
      '<div class="grid g-2" style="margin-top:12px">' +
      '<div class="card flush"><div class="card-head"><h3>网卡</h3></div><div class="tbl-wrap"><table class="tbl"><thead><tr><th>接口</th><th class="right">当前下行</th><th class="right">当前上行</th><th class="right">累计下行</th><th class="right">累计上行</th></tr></thead><tbody>' + rows + "</tbody></table></div></div>" +
      '<div class="card flush"><div class="card-head"><h3>磁盘 IO</h3></div><div class="tbl-wrap"><table class="tbl"><thead><tr><th>设备</th><th class="right">读</th><th class="right">写</th><th class="right">累计读写</th></tr></thead><tbody>' + ioRows + "</tbody></table></div></div></div>";
  }

  /* ---------------- files ---------------- */
  PAGES.files = {
    title: "文件",
    render: function () {
      var p = state.filesPath || "/root";
      return api("files?path=" + encodeURIComponent(p)).catch(function (e) {
        if (p === "/root") { state.filesPath = "/"; return api("files?path=%2F"); }
        throw e;
      }).then(function (d) {
        state.filesPath = d.path;
        $("#page-sub").textContent = bytes(d.free) + " 可用";
        return filesHtml(d);
      });
    },
    after: filesEvents
  };
  function crumbs(path) {
    var parts = String(path).split("/").filter(Boolean);
    var acc = "";
    var html = '<div class="crumbs"><button data-go="/">/</button>';
    parts.forEach(function (p, i) {
      acc += "/" + p;
      // root button already is the leading slash; every deeper level needs its own
      html += (i ? '<span class="crumb-sep">/</span>' : "") + "<button data-go='" + esc(acc) + "'>" + esc(p) + "</button>";
    });
    return html + "</div>";
  }
  function filesHtml(d) {
    var rows = (d.entries || []).map(function (e) {
      var nm = e.dir ? "<a href='#' class='dir' data-dir='" + esc(e.path) + "'>" + esc(e.name) + "/</a>" : "<a href='#' data-file='" + esc(e.path) + "'>" + esc(e.name) + "</a>";
      return "<tr><td>" + nm + (e.link ? " <span class='chip'>链接</span>" : "") + "</td>" +
        "<td class='right num'>" + (e.dir ? "-" : bytes(e.size)) + "</td>" +
        "<td class='mono dim'>" + e.mode + "</td><td class='mono dim'>" + esc(e.user) + "</td>" +
        "<td class='dim nowrap'>" + dt(e.mtime) + "</td>" +
        "<td class='actions'><button class='btn sm ghost' data-act='edit' data-path='" + esc(e.path) + "' data-dir='" + (e.dir ? 1 : 0) + "'>" + (e.dir ? "进入" : "编辑") + "</button>" +
        "<button class='btn sm ghost' data-act='rename' data-path='" + esc(e.path) + "' data-name='" + esc(e.name) + "'>重命名</button>" +
        "<button class='btn sm ghost' data-act='del' data-path='" + esc(e.path) + "' data-dir='" + (e.dir ? 1 : 0) + "'>删除</button>" +
        (e.dir ? "" : "<a class='btn sm ghost' href='" + BASE + "api/file/download?path=" + encodeURIComponent(e.path) + "'>下载</a>") +
        "</td></tr>";
    }).join("") || "<tr><td colspan='6' class='empty'>空目录</td></tr>";
    return '<div class="toolbar">' + crumbs(d.path) +
      '<span class="spacer"></span>' +
      '<button class="btn" data-act="up">上级</button>' +
      '<button class="btn" data-act="mkdir">新建目录</button>' +
      '<button class="btn" data-act="newfile">新建文件</button>' +
      '<button class="btn" data-act="upload">上传</button>' +
      '<input type="file" id="file-input" class="hidden"></div>' +
      '<div class="card flush"><div class="tbl-wrap" style="max-height:calc(100vh - 240px)"><table class="tbl"><thead>' +
      "<tr><th>名称</th><th class='right'>大小</th><th>权限</th><th>属主</th><th>修改时间</th><th></th></tr></thead><tbody>" +
      rows + "</tbody></table></div></div>";
  }
  function filesEvents() {
    var view = $("#view");
    view.onclick = function (e) {
      var t = e.target.closest("a,button"); if (!t) return;
      if (t.hasAttribute("data-act")) {
        e.preventDefault();
        return fileAct(t);
      }
      if (t.hasAttribute("data-dir")) { e.preventDefault(); goFiles(t.getAttribute("data-dir")); return; }
      if (t.hasAttribute("data-file")) { e.preventDefault(); openFile(t.getAttribute("data-file"), false); return; }
      if (t.hasAttribute("data-go")) { e.preventDefault(); goFiles(t.getAttribute("data-go")); return; }
    };
    function fileAct(t) {
      var act = t.getAttribute("data-act");
      if (act === "up") { var up = state.filesPath.replace(/\/[^/]+\/?$/, "") || "/"; goFiles(up); }
      else if (act === "mkdir") { askName("新建目录", "目录名", function (v) { api("file/mkdir", { method: "POST", body: { path: state.filesPath + "/" + v } }).then(function () { PAGES.files.render().then(function (h) { $("#view").innerHTML = h; filesEvents(); }); }).catch(fail); }); }
      else if (act === "newfile") { askName("新建文件", "文件名", function (v) { openFile(state.filesPath + "/" + v, true); }); }
      else if (act === "upload") { $("#file-input").click(); }
      else if (act === "edit") { var dir = t.getAttribute("data-dir") === "1"; if (dir) goFiles(t.getAttribute("data-path")); else openFile(t.getAttribute("data-path"), false); }
      else if (act === "rename") {
        askName("重命名", "新名称", function (v) {
          var old = t.getAttribute("data-path");
          api("file/rename", { method: "POST", body: { path: old, to: state.filesPath + "/" + v } })
            .then(function () { reloadFiles(); }).catch(fail);
        }, t.getAttribute("data-name"));
      }
      else if (act === "del") {
        var isDir = t.getAttribute("data-dir") === "1";
        confirmBox("删除 " + t.getAttribute("data-path") + (isDir ? " 及其内容？" : "？"), function () {
          api("file/delete", { method: "POST", body: { path: t.getAttribute("data-path"), recursive: isDir, confirm: "1" } })
            .then(function () { reloadFiles(); }).catch(fail);
        }, true);
      }
    };
    var fi = $("#file-input");
    if (fi) fi.onchange = function () {
      var f = this.files[0]; if (!f) return;
      toast("上传中 " + f.name);
      fetch(BASE + "api/file/upload?path=" + encodeURIComponent(state.filesPath) + "&name=" + encodeURIComponent(f.name),
        { method: "POST", headers: { "X-BK": "1" }, body: f, credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (j) { if (!j.ok) throw new Error(j.error); toast("已上传"); reloadFiles(); })
        .catch(fail);
    };
  }
  function reloadFiles() {
    api("files?path=" + encodeURIComponent(state.filesPath)).then(function (d) {
      state.filesPath = d.path;
      $("#page-sub").textContent = bytes(d.free) + " 可用";
      $("#view").innerHTML = filesHtml(d); filesEvents();
    }).catch(fail);
  }
  function goFiles(p) {
    state.filesPath = p;
    PAGES.files.render().then(function (h) { $("#view").innerHTML = h; filesEvents(); }).catch(fail);
  }
  function askName(title, label, cb, def) {
    var body = modal(title, '<label class="field"><span>' + esc(label) + '</span><input id="ask-in" value="' + esc(def || "") + '"></label>',
      '<button class="btn" data-x="no">取消</button><button class="btn primary" data-x="yes">确定</button>');
    var inp = $("#ask-in", body);
    inp.focus(); inp.select();
    $("#modal-foot").onclick = function (e) {
      var x = e.target.getAttribute("data-x"); if (!x) return;
      var v = inp.value.trim();
      closeModal();
      if (x === "yes" && v) cb(v);
    };
    inp.onkeydown = function (e) { if (e.key === "Enter") { var v = inp.value.trim(); closeModal(); if (v) cb(v); } };
  }
  function openFile(path, isNew) {
    var load = isNew ? Promise.resolve({ content: "", path: path, mode: "644" }) : api("file?path=" + encodeURIComponent(path));
    load.then(function (d) {
      modal(d.path, '<textarea id="ed" spellcheck="false">' + esc(d.content || "") + "</textarea>" +
        '<div class="dim mono" style="margin-top:8px;font-size:11px">' + bytes((d.content || "").length) + " · 权限 " + esc(d.mode || "") + "</div>",
        '<button class="btn" data-x="chmod">权限</button>' +
        '<button class="btn danger" data-x="del">删除</button>' +
        '<span class="spacer"></span>' +
        '<button class="btn" data-x="no">关闭</button>' +
        '<button class="btn primary" data-x="save">保存</button>');
      var ta = $("#ed");
      $("#modal-foot").onclick = function (e) {
        var x = e.target.getAttribute("data-x"); if (!x) return;
        if (x === "no") return closeModal();
        if (x === "save") {
          api("file/save", { method: "POST", body: { path: path, content: ta.value } })
            .then(function () { toast("已保存"); closeModal(); reloadFiles(); }).catch(fail);
        }
        if (x === "del") {
          confirmBox("删除 " + path + "？", function () {
            api("file/delete", { method: "POST", body: { path: path, confirm: "1" } })
              .then(function () { closeModal(); reloadFiles(); }).catch(fail);
          }, true);
        }
        if (x === "chmod") {
          askName("修改权限", "八进制权限（如 644）", function (v) {
            api("file/chmod", { method: "POST", body: { path: path, mode: v } })
              .then(function () { toast("权限已修改"); }).catch(fail);
          }, "644");
        }
      };
    }).catch(fail);
  }

  /* ---------------- cron ---------------- */
  PAGES.cron = {
    title: "计划任务",
    render: function () {
      return api("cron").then(function (d) {
        var jobs = (d.jobs || []).filter(function (j) { return j.type === "job"; }).map(function (j) {
          return "<tr><td class='mono'>" + esc(j.schedule) + "</td><td class='mono'>" + esc(j.cmd) + "</td></tr>";
        }).join("") || "<tr><td colspan='2' class='empty'>暂无任务</td></tr>";
        var files = (d.files || []).map(function (f) {
          return "<tr><td class='mono'>" + esc(f.path) + "</td><td class='right num dim'>" + bytes(f.size) + "</td><td class='dim nowrap'>" + dt(f.mtime) + "</td></tr>";
        }).join("") || "<tr><td colspan='3' class='empty'>无 /etc/cron.d 文件</td></tr>";
        var st = svcState(d.service.state);
        return '<div class="toolbar"><span class="dim">' + esc(d.service.name) + " · " + esc(st) +
          '</span><span class="spacer"></span><button class="btn primary" id="cron-save">保存</button></div>' +
          '<div class="card" style="padding:0"><textarea id="cron-text" spellcheck="false" placeholder="分 时 日 月 周 命令" ' +
          'style="min-height:200px;border:0;border-radius:12px">' + esc(d.raw || "") + "</textarea></div>" +
          '<div class="grid g-2" style="margin-top:12px">' +
          '<div class="card flush"><div class="card-head"><h3>已解析任务</h3></div><div class="tbl-wrap" style="max-height:240px"><table class="tbl"><thead><tr><th>时间</th><th>命令</th></tr></thead><tbody>' + jobs + "</tbody></table></div></div>" +
          '<div class="card flush"><div class="card-head"><h3>系统 cron 文件</h3></div><div class="tbl-wrap" style="max-height:240px"><table class="tbl"><thead><tr><th>路径</th><th class="right">大小</th><th>修改</th></tr></thead><tbody>' + files + "</tbody></table></div></div></div>";
      });
    },
    after: function () {
      var btn = $("#cron-save");
      if (btn) btn.onclick = function () {
        api("cron/save", { method: "POST", body: { text: $("#cron-text").value } })
          .then(function (r) { toast("已保存"); setPage("cron"); })
          .catch(fail);
      };
    }
  };

  /* ---------------- logs ---------------- */
  PAGES.logs = {
    title: "日志",
    render: function () {
      return api("logs").then(function (d) {
        state.logFiles = d.rows || [];
        var opts = (d.rows || []).slice(0, 200).map(function (f) {
          return '<option value="' + esc(f.path) + '">' + esc(f.path.replace("/var/log/", "")) + "</option>";
        }).join("") + '<option value="__journal">journalctl（系统日志）</option><option value="__panel">面板错误日志</option>';
        return '<div class="toolbar"><select id="log-sel" style="max-width:420px">' + opts + "</select>" +
          '<select id="log-lines"><option>200</option><option>500</option><option>1000</option><option>2000</option></select>' +
          '<button class="btn" id="log-load">查看</button><span class="spacer"></span><span class="dim" id="log-meta"></span></div>' +
          '<pre class="log" id="log-pre">选择日志文件后点击查看</pre>';
      });
    },
    after: function () {
      $("#log-load").onclick = function () {
        var p = $("#log-sel").value, n = $("#log-lines").value;
        var url = p === "__journal" ? "log?journal=1&lines=" + n : p === "__panel" ? "log?panel=1&lines=" + n : "log?path=" + encodeURIComponent(p) + "&lines=" + n;
        $("#log-pre").textContent = "加载中…";
        api(url).then(function (d) {
          $("#log-pre").textContent = d.content || "(空)";
          $("#log-meta").textContent = d.meta && d.meta.size ? bytes(d.meta.size) : "";
        }).catch(function (e) { $("#log-pre").textContent = e.message; });
      };
      $("#log-sel").onchange = function () { $("#log-load").click(); };
      $("#log-load").click();
    }
  };

  /* ---------------- ssh ---------------- */
  PAGES.ssh = {
    title: "SSH 记录",
    render: function () {
      state.sshWin = state.sshWin || "7d";
      return api("ssh?window=" + state.sshWin).then(function (d) {
        var winBar = '<div class="toolbar"><div class="seg" id="ssh-win">' +
          [["today", "今天"], ["7d", "近 7 天"], ["30d", "近 30 天"], ["all", "全部"]].map(function (x) {
            return '<button data-w="' + x[0] + '" class="' + (state.sshWin === x[0] ? "on" : "") + '">' + x[1] + "</button>";
          }).join("") + '</div><span class="spacer"></span><span class="dim">' +
          (d.count || 0) + " 条 · " + esc(d.window_label || "") + "</span></div>";
        var rows = (d.items || []).map(function (it) {
          return "<tr><td><span class='chip " + (it.ok ? "ok" : "bad") + "'>" + (it.ok ? "成功" : "失败") + "</span></td>" +
            "<td class='mono'>" + esc(it.user) + "</td><td class='mono'>" + esc(it.ip) + "</td>" +
            "<td class='mono dim'>" + esc(authLabel(it.method)) + "</td><td class='dim nowrap'>" + esc(it.time || "") + "</td></tr>";
        }).join("") || "<tr><td colspan='5' class='empty'>未找到认证日志（可能只有 journald 记录）</td></tr>";
        var ips = (d.top_failed_ips || []).map(function (x) {
          return "<span class='badge mono'>" + esc(x.ip) + " <b>" + x.count + "</b></span>";
        }).join("") || "<span class='dim'>无</span>";
        var lis = (d.listen || []).map(function (x) { return String(x.addr || "") + ":" + x.port; });
        var has6 = (d.listen || []).some(function (x) { return String(x.addr || "").indexOf(":") >= 0; });
        $("#page-sub").textContent = "sshd 监听 " + (lis.join(" · ") || "未读取到") +
          (!lis.length || has6 ? "" : " · 未监听 IPv6，v6 不会有登录记录");
        var fb = (d.fallback || []).slice(0, 8).map(function (l) { return "<li class='mono'>" + esc(l) + "</li>"; }).join("");
        return (d.hint ? '<div class="warn-box"><span>' + esc(d.hint) + '</span><span class="spacer"></span></div>' : "") +
          winBar +
          '<div class="grid g-4">' +
          '<div class="card stat"><div class="label"><span>成功登录</span></div><div class="v">' + d.accepted + "</div></div>" +
          '<div class="card stat"><div class="label"><span>失败尝试</span></div><div class="v bad">' + d.failed + "</div></div>" +
          '<div class="card stat"><div class="label"><span>最近成功</span></div><div class="v" style="font-size:15px">' + (d.last_login ? esc(d.last_login.user) + " @ " + esc(d.last_login.ip) : "-") + "</div></div>" +
          '<div class="card stat"><div class="label"><span>日志来源</span></div><div class="v" style="font-size:15px">' + esc((d.source || []).join(", ") || "-") + "</div></div>" +
          '<div class="card flush" data-span="3"><div class="card-head"><h3>记录</h3></div>' +
          '<div class="tbl-wrap" style="max-height:calc(100vh - 330px)"><table class="tbl"><thead><tr><th>结果</th><th>用户</th><th>来源</th><th>方式</th><th>时间</th></tr></thead><tbody>' + rows + "</tbody></table></div></div>" +
          '<div class="card"><h3>失败来源 TOP</h3><div class="pill-row">' + ips + "</div></div>" +
          (fb ? '<div class="card" data-span="4"><h3>最近登录（last）</h3><ul class="list-plain">' + fb + "</ul></div>" : "") +
          "</div>";
      });
    }
  };

  PAGES.ssh.after = function () {
    var seg = $("#ssh-win");
    if (seg) seg.onclick = function (e) {
      var b = e.target.closest("button");
      if (!b) return;
      state.sshWin = b.getAttribute("data-w");
      setPage("ssh");
    };
  };

  function jailEditor(btn) {
    var name = btn.getAttribute("data-edit");
    var mv = btn.getAttribute("data-maxretry") || "", fv = btn.getAttribute("data-findtime") || "",
        bv = btn.getAttribute("data-bantime") || "";
    var presets = [["1 小时", 3600], ["1 天", 86400], ["7 天", 604800], ["30 天", 2592000],
      ["1 年", 31536000], ["永久", -1]];
    var body = '<div class="form-row"><span>最大重试次数</span><div class="field-inline"><input id="je-mr" type="number" min="1" max="1000" value="' + esc(mv) + '" style="width:150px"><span class="dim">次</span></div></div>' +
      '<div class="form-row"><span>检测窗口</span><div class="field-inline"><input id="je-ft" type="number" min="10" max="2592000" value="' + esc(fv) + '" style="width:150px"><span class="dim">秒</span></div></div>' +
      '<div class="form-row"><span>封禁时长</span><div class="field-inline"><input id="je-bt" type="number" value="' + esc(bv) + '" style="width:150px">' +
      '<span class="dim" id="je-bt-prev">' + fmtDur(bv) + "</span></div></div>" +
      '<div class="pill-row">' + presets.map(function (p) {
        return '<button class="btn sm ghost" data-bt="' + p[1] + '">' + p[0] + "</button>";
      }).join("") + "</div>" +
      '<div class="dim" style="font-size:11.5px;margin-top:8px">封禁时长最长 100 年，填 -1 为永久封禁。写入 /etc/fail2ban/jail.local 后自动重载，原文件备份到 data/backups/。</div>';
    var foot = '<button class="btn" id="je-cancel">取消</button><button class="btn primary" id="je-save">保存</button>';
    modal("编辑规则组 " + name, body, foot);
    var bt = $("#je-bt");
    var prev = function () { $("#je-bt-prev").textContent = fmtDur(bt.value); };
    bt.oninput = prev;
    $$("[data-bt]", $("#modal-body")).forEach(function (b) {
      b.onclick = function () { bt.value = b.getAttribute("data-bt"); prev(); };
    });
    $("#je-cancel").onclick = closeModal;
    $("#je-save").onclick = function () {
      var payload = { name: name, maxretry: $("#je-mr").value, findtime: $("#je-ft").value, bantime: bt.value };
      api("f2b/jail/save", { method: "POST", body: payload }).then(function (r) {
        toast(r.message || "已保存");
        closeModal();
        setPage("f2b");
      }).catch(fail);
    };
  }

  /* ---------------- region restriction ---------------- */
  PAGES.geo = {
    title: "地区限制",
    render: function () { return api("geo").then(geoHtml); },
    after: function (tok) { geoEvents(tok); },
    refresh: function (tok) {
      // Only the status strip is repainted. Repainting the form would wipe
      // whatever the operator was typing (checkboxes, regions, whitelist).
      api("geo", { idle: true }).then(function (d) {
        if (tok !== state.token || state.page !== "geo") return;
        geoPaintStatus(d);
      }).catch(function () {});
    },
    timer: 5000
  };


  /* ---- region picker: continent tabs, provinces with their cities ---- */
  var geoCat = null;        // catalogue from /api/geo/regions
  var geoTab = "cn";        // active tab
  var geoOpen = {};         // province -> children expanded?

  function geoTabsHtml() {
    if (!geoCat) return '<div class="dim" style="padding:10px 0">正在读取地区目录…</div>';
    if (!geoCat.ready) return '<div class="dim" style="padding:10px 0">IP 归属地库未安装，无法列出地区</div>';
    var tabs = (geoCat.tabs || []).map(function (t) {
      return '<button class="geo-tab' + (t.key === geoTab ? " on" : "") + '" data-geo-tab="' + esc(t.key) + '">' +
        esc(t.label) + '<span class="geo-n">' + (t.items || []).length + "</span></button>";
    }).join("");
    var cur = (geoCat.tabs || []).filter(function (t) { return t.key === geoTab; })[0];
    var items = cur ? (cur.items || []).map(function (it) {
      var hasKids = (it.children || []).length > 0;
      var open = !!geoOpen[it.value];
      var html = '<span class="geo-item">' +
        '<button class="btn sm ghost" data-geo-add="' + esc(it.value) + '">' + esc(it.label) + "</button>" +
        (hasKids ? '<button class="geo-exp' + (open ? " on" : "") + '" data-geo-exp="' + esc(it.value) +
          '" title="' + (open ? "收起" : "展开") + '下辖城市" aria-label="展开">' +
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" ' +
          'stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"/></svg></button>' : "") + "</span>";
      if (hasKids && open) {
        html += '<div class="geo-kids">' + it.children.map(function (c) {
          return '<button class="btn sm ghost" data-geo-add="' + esc(c.value) + '">' + esc(c.label) + "</button>";
        }).join("") + "</div>";
      }
      return html;
    }).join("") : "";
    return '<div class="geo-tabs">' + tabs + "</div>" +
      '<div class="geo-items">' + (items || '<span class="dim">这一组没有条目</span>') + "</div>" +
      '<div class="dim" style="font-size:11.5px;margin-top:8px">点名称添加整项；右侧带箭头的是有下辖城市的，点箭头展开。' +
      "中国香港、中国澳门、中国台湾列在「亚洲」里。</div>";
  }

  function geoPaintPicker() {
    var box = $("#geo-picker");
    if (box) box.innerHTML = geoTabsHtml();
  }

  function geoLoadCatalogue() {
    return api("geo/regions").then(function (d) {
      geoCat = d;
      geoPaintPicker();
    }).catch(function () {
      geoCat = { ready: false, tabs: [] };
      geoPaintPicker();
    });
  }

  function geoStatusInner(d) {
    var r = d.rule || {}, me = d.me || {}, dec = d.decision || {};
    var pend = d.pending;
    return (pend ? '<div class="warn-box"><span>规则已生效，<b id="geo-left">' + pend.left +
        "</b> 秒内未确认将自动回滚（防止把自己锁在外面）</span><span class='spacer'></span>" +
        '<button class="btn sm primary" data-geo-act="confirm">确认保留</button>' +
        '<button class="btn sm" data-geo-act="revert">立即回滚</button></div>' : "") +
      '<div class="grid g-3 no-ms">' +
        '<div class="card stat"><div class="label"><span>当前状态</span></div><div class="v" style="font-size:17px">' +
          (r.enabled ? "<span class='bad'>限制中</span>" : "<span class='ok'>未限制</span>") + "</div>" +
          '<div class="dim" style="margin-top:8px;font-size:11.5px">' +
          (r.mode === "deny" ? "禁止下列地区" : "只允许下列地区") + "</div></div>" +
        '<div class="card stat"><div class="label"><span>你的 IP</span></div><div class="v mono" style="font-size:16px">' +
          esc(me.ip || "-") + "</div>" +
          '<div class="dim" style="margin-top:8px;font-size:11.5px">' + esc(me.region || me.error || "未知") + "</div></div>" +
        '<div class="card stat"><div class="label"><span>本次判定</span></div><div class="v" style="font-size:17px">' +
          (dec.allowed ? "<span class='ok'>放行</span>" : "<span class='bad'>拦截</span>") + "</div>" +
          '<div class="dim" style="margin-top:8px;font-size:11.5px">' + esc(dec.reason || "") + "</div></div>" +
      "</div>";
  }

  function geoInner(d) {
    var r = d.rule || {}, me = d.me || {}, db = d.db || {}, dec = d.decision || {};
    var pend = d.pending;
    var regions = (r.regions || []).map(function (x) {
      return "<span class='chip mono picked'>" + esc(x) +
        "<button class='chip-x' data-geo-del='" + esc(x) + "' title='移除'>×</button></span>";
    }).join("") || "<span class='dim'>还没有地区，添加后规则才有意义</span>";
    var allowIps = (r.allow_ips || []).join("\n");
    var tabs = geoTabsHtml();

    return '<div class="grid geo-main no-ms">' +
        '<div class="card"><h3>规则</h3>' +
          '<div class="geo-opts">' +
            '<label class="geo-opt"><input type="checkbox" id="geo-enabled"' + (r.enabled ? " checked" : "") + '><span>启用地区访问限制</span></label>' +
            '<label class="geo-opt"><input type="checkbox" id="geo-private"' + (r.bypass_private ? " checked" : "") + '><span>本机与内网始终放行</span></label>' +
            '<label class="geo-opt wide"><span>模式</span><select id="geo-mode">' +
              '<option value="allow"' + (r.mode !== "deny" ? " selected" : "") + ">只允许列表内地区</option>" +
              '<option value="deny"' + (r.mode === "deny" ? " selected" : "") + ">禁止列表内地区</option></select></label>" +
          "</div>" +
          '<h3 class="sub">地区<span class="spacer"></span><span class="dim" style="font-weight:400">国家 | 省 | 市，逐级收窄</span></h3>' +
          '<div class="pill-row" id="geo-regions">' + regions + "</div>" +
          '<div class="field-inline" style="margin-top:10px">' +
            '<input id="geo-add" placeholder="手动输入，例如：中国 或 中国|某省" style="flex:1;min-width:0">' +
            '<button class="btn sm" id="geo-add-btn">添加</button>' +
          "</div>" +
          '<div class="geo-picker" id="geo-picker">' + tabs + "</div>" +
          '<h3 class="sub">白名单 IP<span class="spacer"></span><span class="dim" style="font-weight:400">IP 或 CIDR，始终放行</span></h3>' +
          '<textarea id="geo-ips" rows="3" placeholder="每行一个，例如 1.2.3.4 或 8.8.8.0/24">' + esc(allowIps) + "</textarea>" +
          '<div class="dim" style="font-size:11.5px;margin-top:6px">建议把你自己的出口 IP 加进来。万一被规则挡在外面，用 SSH 执行 <code class="mono">bk geo clear</code> 立即解除。</div>' +
          '<div class="form-actions"><button class="btn primary" id="geo-save">保存并生效</button>' +
            '<button class="btn" id="geo-clear">清除限制</button></div></div>' +
        '<div class="stack">' +
          '<div class="card"><h3>查询归属地</h3>' +
            '<div class="field-inline"><input id="geo-q" placeholder="输入 IP 地址" style="flex:1;min-width:0"><button class="btn sm" id="geo-q-btn">查询</button></div>' +
            '<div id="geo-q-out" class="dim" style="margin-top:10px;font-size:12px"></div></div>' +
          '<div class="card"><h3>IP 归属地库</h3>' +
            '<table class="tbl"><thead><tr><th>库</th><th>状态</th><th class="right">大小</th></tr></thead><tbody>' +
            ["v4", "v6"].map(function (k) {
              var it = db[k] || {};
              return "<tr><td class='mono'>IPv" + k.slice(1) + "</td><td>" +
                (it.installed ? "<span class='chip ok'>已安装</span>" : "<span class='chip bad'>未安装</span>") +
                "</td><td class='right num'>" + (it.installed ? bytes(it.size) : "-") + "</td></tr>";
            }).join("") + "</tbody></table>" +
            '<div class="dim mono" style="font-size:11px;margin-top:8px;word-break:break-all">' + esc((db.v4 || {}).path || "") + "</div>" +
            '<div class="dim" style="font-size:11.5px;margin-top:6px">开源 ip2region 离线库（Apache-2.0），国家 / 省 / 市三级，查询约 0.05 毫秒。库不随面板升级覆盖。</div>' +
            '<div class="form-actions"><button class="btn" id="geo-db-btn">下载 / 更新 IP 库</button></div>' +
            '<div id="geo-db-out" class="dim mono" style="font-size:11.5px;margin-top:8px"></div></div>' +
        "</div>" +
      "</div>";
  }

  function geoHtml(d) {
    return '<div id="geo-root"><div id="geo-status">' + geoStatusInner(d) + '</div>' +
      '<div id="geo-form">' + geoInner(d) + "</div></div>";
  }

  function geoPaintStatus(d) {
    var box = $("#geo-status");
    if (!box) return;
    box.innerHTML = geoStatusInner(d);
    geoTick();
  }

  // Countdown runs locally: the server only has to be asked once the timer ends,
  // so the form never has to be repainted while it is being edited.
  var geoTimer = null;
  function geoTick() {
    if (geoTimer) { clearInterval(geoTimer); geoTimer = null; }
    var el = $("#geo-left");
    if (!el) return;
    var left = parseInt(el.textContent, 10) || 0;
    geoTimer = setInterval(function () {
      if (state.page !== "geo" || !document.body.contains(el)) {
        clearInterval(geoTimer); geoTimer = null; return;
      }
      left -= 1;
      if (left <= 0) {
        clearInterval(geoTimer); geoTimer = null;
        PAGES.geo.refresh(state.token);     // server reverted, ask again
        return;
      }
      el.textContent = String(left);
    }, 1000);
  }

  function geoReload() {
    return api("geo").then(function (d) {
      if (state.page !== "geo") return;
      var root = $("#geo-root");
      if (!root) return;
      root.innerHTML = '<div id="geo-status">' + geoStatusInner(d) + '</div>' +
        '<div id="geo-form">' + geoInner(d) + "</div>";
      geoEvents();
      geoPaintPicker();
    }).catch(function () {});
  }

  function geoCollect() {
    var regions = [];
    $$("#geo-regions .chip").forEach(function (c) {
      var b = c.querySelector("[data-geo-del]");
      if (b) regions.push(b.getAttribute("data-geo-del"));
    });
    var ips = ($("#geo-ips").value || "").split("\n").map(function (x) { return x.trim(); }).filter(Boolean);
    return {
      enabled: $("#geo-enabled").checked,
      mode: $("#geo-mode").value,
      bypass_private: $("#geo-private").checked,
      regions: regions,
      allow_ips: ips
    };
  }

  function geoEvents() {
    geoTick();
    if (!geoCat) geoLoadCatalogue();
    var add = function (v) {
      if (!v) return;
      var cur = geoCollect().regions;
      if (cur.indexOf(v) < 0) cur.push(v);
      var box = $("#geo-regions");
      var html = cur.map(function (x) {
        return "<span class='chip mono'>" + esc(x) + "<button class='chip-x' data-geo-del='" + esc(x) + "' title='移除'>×</button></span>";
      }).join("");
      box.innerHTML = html;
      $("#geo-add").value = "";
    };
    var a = $("#geo-add-btn");
    if (a) a.onclick = function () { add($("#geo-add").value.trim()); };
    var picker = $("#geo-picker");
    if (picker) picker.onclick = function (e) {
      var tb = e.target.closest("[data-geo-tab]");
      if (tb) { geoTab = tb.getAttribute("data-geo-tab"); geoOpen = {}; geoPaintPicker(); return; }
      var ex = e.target.closest("[data-geo-exp]");
      if (ex) {
        var v = ex.getAttribute("data-geo-exp");
        geoOpen[v] = !geoOpen[v];
        geoPaintPicker();
        return;
      }
      var ad = e.target.closest("[data-geo-add]");
      if (ad) { add(ad.getAttribute("data-geo-add")); return; }
    };
    var inp = $("#geo-add");
    if (inp) inp.onkeydown = function (e) { if (e.key === "Enter") { e.preventDefault(); add(inp.value.trim()); } };
    var root = $("#geo-root");
    if (root) root.onclick = function (e) {
      var act = e.target.closest("[data-geo-act]");
      if (act) {
        var name = act.getAttribute("data-geo-act");
        api("geo/" + name, { method: "POST", body: {} }).then(function () {
          toast(name === "confirm" ? "已确认保留" : "已回滚");
          geoReload();
        }).catch(fail);
        return;
      }
      var b = e.target.closest("[data-geo-add],[data-geo-del]");
      if (!b) return;
      if (b.hasAttribute("data-geo-add")) { add(b.getAttribute("data-geo-add")); return; }
      var del = b.getAttribute("data-geo-del");
      var cur = geoCollect().regions.filter(function (x) { return x !== del; });
      $("#geo-regions").innerHTML = cur.map(function (x) {
        return "<span class='chip mono picked'>" + esc(x) + "<button class='chip-x' data-geo-del='" + esc(x) + "' title='移除'>×</button></span>";
      }).join("") || "<span class='dim'>尚未添加地区</span>";
    };
    var sv = $("#geo-save");
    if (sv) sv.onclick = function () {
      var body = geoCollect();
      if (body.enabled && !body.regions.length) return toast("请先添加至少一个地区", true);
      confirmBox(body.enabled
        ? "保存后立即生效。若规则把自己挡在外面，" + (120) + " 秒内不确认会自动回滚；也可以随时用 SSH 执行 bk geo clear。"
        : "保存规则（当前为未启用状态）？", function () {
        sv.disabled = true;
        api("geo/rule", { method: "POST", body: body }).then(function (r) {
          toast(r.pending ? "已生效，请确认" : "已保存");
          geoReload();
        }).catch(function (e) { sv.disabled = false; fail(e); });
      });
    };

    var cl = $("#geo-clear");
    if (cl) cl.onclick = function () {
      confirmBox("立即关闭地区访问限制？", function () {
        api("geo/clear", { method: "POST", body: {} }).then(function () { toast("已清除"); geoReload(); }).catch(fail);
      });
    };
    var qb = $("#geo-q-btn");
    if (qb) qb.onclick = function () {
      var ip = $("#geo-q").value.trim();
      if (!ip) return toast("请输入 IP", true);
      api("geo/lookup", { method: "POST", body: { ip: ip } }).then(function (d) {
        var dec = d.decision || {};
        $("#geo-q-out").innerHTML = d.found
          ? "<div><b>" + esc(d.ip) + "</b></div><div>归属地：" + esc([d.country, d.province, d.city].filter(function (x) { return x && x !== "0"; }).join(" / ")) +
            "</div><div>运营商：" + esc(d.isp || "-") + "（" + esc(d.cc || "-") + "）</div>" +
            "<div>按当前规则：" + (dec.allowed ? "<span class='ok'>放行</span>" : "<span class='bad'>拦截</span>") + " · " + esc(dec.reason || "") + "</div>"
          : "<span class='bad'>" + esc(d.error || "未查到") + "</span>";
      }).catch(fail);
    };
    var db = $("#geo-db-btn");
    if (db) db.onclick = function () {
      db.disabled = true;
      $("#geo-db-out").textContent = "正在下载，v4 约 11 MB、v6 约 37 MB，请稍候…";
      api("geo/db", { method: "POST", body: { versions: [4, 6] } }).then(function (r) {
        db.disabled = false;
        var lines = Object.keys(r.report || {}).map(function (k) {
          var v = r.report[k];
          return k + "：" + (v.ok ? "完成 " + bytes(v.size) : "失败 " + (v.error || ""));
        });
        $("#geo-db-out").innerHTML = lines.map(esc).join("<br>");
        geoReload();
      }).catch(function (e) { db.disabled = false; $("#geo-db-out").textContent = "失败：" + (e.message || e); });
    };
  }

  /* ---------------- firewall ---------------- */
  function fwStateWord(d) {
    return d.pending ? "验证中" : d.enabled ? "接管中" : "未接管";
  }

  function fwStatusHtml(d) {
    var detail = d.pending ? "新连接通过后自动确认"
      : d.enabled ? "自 " + dt(d.active_since) + " 起"
      : (d.last && d.last.reason === "panel_start") ? "面板重启时已自动解除"
      : "当前没有写入任何规则";
    var policy = ["v4 " + ((d.policy || {}).v4 || "-")];
    if (d.ipv6) policy.push("v6 " + ((d.policy || {}).v6 || "-"));
    var ssh = (d.ssh_ports || []).join(" ") || "-";
    return '<div class="grid g-4 no-ms">' +
      statCard({ label: "接管", aux: d.supported ? "iptables" : "不可用",
                 value: fwStateWord(d), detail: detail }) +
      statCard({ label: "面板端口", aux: d.ipv6 ? "v4 + v6" : "v4",
                 value: String(d.panel_port || "-"),
                 detail: "INPUT 策略 " + policy.join(" · ") }) +
      statCard({ label: "SSH 端口", aux: "自动检测", value: ssh,
                 detail: (d.ssh_ports || []).length ? "接管时始终放行" : "未检测到，拒绝接管" }) +
      statCard({ label: "放行端口", aux: "TCP + UDP",
                 value: String((d.allow_ports || []).length),
                 detail: (d.deny_ips || []).length + " 个地址被拒绝" }) +
      "</div>";
  }

  function fwBanner(d) {
    var h = "";
    if (d.pending) {
      var what = d.pending.source === "cli"
        ? "命令行接管等待 <b>bk fw confirm</b>：" + (d.pending.left || 0) + " 秒后自动解除"
        : "规则已写入，正在验证新连接：<b id=\"fw-left\">" + (d.pending.left || 0) +
          "</b> 秒内没有确认就自动解除";
      h += '<div class="warn-box"><span>' + what + "</span>" +
        '<span class="spacer"></span><button class="btn sm" data-fw-act="off">立即解除</button></div>';
    }
    (d.warnings || []).forEach(function (w) {
      h += '<div class="warn-box"><span>' + esc(w) + "</span></div>";
    });
    return h;
  }

  function fwActionsHtml(d) {
    if (!d.supported) return "";
    if (d.enabled || d.pending) {
      return '<button class="btn primary" data-fw-act="arm">保存并重新验证</button>' +
        '<button class="btn danger" data-fw-act="off">解除接管</button>';
    }
    return '<button class="btn" data-fw-act="save">保存规则</button>' +
      '<button class="btn primary" data-fw-act="arm">启用接管</button>';
  }

  function fwDiagHtml(d) {
    var jump = Object.keys(d.jump || {}).map(function (k) {
      return k + (d.jump[k] === 0 ? " 已挂载" : " 未挂载");
    }).join(" · ") || "-";
    var pol = ["v4 " + ((d.policy || {}).v4 || "-")];
    if (d.ipv6) pol.push("v6 " + ((d.policy || {}).v6 || "-"));
    var last = d.last || {};
    var lastText = last.ts ? esc(last.event || "-") +
      (last.reason ? " · " + esc(last.reason) : "") + " · " + dt(last.ts) : "-";
    return '<div class="card" id="fw-diag"><h3>诊断</h3><dl class="kv">' +
      "<dt>后端</dt><dd>" + (d.supported ? "iptables" : esc(d.reason || "不可用")) + "</dd>" +
      "<dt>IPv6</dt><dd>" + (d.ipv6
        ? "全局地址 · " + (d.v6 ? "ip6tables 就绪" : "缺少 ip6tables") : "未启用") + "</dd>" +
      '<dt>INPUT 策略</dt><dd class="mono">' + esc(pol.join(" · ")) + "</dd>" +
      "<dt>规则链</dt><dd>" + esc(jump) + "</dd>" +
      "<dt>最近</dt><dd style='font-size:11px'>" + lastText + "</dd>" +
      "</dl><div class='fw-escape'>SSH 自救：<code class='mono'>bk fw off</code></div></div>";
  }

  function fwRulesHtml(d) {
    var text = "";
    ["v4", "v6"].forEach(function (k) {
      var lines = (d.rules || {})[k];
      if (lines == null) return;
      text += (text ? "\n" : "") + "## " + k + "\n" + (lines.length ? lines.join("\n") : "(未挂载)");
    });
    return '<div class="card flush" id="fw-rules"><div class="card-head"><h3>规则链 BKFW</h3></div>' +
      '<div class="card-body"><pre class="log fw-rules">' + esc(text || "(未挂载)") + "</pre></div></div>";
  }

  function fwChip(p) {
    return '<span class="chip mono picked">' + p +
      '<button class="chip-x" data-fw-del="' + p + '" title="移除">×</button></span>';
  }

  function fwForm(d) {
    var ssh = (d.ssh_ports || []).join(" · ") || "-";
    var ports = (d.allow_ports || []).map(fwChip).join("");
    return '<div class="grid fw-main no-ms">' +
      '<div class="card"><h3>接管</h3>' +
        '<div class="fw-fixed">' +
          '<span class="chip ok">面板 ' + (d.panel_port || "-") + "</span>" +
          '<span class="chip ok">SSH ' + esc(ssh) + "</span>" +
        "</div>" +
        '<h3 class="sub">放行端口</h3>' +
        '<div class="pill-row" id="fw-ports">' + (ports || '<span class="dim">仅面板与 SSH</span>') + "</div>" +
        '<div class="field-inline fw-add"><input id="fw-pnew" placeholder="80 / 443 / 8443" inputmode="numeric">' +
          '<button class="btn sm" data-fw-act="add">添加</button></div>' +
        '<h3 class="sub">封禁 IP</h3>' +
        '<textarea id="fw-deny" rows="4" placeholder="1.2.3.4 或 10.0.0.0/8，每行一个">' +
          esc((d.deny_ips || []).join("\n")) + "</textarea>" +
        '<div class="form-actions" id="fw-actions">' + fwActionsHtml(d) + "</div>" +
      "</div>" +
      '<div class="stack">' + fwDiagHtml(d) + fwRulesHtml(d) + "</div>" +
    "</div>";
  }

  function fwUnsupported(d) {
    return '<div class="card"><h3>不可用</h3>' +
      '<p class="fw-reason">' + esc(d.reason || "当前环境不支持") + "</p>" +
      (d.suggest ? '<pre class="fw-code">' + esc(d.suggest) + "</pre>" : "") +
      '<div class="fw-escape">终端自救：<code class="mono">bk fw off</code></div></div>';
  }

  function fwHtml(d) {
    $("#page-sub").textContent = d.supported
      ? "iptables · 面板端口 " + (d.panel_port || "-") +
        " · SSH " + ((d.ssh_ports || []).join(", ") || "-")
      : (d.reason || "防火墙不可用");
    return '<div id="fw-root"><div id="fw-status">' + fwStatusHtml(d) + fwBanner(d) + "</div>" +
      (d.supported ? fwForm(d) : fwUnsupported(d)) + "</div>";
  }

  function fwPaintPorts() {
    var box = $("#fw-ports");
    if (!box) return;
    box.innerHTML = (state.fwPorts || []).map(fwChip).join("") ||
      '<span class="dim">仅面板与 SSH</span>';
  }

  function fwAddPorts() {
    var inp = $("#fw-pnew");
    if (!inp) return;
    var parts = (inp.value || "").split(/[,，\s]+/).filter(Boolean);
    var added = 0;
    parts.forEach(function (x) {
      var n = parseInt(x, 10);
      if (!isNaN(n) && n >= 1 && n <= 65535 && (state.fwPorts || []).indexOf(n) < 0) {
        state.fwPorts.push(n);
        added++;
      }
    });
    if (!added) { toast("请输入 1-65535 的端口", true); return; }
    state.fwPorts.sort(function (a, b) { return a - b; });
    inp.value = "";
    fwPaintPorts();
  }

  function fwPayload() {
    var deny = ($("#fw-deny") || {}).value || "";
    return {
      allow_ports: (state.fwPorts || []).slice(),
      deny_ips: deny.split(/\r?\n/).map(function (x) { return x.trim(); }).filter(Boolean)
    };
  }

  var fwBusy = false;
  function fwSave(tok, arm) {
    if (fwBusy) return;
    var b = fwPayload();
    var path = arm ? "fw/on" : "fw/save";
    fwBusy = true;
    api(path, { method: "POST", body: b }).then(function (r) {
      fwBusy = false;
      toast(arm ? (r.pending ? "规则已生效，正在验证连接" : "接管已启用") : "规则已保存");
      setPage("fw");
    }).catch(function (e) {
      fwBusy = false;
      fail(e);
    });
  }

  function fwOff(tok) {
    confirmBox("解除接管？面板与 SSH 端口会保留，所有规则从本面板的链里移除。", function () {
      api("fw/off", { method: "POST", body: {} }).then(function () {
        toast("接管已解除");
        setPage("fw");
      }).catch(fail);
    }, true);
  }

  function fwEvents() {
    var root = $("#fw-root");
    if (!root) return;
    root.onclick = function (e) {
      var del = e.target.closest("[data-fw-del]");
      if (del) {
        var p = parseInt(del.getAttribute("data-fw-del"), 10);
        state.fwPorts = (state.fwPorts || []).filter(function (x) { return x !== p; });
        fwPaintPorts();
        return;
      }
      var act = e.target.closest("[data-fw-act]");
      if (!act) return;
      var a = act.getAttribute("data-fw-act");
      if (a === "add") return fwAddPorts();
      if (a === "save") return fwSave(state.token, false);
      if (a === "arm") return fwSave(state.token, true);
      if (a === "off") return fwOff(state.token);
    };
    var inp = $("#fw-pnew");
    if (inp) inp.onkeydown = function (e) {
      if (e.key === "Enter") { e.preventDefault(); fwAddPorts(); }
    };
  }

  PAGES.fw = {
    title: "防火墙",
    timer: 2000,
    render: function () {
      return api("fw").then(function (d) {
        state.fw = d;
        state.fwPorts = (d.allow_ports || []).slice();
        return fwHtml(d);
      });
    },
    after: fwEvents,
    refresh: function (tok) {
      if (document.hidden || state.page !== "fw") return;
      api("fw", { idle: true }).then(function (d) {
        if (tok !== state.token || state.page !== "fw") return;
        state.fw = d;
        var s = $("#fw-status");
        if (s) s.innerHTML = fwStatusHtml(d) + fwBanner(d);
        var a = $("#fw-actions");
        if (a) a.innerHTML = fwActionsHtml(d);
        var dg = $("#fw-diag");
        if (dg) dg.outerHTML = fwDiagHtml(d);
        var rl = $("#fw-rules");
        if (rl) rl.outerHTML = fwRulesHtml(d);
      }).catch(function () {});
    }
  };

  /* ---------------- fail2ban ---------------- */
  var f2bIps = {};                    // jail -> full ban list (thousands is normal)

  function fmtDur(v) {
    var n = parseInt(v, 10);
    if (isNaN(n)) return v ? String(v) : "-";
    if (n < 0) return "永久";
    if (n < 60) return n + " 秒";
    if (n < 3600) return Math.round(n / 60) + " 分钟";
    if (n < 86400) return Math.round(n / 3600) + " 小时";
    if (n < 31536000) return Math.round(n / 86400) + " 天";
    return Math.round(n / 31536000) + " 年";
  }
  function f2bLogLabel(lp) {
    return String(lp || "-").replace(/^journal\s+/i, "journald · ");
  }
  function f2bChip(jail, ip) {
    return "<button class='ip mono' data-unban='" + esc(ip) + "' data-jail='" + esc(jail) + "' title='点击解封'>" +
      "<span>" + esc(ip) + "</span><i>✕</i></button>";
  }
  /* A jail can hold thousands of bans, so the list lives in its own modal:
     fixed-height scroll box, a filter, and 400 chips rendered per batch. */
  function banModal(name) {
    var BATCH = 400, q = "", shown = BATCH, list = [];
    var body = '<div class="toolbar"><input placeholder="搜索 IP" style="width:220px" id="mip-q">' +
      '<span class="dim" id="mip-n"></span><span class="spacer"></span>' +
      '<button class="btn sm ghost" id="mip-copy">复制全部</button></div>' +
      '<div class="ip-grid ip-grid-lg" id="mip-box"></div><div class="ip-more" id="mip-more"></div>';
    modal("封禁 IP · " + name + "（" + (f2bIps[name] || []).length + "）", body,
      '<button class="btn" id="mip-close">关闭</button>');

    function paint(reset) {
      if (reset) shown = BATCH;
      var all = f2bIps[name] || [];
      list = q ? all.filter(function (ip) { return ip.toLowerCase().indexOf(q) >= 0; }) : all;
      var box = $("#mip-box");
      if (!box) return;
      box.innerHTML = list.slice(0, shown).map(function (ip) { return f2bChip(name, ip); }).join("") ||
        "<div class='ip-empty dim'>" + (q ? "没有匹配的 IP" : "当前无封禁 IP") + "</div>";
      $("#mip-n").textContent = q ? "匹配 " + list.length + " / 共 " + all.length + " 个"
        : "共 " + list.length + " 个";
      $("#mip-more").innerHTML = list.length > shown
        ? "<button class='btn sm ghost' id='mip-more-btn'>再显示 " + Math.min(BATCH, list.length - shown) +
          " 个（剩余 " + (list.length - shown) + "）</button>"
        : "";
    }

    $("#mip-q").oninput = function () { q = this.value.trim().toLowerCase(); paint(true); };
    $("#mip-copy").onclick = function () {
      if (!list.length) return toast("没有可复制的 IP", true);
      copyText(list.join("\n"));
    };
    $("#mip-more").onclick = function (e) {
      if (!e.target.closest("#mip-more-btn")) return;
      shown += BATCH;
      paint();
    };
    $("#mip-close").onclick = closeModal;
    $("#modal-body").onclick = function (e) {
      var u = e.target.closest("[data-unban]");
      if (!u) return;
      api("f2b/unban", { method: "POST", body: { jail: name, ip: u.getAttribute("data-unban") } })
        .then(function () {
          toast("已解封");
          return api("f2b/status");
        }).then(function (d) {
          var j = (d.jails || []).filter(function (x) { return x.name === name; })[0];
          if (j) f2bIps[name] = j.ips || [];
          $("#modal-title").textContent = "封禁 IP · " + name + "（" + (f2bIps[name] || []).length + "）";
          paint(true);
          PAGES.f2b.render().then(function (html) { $("#view").innerHTML = html; PAGES.f2b.after(); })
            .catch(function () {});
        }).catch(fail);
    };
    paint(true);
  }

  PAGES.f2b = {
    title: "Fail2ban",
    render: function () {
      return api("f2b/status").then(function (d) {
        var l6 = d.ssh_listen || [];
        var p6 = l6.some(function (x) { return String(x.addr || "").indexOf(":") >= 0; });
        $("#page-sub").textContent = "sshd 封禁端口 " + ((d.ssh_ports || []).join(", ") || "-") +
          (!l6.length || p6 ? "" : " · sshd 未监听 IPv6");
        if (!d.installed) {
          return '<div class="card"><h3>未安装</h3><div class="dim" style="font-size:12.5px;margin-bottom:12px">fail2ban 未检测到，可一键安装并启动。</div>' +
            '<button class="btn primary" id="f2b-install">安装 fail2ban</button><pre class="log hidden" id="f2b-out" style="margin-top:12px"></pre></div>';
        }
        f2bIps = {};
        (d.jails || []).forEach(function (j) { f2bIps[j.name] = j.ips || []; });
        var jails = (d.jails || []).map(function (j) {
          var cfgline = ["过滤器 <b>" + esc(j.filter || "-") + "</b>",
            "最大重试 <b>" + esc(j.maxretry || "-") + "</b> 次",
            "检测窗口 <b>" + fmtDur(j.findtime) + "</b>",
            "封禁时长 <b>" + fmtDur(j.bantime) + "</b>",
            "日志 <b>" + esc(f2bLogLabel(j.logpath)) + "</b>"].join(" · ");
          var dead = (j.monitored === false) ? " <span class='chip bad'>未监控日志</span>" : "";
          return '<div class="card" style="margin-bottom:12px"><h3>' + esc(j.name) +
            " <span class='chip'>封禁 " + j.banned + " · 累计 " + j.total + "</span>" + dead + "</h3>" +
            '<div class="kv-mini">' + cfgline + "</div>" +
            '<div class="toolbar" style="margin-top:10px">' +
            '<button class="btn sm" data-ips="' + esc(j.name) + '">查看封禁 IP（' + j.banned + "）</button>" +
            '<span class="spacer"></span>' +
            "<input placeholder='IP' data-ban-ip='" + esc(j.name) + "' style='width:180px'>" +
            "<button class='btn sm' data-ban='" + esc(j.name) + "'>封禁</button>" +
            "<button class='btn sm ghost' data-edit='" + esc(j.name) + "' data-maxretry='" + esc(j.maxretry || "") +
            "' data-findtime='" + esc(j.findtime || "") + "' data-bantime='" + esc(j.bantime || "") + "'>编辑规则</button>" +
            "</div></div>";
        }).join("");
        var files = (d.rules || []).map(function (f) {
          return "<tr><td class='mono'>" + esc(f.path) + "</td><td class='right num dim'>" + bytes(f.size) + "</td>" +
            "<td class='dim nowrap'>" + dt(f.mtime) + "</td><td class='actions'>" +
            "<button class='btn sm ghost' data-view='" + esc(f.path) + "'>查看</button></td></tr>";
        }).join("") || "<tr><td colspan='4' class='empty'>未找到 jail.local / jail.d 规则文件</td></tr>";
        var err = d.error ? '<div class="warn-box">' + esc(d.error) + '<span class="spacer"></span>' +
          (d.running ? "" : '<button class="btn sm primary" id="f2b-restart2">启动服务</button>') + "</div>" : "";
        return '<div class="grid g-4" style="margin-bottom:12px">' +
          '<div class="card stat"><div class="label"><span>服务</span></div><div class="v" style="font-size:17px">' + (d.running ? "<span class='ok'>运行中</span>" : "<span class='bad'>已停止</span>") + "</div></div>" +
          '<div class="card stat"><div class="label"><span>规则组</span></div><div class="v">' + (d.jails || []).length + "</div></div>" +
          '<div class="card stat"><div class="label"><span>封禁总数</span></div><div class="v">' + (d.jails || []).reduce(function (a, j) { return a + j.banned; }, 0) + "</div></div>" +
          '<div class="card stat"><div class="label"><span>操作</span></div><div class="pill-row" style="margin-top:8px"><button class="btn sm" id="f2b-restart">重启服务</button><button class="btn sm ghost" id="f2b-diag">生效诊断</button></div></div></div>' +
          err + (jails || '<div class="empty">未配置任何规则组：在 /etc/fail2ban/jail.local 添加 [sshd] enabled = true 后重启服务</div>') +
          '<div class="card flush" style="margin-top:12px"><div class="card-head"><h3>规则文件</h3></div>' +
          '<table class="tbl"><thead><tr><th>路径</th><th class="right">大小</th><th>修改时间</th><th></th></tr></thead><tbody>' + files + "</tbody></table></div>";
      });
    },
    after: function () {
      var btn = $("#f2b-install");
      if (btn) btn.onclick = function () {
        btn.disabled = true; btn.textContent = "安装中…";
        api("f2b/install", { method: "POST", body: {} }).then(function (r) {
          toast(r.message || "已安装"); setPage("f2b");
        }).catch(function (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "安装 fail2ban"; });
      };
      var dg = $("#f2b-diag");
      if (dg) dg.onclick = function () {
        var names = Object.keys(f2bIps);
        var jail = names.length ? names[0] : "sshd";
        api("f2b/diag?jail=" + encodeURIComponent(jail)).then(function (d) {
          var r = d.rules || {};
          var n = function (v) { return v == null || v < 0 ? "未安装" : v + " 条"; };
          var body = '<dl class="kv" style="font-size:12px">' +
            "<dt>规则组</dt><dd class='mono'>" + esc(jail) + "</dd>" +
            "<dt>fail2ban</dt><dd class='mono'>" + esc(d.version || "-") + "</dd>" +
            "<dt>封禁动作</dt><dd class='mono'>" + esc(d.actions || "-") + "</dd>" +
            "<dt>忽略名单</dt><dd class='mono' style='font-size:11px'>" + esc(d.ignoreip || "-") + "</dd>" +
            "<dt>防火墙规则</dt><dd>iptables " + n(r.iptables) + " · ip6tables " + n(r.ip6tables) +
            " · nftables " + n(r.nftables) + "</dd></dl>" +
            '<div class="dim" style="font-size:11.5px;margin-top:10px">忽略名单内的 IP 不会被封；规则数为 0 说明封禁没落到防火墙，继续看下面的日志。</div>' +
            '<pre class="log" style="max-height:42vh;margin-top:10px">' + esc(d.log || "(无相关日志)") + "</pre>";
          modal("生效诊断 · " + jail, body, '<button class="btn" data-x="no">关闭</button>');
          $("#modal-foot").onclick = function (e) { if (e.target.getAttribute("data-x") === "no") closeModal(); };
        }).catch(fail);
      };
      var rs = $("#f2b-restart") || $("#f2b-restart2");
      if (rs) rs.onclick = function () { api("f2b/restart", { method: "POST", body: {} }).then(function () { toast("已重启"); setPage("f2b"); }).catch(fail); };
      $("#view").oninput = null;
      $("#view").onclick = function (e) {
        var im = e.target.closest("[data-ips]");
        if (im) { banModal(im.getAttribute("data-ips")); return; }
        var v = e.target.closest("[data-view]");
        if (v) {
          var path = v.getAttribute("data-view");
          api("file?path=" + encodeURIComponent(path)).then(function (d) {
            modal(path, "<pre class='log' style='max-height:60vh'>" + esc(d.content) + "</pre>",
              '<button class="btn" data-x="no">关闭</button>');
            $("#modal-foot").onclick = function (ev) { if (ev.target.getAttribute("data-x") === "no") closeModal(); };
          }).catch(fail);
          return;
        }
        var ed = e.target.closest("[data-edit]");
        if (ed) { jailEditor(ed); return; }
        var b = e.target.closest("[data-ban]");
        if (b) {
          var card = b.closest(".card");
          var inp = card ? $("[data-ban-ip]", card) : null;
          var ip = inp ? inp.value.trim() : "";
          if (!ip) return toast("请输入 IP", true);
          api("f2b/ban", { method: "POST", body: { jail: b.getAttribute("data-ban"), ip: ip } })
            .then(function () { toast("已封禁"); setPage("f2b"); }).catch(fail);
        }
      };
    }
  };

  /* ---------------- terminal ---------------- */
  PAGES.term = {
    title: "终端",
    render: function () {
      return Promise.resolve('<div class="term-shell"><div class="term-bar">' +
        '<span class="brand-chip">BKDashboard</span>' +
        '<span class="dim" id="term-state" style="font-size:12px"></span><span class="spacer"></span>' +
        '<button class="btn sm" id="term-clear">清屏</button>' +
        '<button class="btn sm" id="term-geo" title="关闭地区访问限制">解除地区限制</button>' +
        '<button class="btn sm" id="term-new">新会话</button><button class="btn sm" id="term-close">关闭</button></div>' +
        '<div class="term-box" id="term-box"></div></div>');
    },
    after: function () {
      if (state.termAttach) {
        var tid = state.termAttach;
        state.termAttach = null;
        startTermInto(tid);
        return;
      }
      startTerm();
    }
  };

  function termTheme() {
    return { background: "#0b0e14", foreground: "#e6e9ee", cursor: "#7aa2ff", selectionBackground: "#264f9c55",
      black: "#1c2129", red: "#f06a6a", green: "#3ecf8e", yellow: "#e0a13a", blue: "#5b8def",
      magenta: "#c084fc", cyan: "#22d3ee", white: "#e6e9ee", brightBlack: "#5c6675" };
  }

  function startTerm() {
    var box = $("#term-box");
    if (!box || !window.Terminal) return;
    // a new session must not inherit what the previous one printed
    box.innerHTML = "";
    var term = new window.Terminal({
      fontSize: 13, fontFamily: 'ui-monospace, Menlo, Consolas, "Liberation Mono", monospace',
      theme: termTheme(), cursorBlink: true, scrollback: 3000, convertEol: false, allowProposedApi: true
    });
    var fit = new window.FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open(box);
    var refit = function () { try { fit.fit(); } catch (e) {} };
    refit();
    setTimeout(refit, 60);
    var ro = null;
    if (window.ResizeObserver) { ro = new ResizeObserver(refit); ro.observe(box); }
    var dec = new TextDecoder("utf-8");
    var ws = null, id = null;
    var stateEl = $("#term-state");
    stateEl.textContent = "连接中…";
    var painted = false;
    var paint = function () {
      if (painted) return;
      painted = true;
      try { refit(); } catch (e) {}
      try { term.refresh(0, Math.max(0, term.rows - 1)); } catch (e) {}
      try { term.scrollToBottom(); } catch (e) {}
      term.focus();
    };
    setTimeout(paint, 500);

    api("term/new", { method: "POST", body: { cols: term.cols, rows: term.rows } }).then(function (s) {
      id = s.id;
      var url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + BASE + "api/term/ws?tid=" + encodeURIComponent(id);
      ws = new WebSocket(url);
      ws.onopen = function () {
        term.focus();
        term.onResize(function (sz) {
          stateEl.textContent = "已连接 · PID " + s.pid + " · " + sz.cols + "×" + sz.rows;
          if (ws.readyState === 1) ws.send(JSON.stringify({ t: "resize", cols: sz.cols, rows: sz.rows }));
        });
        fit.fit();
        stateEl.textContent = "已连接 · PID " + s.pid + " · " + term.cols + "×" + term.rows;
        ws.send(JSON.stringify({ t: "resize", cols: term.cols, rows: term.rows }));
      };
      ws.onmessage = function (ev) {
        var m; try { m = JSON.parse(ev.data); } catch (x) { return; }
        if (m.t === "out") {
          var raw = atob(m.d), arr = new Uint8Array(raw.length);
          for (var i = 0; i < raw.length; i++) arr[i] = raw.charCodeAt(i);
          term.write(dec.decode(arr, { stream: true }));
          setTimeout(paint, 0);
        } else if (m.t === "exit") {
          stateEl.textContent = "会话已结束";
        } else if (m.t === "expired") {
          stateEl.textContent = m.msg || "会话已超时";
          showLogin();
        }
      };
      ws.onclose = function () { stateEl.textContent = "已断开"; };
      ws.onerror = function () { stateEl.textContent = "连接失败"; };
      term.onData(function (d) { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ t: "in", d: d })); });
    }).catch(function (e) { stateEl.textContent = e.message; });

    var onResize = function () { refit(); };
    window.addEventListener("resize", onResize);
    state.term = {
      destroy: function () {
        window.removeEventListener("resize", onResize);
        if (ro) { try { ro.disconnect(); } catch (e) {} }
        if (ws && ws.readyState === 1) { try { ws.send(JSON.stringify({ t: "close" })); } catch (e) {} }
        if (ws) ws.close();
        try { term.dispose(); } catch (e) {}
      }
    };
    var nb = $("#term-new");
    if (nb) nb.onclick = function () { if (state.term) state.term.destroy(); startTerm(); };
    var cl = $("#term-clear");
    if (cl) cl.onclick = function () {
      // wipe the local scrollback *and* the shell's screen, otherwise the old
      // output comes back on the next redraw
      try { term.clear(); } catch (e) {}
      if (ws && ws.readyState === 1) ws.send(JSON.stringify({ t: "in", d: "\x0c" }));
      term.focus();
    };
    var cb = $("#term-close");
    if (cb) cb.onclick = function () { if (id) api("term/close", { method: "POST", body: { id: id } }).catch(function () {}); if (state.term) state.term.destroy(); state.term = null; toast("已关闭"); };
    // the way back in when a region rule locks the operator out of the panel
    var gb = $("#term-geo");
    if (gb) gb.onclick = function () {
      confirmBox("关闭地区访问限制？所有地区都将可以访问面板。", function () {
        api("geo/clear", { method: "POST", body: {} }).then(function () { toast("地区限制已解除"); }).catch(fail);
      });
    };
  }

  /* ---------------- plugins ---------------- */
  PAGES.mods = {
    title: "插件",
    render: function () { return api("modules").then(modsHtml); },
    after: function () { modsEvents(); }
  };

  function modsHtml(d) {
    var rows = (d.inventory || []).map(function (m) {
      var st = !m.enabled ? '<span class="chip">已停用</span>'
        : (m.ok ? '<span class="chip ok">运行中</span>' : '<span class="chip bad">加载失败</span>');
      return "<tr>" +
        "<td class='mono'>" + esc(m.slug) + "</td>" +
        "<td>" + esc(m.name) + "</td>" +
        "<td class='dim'>" + esc(m.desc || "") + "</td>" +
        "<td>" + (m.ui ? '<span class="chip ok">有页面</span>' : '<span class="dim">仅接口</span>') + "</td>" +
        "<td>" + st + "</td>" +
        "<td class='right num'>" + bytes(m.size || 0) + "</td>" +
        "<td><div class='actions'>" +
          (m.enabled
            ? "<button class='btn sm' data-mtoggle='" + esc(m.slug) + "' data-on='0'>停用</button>"
            : "<button class='btn sm' data-mtoggle='" + esc(m.slug) + "' data-on='1'>启用</button>") +
          "<button class='btn sm ghost' data-mremove='" + esc(m.slug) + "'>删除</button>" +
        "</div></td></tr>" +
        (m.error ? "<tr><td colspan='7' class='bad mono' style='font-size:11.5px'>" + esc(m.error) + "</td></tr>" : "");
    }).join("") || '<tr><td colspan="7" class="empty">还没有插件</td></tr>';

    return '<div class="warn-box" style="margin-bottom:12px"><span>' +
      "<b>插件以 root 身份在面板进程里运行</b>，没有任何沙箱。只安装你信任来源的插件；" +
      "安装包会校验结构与 sha256，但代码本身是否安全取决于来源。" +
      '</span></div>' +
      '<div class="card" style="margin-bottom:12px"><h3>已安装<span class="spacer"></span>' +
        '<button class="btn sm ghost" id="mods-reload">重新加载</button></h3>' +
        '<div class="tbl-wrap"><table class="tbl"><thead><tr>' +
        "<th>标识</th><th>名称</th><th>说明</th><th>页面</th><th>状态</th><th class='right'>大小</th><th>操作</th>" +
        "</tr></thead><tbody>" + rows + "</tbody></table></div>" +
        '<div class="dim" style="font-size:11.5px;margin-top:8px">目录：<span class="mono">' + esc(d.dir) + "</span>" +
        " · 单个包上限 " + bytes((d.limits.upload) || 0) +
        '<div class="pill-row" style="margin-top:6px">包内允许：' +
        (d.limits.ext || []).map(function (x) {
          return "<span class='chip mono'>" + esc(x) + "</span>";
        }).join("") + "</div></div></div>" +
      '<div class="grid g-2 no-ms">' +
        '<div class="card"><h3>上传安装</h3>' +
          '<div class="form-row"><span>插件包</span><input type="file" id="mods-file" accept=".py,.zip"></div>' +
          '<div class="dim" style="font-size:11.5px;margin:6px 0 10px">' +
            "<b>.py</b>：单文件插件，文件名即插件标识。<br>" +
            "<b>.zip</b>：<span class='mono'>&lt;标识&gt;.py</span> + 可选 <span class='mono'>ui/&lt;标识&gt;.html</span>，" +
            "也接受 GitHub 那种带一层顶层目录的包。</div>" +
          '<div class="form-actions"><button class="btn primary" id="mods-upload">上传并安装</button></div>' +
          '<div id="mods-up-out" class="dim mono" style="font-size:11.5px;margin-top:8px"></div></div>' +
        '<div class="card"><h3>从仓库安装</h3>' +
          '<div class="form-row"><span>仓库地址</span><input id="mods-repo" class="mono" placeholder="https://.../index.json" value="' + esc(d.repo || "") + '"></div>' +
          '<div class="form-actions"><button class="btn" id="mods-repo-save">保存</button>' +
            '<button class="btn primary" id="mods-repo-load">读取仓库</button></div>' +
          '<div id="mods-remote" style="margin-top:10px"></div></div>' +
      "</div>";
  }

  function installRemote(t) {
    var nm = t.getAttribute("data-minstall");
    var url = t.getAttribute("data-url"), sha = t.getAttribute("data-sha");
    if (!confirm("从仓库安装 " + nm + "？\n\n插件会以 root 权限运行，确认该仓库可信？")) return;
    t.disabled = true;
    api("modules/install", { method: "POST", body: { name: nm + ".zip", url: url, sha256: sha } })
      .then(function () { toast("安装完成"); closeModal(); setPage("mods"); })
      .catch(function (x) { toast(x.message, true); t.disabled = false; });
  }

  function modsEvents() {
    var up = $("#mods-upload");
    if (up) up.onclick = function () {
      var f = $("#mods-file").files[0];
      if (!f) return toast("请先选择文件", true);
      if (!/\.(py|zip)$/.test(f.name)) return toast("只支持 .py 或 .zip", true);
      if (!confirm("即将安装插件 " + f.name + "。\n\n插件会以 root 权限在面板进程里运行，确认来源可信？")) return;
      up.disabled = true;
      $("#mods-up-out").textContent = "上传中…";
      fetch(BASE + "api/modules/upload?name=" + encodeURIComponent(f.name), {
        method: "POST", credentials: "same-origin",
        headers: { "X-BK": "1", "Content-Type": "application/octet-stream" },
        body: f
      }).then(function (r) { return r.json(); }).then(function (j) {
        up.disabled = false;
        if (!j.ok) { $("#mods-up-out").textContent = j.error || "失败"; toast(j.error || "失败", true); return; }
        var m = j.data.module || {};
        $("#mods-up-out").textContent = "已安装 " + j.data.installed.slug +
          (m.ok === false ? "，但加载失败：" + (m.error || "") : "");
        toast("安装完成");
        setPage("mods");
      }).catch(function (e) {
        up.disabled = false;
        $("#mods-up-out").textContent = "上传失败：" + e.message;
        toast("上传失败", true);
      });
    };

    var rl = $("#mods-reload");
    if (rl) rl.onclick = function () {
      rl.disabled = true;
      api("modules/reload", { method: "POST", body: {} }).then(function () {
        toast("已重新加载"); rl.disabled = false; setPage("mods");
      }).catch(function (e) { toast(e.message, true); rl.disabled = false; });
    };

    var body = $("#view");
    if (body) body.onclick = function (e) {
      // #view is shared by every page and its onclick survives a page switch,
      // so ignore clicks once we are somewhere else
      if (state.page !== "mods") return;
      var t = e.target.closest("[data-mtoggle],[data-mremove],[data-minstall]");
      if (!t) return;
      if (t.hasAttribute("data-mtoggle")) {
        var slug = t.getAttribute("data-mtoggle"), on = t.getAttribute("data-on") === "1";
        t.disabled = true;
        api("modules/toggle", { method: "POST", body: { slug: slug, enabled: on } }).then(function () {
          toast(on ? "已启用" : "已停用"); setPage("mods");
        }).catch(function (x) { toast(x.message, true); t.disabled = false; });
        return;
      }
      if (t.hasAttribute("data-mremove")) {
        var s2 = t.getAttribute("data-mremove");
        if (!confirm("删除插件 " + s2 + "？\n会同时删除它的页面文件，旧文件会先备份到 data/backups/。")) return;
        t.disabled = true;
        api("modules/remove", { method: "POST", body: { slug: s2 } }).then(function () {
          toast("已删除 " + s2); setPage("mods");
        }).catch(function (x) { toast(x.message, true); t.disabled = false; });
        return;
      }
      if (t.hasAttribute("data-minstall")) installRemote(t);
    };

    var rs = $("#mods-repo-save");
    if (rs) rs.onclick = function () {
      api("modules/repo", { method: "POST", body: { repo: $("#mods-repo").value.trim() } })
        .then(function () { toast("已保存"); }).catch(function (e) { toast(e.message, true); });
    };
    var ld = $("#mods-repo-load");
    if (ld) ld.onclick = function () {
      var repo = $("#mods-repo").value.trim();
      if (!repo) return toast("请先填写仓库地址", true);
      ld.disabled = true;
      $("#mods-remote").innerHTML = '<div class="dim">读取中…</div>';
      api("modules/remote?repo=" + encodeURIComponent(repo)).then(function (d) {
        ld.disabled = false;
        $("#mods-remote").innerHTML = "";
        if (!d.rows.length) return toast("仓库里没有可用插件", true);
        var body = '<div class="dim mono" style="font-size:11.5px;margin-bottom:10px;word-break:break-all">' + esc(repo) + "</div>" +
          '<div class="tbl-wrap"><table class="tbl"><thead><tr>' +
          "<th>标识</th><th>版本</th><th>说明</th><th class='right'>大小</th><th>操作</th></tr></thead><tbody>" +
          d.rows.map(function (r) {
            return "<tr><td class='mono'>" + esc(r.name) + "</td><td>" + esc(r.version) + "</td>" +
              "<td class='dim'>" + esc(r.desc) + "</td><td class='right num'>" + bytes(r.size) + "</td>" +
              "<td>" + (r.installed ? '<span class="chip ok">已安装</span>' :
                (r.sha256 ? "<button class='btn sm' data-minstall='" + esc(r.name) + "' data-url='" + esc(r.url) +
                 "' data-sha='" + esc(r.sha256) + "'>安装</button>" : '<span class="chip bad">缺 sha256</span>')) +
              "</td></tr>";
          }).join("") + "</tbody></table></div>";
        modal("仓库插件（" + d.rows.length + "）", body, '<button class="btn" data-x="no">关闭</button>');
        $("#modal-foot").onclick = function (e) { if (e.target.getAttribute("data-x") === "no") closeModal(); };
        $("#modal-body").onclick = function (e) {
          var t = e.target.closest("[data-minstall]");
          if (t) installRemote(t);
        };
      }).catch(function (e) {
        ld.disabled = false;
        $("#mods-remote").innerHTML = '<div class="bad">' + esc(e.message) + "</div>";
      });
    };
  }

  function startTermInto(tid) {
    /* attach to an existing session (installer scripts, reconnect) */
    var box = $("#term-box");
    if (!box || !window.Terminal) return;
    box.innerHTML = "";
    var term = new window.Terminal({ fontSize: 13, fontFamily: 'ui-monospace, Menlo, Consolas, monospace',
      theme: termTheme(), cursorBlink: true, scrollback: 4000, allowProposedApi: true });
    var fit = new window.FitAddon.FitAddon();
    term.loadAddon(fit); term.open(box);
    var refit = function () { try { fit.fit(); } catch (e) {} };
    refit();
    setTimeout(refit, 60);
    var ro = null;
    if (window.ResizeObserver) { ro = new ResizeObserver(refit); ro.observe(box); }
    var dec = new TextDecoder("utf-8");
    api("term/list").then(function (l) {
      var s = (l.sessions || []).filter(function (x) { return x.id === tid; })[0] || (l.sessions || []).slice(-1)[0];
      if (!s) { $("#term-state").textContent = "会话不存在"; return; }
      var url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + BASE + "api/term/ws?tid=" + encodeURIComponent(s.id);
      var ws = new WebSocket(url);
      $("#term-state").textContent = "安装脚本运行中 · PID " + s.pid;
      ws.onopen = function () { ws.send(JSON.stringify({ t: "resize", cols: term.cols, rows: term.rows })); term.focus(); };
      ws.onmessage = function (ev) {
        var m; try { m = JSON.parse(ev.data); } catch (x) { return; }
        if (m.t === "out") { var raw = atob(m.d), arr = new Uint8Array(raw.length); for (var i = 0; i < raw.length; i++) arr[i] = raw.charCodeAt(i); term.write(dec.decode(arr, { stream: true })); }
        else if (m.t === "exit") { $("#term-state").textContent = "脚本已结束，可返回 sing-box 查看状态"; }
        else if (m.t === "expired") { $("#term-state").textContent = m.msg || "会话已超时"; showLogin(); }
      };
      term.onData(function (d) { if (ws.readyState === 1) ws.send(JSON.stringify({ t: "in", d: d })); });
      var onResize = function () { refit(); };
      window.addEventListener("resize", onResize);
      var nb = $("#term-new");
      if (nb) nb.onclick = function () { if (state.term) state.term.destroy(); startTerm(); };
      var cb = $("#term-close");
      if (cb) cb.onclick = function () { api("term/close", { method: "POST", body: { id: s.id } }).catch(function () {}); if (state.term) state.term.destroy(); state.term = null; toast("已关闭"); };
      state.term = { destroy: function () {
        window.removeEventListener("resize", onResize);
        if (ro) { try { ro.disconnect(); } catch (e) {} }
        try { ws.close(); } catch (e) {}
        try { term.dispose(); } catch (e) {}
      } };
    }).catch(fail);
  }

  /* ---------------- settings ---------------- */
  PAGES.settings = {
    title: "设置",
    render: function () {
      return Promise.all([api("version"), api("setting/timezone")]).then(function (r) {
        var v = r[0], tz = r[1];
        state.session = Object.assign({}, state.session, { port: v.port });
        return '<div class="split">' +
          '<div class="card"><h3>账号</h3><div class="form-row"><span>用户名</span><input id="uname-val" value="' + esc(state.session.user || "admin") + '" maxlength="32"></div>' +
            '<div class="form-actions"><button class="btn" id="uname-save">修改用户名</button></div>' +
            '<h3 style="margin-top:14px">登录密码</h3><div class="form-row"><span>原密码</span><input id="pw-old" type="password"></div>' +
            '<div class="form-row"><span>新密码</span><input id="pw-new" type="password" placeholder="至少 8 位"></div>' +
            '<div class="form-actions"><button class="btn primary" id="pw-save">修改密码</button></div></div>' +
          '<div class="stack">' +
            '<div class="card"><h3>会话</h3><div class="form-row"><span>空闲超时</span><div class="field-inline"><input id="to-val" type="number" value="' + (state.session.timeout || 600) + '" style="width:110px"><span class="dim">秒</span></div></div>' +
            '<div class="dim" style="font-size:11.5px">默认 600 秒（10 分钟）无操作自动退出</div>' +
            '<div class="form-actions"><button class="btn" id="to-save">保存</button></div></div>' +
            '<div class="card"><h3>时区</h3><div class="form-row"><span>系统时区</span><select id="tz-sel">' +
            (tz.zones || []).map(function (z) {
              return '<option value="' + esc(z.name) + '"' + (z.name === tz.current ? " selected" : "") + ">" +
                esc(z.name) + (z.label ? "（" + esc(z.label) + "）" : "") + "</option>";
            }).join("") + "</select></div>" +
            '<div class="dim" style="font-size:11.5px">当前 ' + esc(tz.current) + " · 面板时间 " + esc(tz.now) + " " + esc(tz.offset) +
            "；保存后立即生效</div>" +
            '<div class="form-actions"><button class="btn" id="tz-save">保存时区</button></div></div>' +
          "</div></div>" +
          '<div class="split" style="margin-top:12px">' +
          '<div class="card"><h3>访问</h3><div class="form-row"><span>端口</span><input id="port-val" type="number" value="' + v.port + '"></div>' +
            '<div class="form-row"><span>安全入口</span><input id="entry-val" placeholder="留空则随机" value="' + esc(v.entry) + '"></div>' +
            '<div class="dim" style="font-size:11.5px">登录后地址栏不再显示入口；换浏览器或清除 Cookie 后需重新输入入口地址。</div>' +
            '<div class="form-actions"><button class="btn" id="port-save">保存端口</button><button class="btn" id="entry-save">保存入口</button></div></div>' +
          '<div class="card"><h3>版本</h3><dl class="kv" style="font-size:12px">' +
            "<dt>当前版本</dt><dd class='mono'>" + esc(v.version) + "</dd>" +
            "<dt>更新源</dt><dd class='mono' style='font-size:11px;word-break:break-all'>" + esc(v.feed || "-") + "</dd>" +
            "<dt>安装时间</dt><dd>" + dt(v.installed_at) + "</dd>" +
            "<dt>Python</dt><dd class='mono'>" + esc(v.python) + "</dd>" +
            "<dt>目录</dt><dd class='mono' style='font-size:11px'>" + esc(v.home) + "</dd></dl>" +
            '<div class="form-actions"><button class="btn" id="upd-check">检查更新</button><button class="btn" id="svc-restart">重启面板</button></div>' +
            '<div id="upd-out" class="dim mono" style="font-size:11.5px;margin-top:8px"></div></div>' +
          "</div>";
      });
    },
    after: function () {
      $("#uname-save").onclick = function () {
        var name = $("#uname-val").value.trim();
        if (!name) return toast("请输入用户名", true);
        confirmBox("用户名改为 " + name + " 后需用新用户名重新登录。", function () {
          api("setting/username", { method: "POST", body: { username: name } })
            .then(function () { toast("用户名已修改，请重新登录"); setTimeout(showLogin, 800); }).catch(fail);
        });
      };
      $("#pw-save").onclick = function () {
        api("setting/password", { method: "POST", body: { old: $("#pw-old").value, new: $("#pw-new").value } })
          .then(function () { toast("密码已修改，请重新登录"); setTimeout(function () { showLogin(); }, 800); }).catch(fail);
      };
      $("#to-save").onclick = function () {
        api("setting/timeout", { method: "POST", body: { seconds: $("#to-val").value } })
          .then(function (r) { toast("超时已设为 " + r.timeout + " 秒"); }).catch(fail);
      };
      var tzs = $("#tz-save");
      if (tzs) tzs.onclick = function () {
        var z = $("#tz-sel").value;
        confirmBox("切换时区为 " + z + "？", function () {
          tzs.disabled = true;
          api("setting/timezone", { method: "POST", body: { zone: z } })
            .then(function (r) { toast("时区已切换：" + r.zone + (r.restart ? "，面板重启中" : "")); })
            .catch(function (e) { tzs.disabled = false; fail(e); });
        });
      };
      $("#port-save").onclick = function () {
        var p = $("#port-val").value;
        confirmBox("修改端口为 " + p + " 将重启服务，并使用新端口访问。", function () {
          api("setting/port", { method: "POST", body: { port: p } })
            .then(function (r) { toast("端口已改为 " + r.port + "，服务即将重启"); })
            .catch(fail);
        });
      };
      $("#entry-save").onclick = function () {
        var e = $("#entry-val").value.trim();
        confirmBox("修改安全入口后需要重新登录，旧地址立即失效。", function () {
          api("setting/entry", { method: "POST", body: { entry: e } })
            .then(function (r) { location.href = r.url; }).catch(fail);
        });
      };
      $("#upd-check").onclick = function () {
        var out = $("#upd-out");
        out.textContent = "检查中…";
        api("update/check", { method: "POST", body: {} }).then(function (d) {
          if (!d.ok) { out.textContent = d.error; return; }
          if (!d.update_available) { out.textContent = "已是最新版本 (" + d.current + ")"; return; }
          out.innerHTML = "新版本 " + esc(d.latest) + " 可用 · " + esc(d.notes || "");
          var btn = document.createElement("button");
          btn.className = "btn primary sm"; btn.textContent = "立即更新"; btn.style.marginLeft = "8px";
          btn.onclick = function () {
            var warn = "更新会重启面板服务：\n\n" +
              (d.terminals ? "· 当前有 " + d.terminals + " 个终端会话，会被断开，里面正在跑的命令会被终止\n" : "") +
              "· 所有登录会话失效，需要重新登录\n" +
              "· 防火墙接管会自动解除（面板重启 fail-open，需要重新启用）\n" +
              "· data/ 与 modules/ 不受影响\n\n确认更新？";
            if (!confirm(warn)) return;
            btn.disabled = true; btn.textContent = "更新中…";
            api("update/run", { method: "POST", body: {} }).then(function (r) {
              var msg = "已更新到 " + (r.version || "") + "，服务重启中，请稍后刷新";
              if (r.on_disk && r.running && r.on_disk !== r.running) {
                msg = "包已换成 " + r.on_disk + "，但当前进程仍是 " + r.running +
                  "。请点「重启面板」或执行 bk restart 后才是新版本。";
              }
              toast(msg);
              setTimeout(function () { location.reload(); }, 4000);
            }).catch(fail);
          };
          out.appendChild(btn);
        }).catch(function (e) { out.textContent = e.message; });
      };
      $("#svc-restart").onclick = function () {
        confirmBox("重启面板服务？当前会话可能短暂中断，防火墙接管会自动解除。", function () {
          api("service/restart", { method: "POST", body: {} }).then(function () { toast("正在重启…"); setTimeout(function () { location.reload(); }, 3500); }).catch(fail);
        });
      };
    }
  };

  /* ---------------- about ---------------- */
  /* A small Markdown subset rendered locally: headings, fenced code, tables,
     lists, quotes, rules, links/images, bold/italic and inline code. Raw HTML
     from the README is escaped - it is remote content, not ours. */
  function inlineMd(text) {
    var codes = [];
    var t = String(text || "").replace(/`([^`]+)`/g, function (m, c) {
      codes.push(c);
      return "\u0000" + (codes.length - 1) + "\u0000";
    });
    var out = esc(t);
    out = out.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, function (m, alt, src) {
      if (!/^https?:\/\//i.test(src)) return alt;
      return '<img alt="' + alt + '" src="' + src + '" loading="lazy" referrerpolicy="no-referrer">';
    });
    out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, function (m, txt, href) {
      if (!/^(https?:\/\/|#)/i.test(href)) return txt;
      var ext = href.charAt(0) === "#" ? "" : ' target="_blank" rel="noopener noreferrer"';
      return '<a href="' + href + '"' + ext + ">" + txt + "</a>";
    });
    out = out.replace(/(^|[^\w"'=<>])(https?:\/\/[^\s<>"'，。；：！？、（）]+)/g, function (m, pre, url) {
      return pre + '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + url + "</a>";
    });
    out = out.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
    out = out.replace(/(^|[^*])\*([^*]+)\*/g, "$1<i>$2</i>");
    out = out.replace(/\u0000(\d+)\u0000/g, function (m, n) { return "<code>" + esc(codes[+n]) + "</code>"; });
    return out;
  }
  function mdTableSep(line) {
    return /^[\s|:-]+$/.test(line) && line.indexOf("-") >= 0 && line.indexOf("|") >= 0;
  }
  function mdCells(line) {
    return line.trim().replace(/^\||\|$/g, "").split("|").map(function (x) { return x.trim(); });
  }
  function mdToHtml(md) {
    var lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    var out = [], i = 0, list = null, para = [];
    function flushPara() {
      if (para.length) { out.push("<p>" + inlineMd(para.join(" ")) + "</p>"); para = []; }
    }
    function closeList() { if (list) { out.push("</" + list + ">"); list = null; } }
    while (i < lines.length) {
      var ln = lines[i];
      if (/^```/.test(ln.trim())) {
        flushPara(); closeList();
        var lang = ln.trim().slice(3).trim(), buf = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i].trim())) { buf.push(lines[i]); i++; }
        i++;
        out.push("<pre class='md-code'>" + (lang ? "<span class='md-lang'>" + esc(lang) + "</span>" : "") +
          esc(buf.join("\n")) + "</pre>");
        continue;
      }
      if (/^\s*$/.test(ln)) { flushPara(); closeList(); i++; continue; }
      var h = ln.match(/^(#{1,4})\s+(.*)$/);
      if (h) {
        flushPara(); closeList();
        var lv = h[1].length;
        out.push("<h" + lv + ">" + inlineMd(h[2]) + "</h" + lv + ">");
        i++;
        continue;
      }
      if (/^\s*(---|\*\*\*|___)\s*$/.test(ln)) { flushPara(); closeList(); out.push("<hr>"); i++; continue; }
      if (/^\s*>/.test(ln)) {
        flushPara(); closeList();
        var q = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) { q.push(lines[i].replace(/^\s*>\s?/, "")); i++; }
        out.push("<blockquote>" + inlineMd(q.join(" ")) + "</blockquote>");
        continue;
      }
      if (/^\s*[-*+]\s+/.test(ln) || /^\s*\d+\.\s+/.test(ln)) {
        var tag = /^\s*\d+\./.test(ln) ? "ol" : "ul";
        flushPara();
        if (list !== tag) { closeList(); out.push("<" + tag + ">"); list = tag; }
        var item = ln.replace(/^\s*(?:[-*+]|\d+\.)\s+/, "");
        i++;
        out.push("<li>" + inlineMd(item) + "</li>");
        continue;
      }
      if (ln.indexOf("|") >= 0 && i + 1 < lines.length && mdTableSep(lines[i + 1])) {
        flushPara(); closeList();
        var head = mdCells(ln), rows = [];
        i += 2;
        while (i < lines.length && lines[i].indexOf("|") >= 0 && !/^\s*$/.test(lines[i])) {
          rows.push(mdCells(lines[i]));
          i++;
        }
        out.push("<div class='tbl-wrap'><table class='tbl'><thead><tr>" +
          head.map(function (c) { return "<th>" + inlineMd(c) + "</th>"; }).join("") +
          "</tr></thead><tbody>" + rows.map(function (r) {
            return "<tr>" + r.map(function (c) { return "<td>" + inlineMd(c) + "</td>"; }).join("") + "</tr>";
          }).join("") + "</tbody></table></div>");
        continue;
      }
      para.push(ln.trim());
      i++;
    }
    flushPara(); closeList();
    return out.join("");
  }

  PAGES.about = {
    title: "关于",
    render: function () {
      return api("about").then(function (d) {
        $("#page-sub").textContent = "v" + d.version;
        var src = d.source === "github" ? "README 实时读取自 GitHub"
          : d.source === "local" ? "GitHub 读取失败，显示随包 README" : "README 读取失败";
        return '<div class="card"><div class="about-name">' +
          '<a href="' + esc(d.repo) + '" target="_blank" rel="noopener noreferrer">BKDashboard</a>' +
          '<span class="sep">|</span>' +
          '<a href="' + esc(d.profile) + '" target="_blank" rel="noopener noreferrer">QsSama-W</a></div>' +
          '<div class="dim" style="font-size:12px;margin-top:6px">版本 ' + esc(d.version) + " · " + esc(src) + "</div></div>" +
          '<div class="card md" style="margin-top:14px">' +
          (d.readme ? mdToHtml(String(d.readme).replace(/^\s*#\s+[^\n]*\n/, ""))
                    : '<div class="empty">README 读取失败，请检查网络后刷新</div>') +
          "</div>";
      });
    }
  };

  /* ---------------- auth / boot ---------------- */
  function showLogin() {
    $("#app").classList.add("hidden");
    $("#login").classList.remove("hidden");
    var u = $("#login-user");
    if (u && !u.value) u.focus();
  }
  function hideLogin() {
    $("#login").classList.add("hidden");
    $("#app").classList.remove("hidden");
  }

  $("#login-form").addEventListener("submit", function (e) {
    e.preventDefault();
    var btn = $("#login-btn");
    var user = $("#login-user").value.trim(), pw = $("#login-pass").value;
    if (!currentEntry()) {
      $("#login-msg").textContent = "请使用带安全入口的完整地址访问";
      return;
    }
    btn.disabled = true;
    $("#login-msg").textContent = "";
    // Distinguish the three ways this can fail, otherwise every one of them
    // reads as "网络错误": the connection never opened (firewall / service
    // down), the server answered with something that is not JSON (an error page
    // from a proxy, or a wrong entry path), or it never answered at all.
    var ctl = window.AbortController ? new AbortController() : null;
    var timer = ctl ? setTimeout(function () { ctl.abort(); }, 20000) : null;
    var req = {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-BK": "1" },
      body: JSON.stringify({ username: user, password: pw })
    };
    if (ctl) req.signal = ctl.signal;
    fetch(loginUrl(), req).then(function (r) {
      if (timer) clearTimeout(timer);
      var ct = r.headers.get("Content-Type") || "";
      if (ct.indexOf("json") < 0) {
        // a stale entry in cookie/localStorage is the usual cause after a
        // reinstall: drop it so the next visit uses the URL the user typed
        try {
          localStorage.removeItem("bk-entry");
          document.cookie = "bk_entry=; path=/; max-age=0";
        } catch (e) {}
        return { s: r.status, j: { ok: false, error:
          "入口地址不对或已变更（HTTP " + r.status + "）。已清除浏览器里缓存的旧入口，" +
          "请用 bk status 给出的完整地址重新打开；重装过系统的话入口一定是新的。" } };
      }
      return r.json().then(function (j) { return { s: r.status, j: j }; });
    }).then(function (x) {
        btn.disabled = false;
        if (!x.j.ok) { $("#login-msg").textContent = x.j.error || "登录失败"; return; }
        $("#login-pass").value = "";
        if (x.j.data && x.j.data.entry) localStorage.setItem("bk-entry", x.j.data.entry);
        hideEntry();
        hideLogin();
        boot(x.j.data);
      }).catch(function (err) {
        if (timer) clearTimeout(timer);
        btn.disabled = false;
        var msg = "网络错误";
        if (err && err.name === "AbortError") {
          msg = "服务器 20 秒没有响应。请确认面板服务在跑、端口与入口地址正确。";
        } else if (err && err.name === "TypeError") {
          msg = "连不上服务器（连接被拒绝或被丢弃）。请检查面板服务、端口与云安全组。";
        } else if (err && err.message) {
          msg = "网络错误：" + err.message;
        }
        $("#login-msg").textContent = msg;
      });
  });

  /* plugin pages live in an iframe and may ask the panel to do two things:
     open a terminal on an existing PTY, or switch page. Same origin only. */
  window.addEventListener("message", function (e) {
    if (e.origin !== location.origin) return;
    var m = e.data || {};
    if (m.type === "bk-term-attach" && m.id) {
      state.termAttach = String(m.id);
      setPage("term");
    } else if (m.type === "bk-nav" && m.page && PAGES[m.page]) {
      setPage(String(m.page));
    }
  });

  function boot(data) {
    if (data) state.session = Object.assign({}, state.session, data);
    api("session").then(function (s) {
      state.session = Object.assign({}, state.session, s);
      hideEntry();
      hideLogin();
      return syncModules();
    }).then(function () {
      buildNav();
      var h = (location.hash || "").replace("#", "");
      setPage(PAGES[h] ? h : "dashboard");
    }).catch(function (e) { if (!e || e.message !== "unauth") showLogin(); });
  }

  $("#logout-btn").onclick = function () {
    api("logout", { method: "POST", body: {} }).catch(function () {}).then(function () {
      needLogin();
      toast("已退出");
    });
  };

  /* theme */
  var THEMES = ["auto", "light", "dark"];
  var THEME_TIP = { auto: "主题：跟随系统（点击切换）", light: "主题：浅色（点击切换）", dark: "主题：深色（点击切换）" };
  function themeIcon(t) {
    var head = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" ' +
      'stroke-linecap="round" stroke-linejoin="round">';
    if (t === "light") return head + '<circle cx="12" cy="12" r="4.2"/><path d="' + ICON.sun + '"/></svg>';
    if (t === "dark") return head + '<path d="' + ICON.moon + '"/></svg>';
    return head + '<circle cx="12" cy="12" r="8.6"/><path d="M12 3.4a8.6 8.6 0 010 17.2z" fill="currentColor" stroke="none"/></svg>';
  }
  function applyTheme(t) {
    document.documentElement.setAttribute("data-theme", t);
    localStorage.setItem("bk-theme", t);
    var b = $("#theme-btn");
    if (b) {
      b.innerHTML = themeIcon(t);
      b.setAttribute("title", THEME_TIP[t] || "主题");
    }
  }
  $("#theme-btn").onclick = function () {
    var cur = localStorage.getItem("bk-theme") || "auto";
    applyTheme(THEMES[(THEMES.indexOf(cur) + 1) % 3]);
  };
  $("#logout-btn").innerHTML = icon("out");
  $("#logout-btn").title = "退出登录";
  $("#modal-close").innerHTML = icon("close");
  applyTheme(localStorage.getItem("bk-theme") || "auto");

  $("#modal-close").onclick = closeModal;
  $("#modal").addEventListener("click", function (e) { if (e.target.id === "modal") closeModal(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeModal(); });

  window.addEventListener("hashchange", function () {
    var h = (location.hash || "").replace("#", "");
    if (PAGES[h] && h !== state.page) setPage(h);
  });

  /* start */
  api("session").then(function (s) {
    state.session = s;
    hideLogin();
    return syncModules();
  }).then(function () {
    buildNav();
    var h = (location.hash || "").replace("#", "");
    setPage(PAGES[h] ? h : "dashboard");
  }).catch(function () { showLogin(); });
})();
