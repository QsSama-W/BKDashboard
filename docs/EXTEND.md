# 扩展模块开发文档

面向给 BKDashboard 加功能的人。读完后你应该能：写一个只提供接口的模块、写一个带自己页面的模块、知道哪些东西会被升级覆盖、知道调试从哪里看。

---

## 1. 模块是什么

面板本身（`bkdashboard/`、`web/`）在升级时会被整体替换，**不要往里加代码**。

`<面板目录>/modules/` 是留给你的：升级与 `bk update` 从不动这个目录，也不动 `data/`。放一个 `.py` 进去，重启服务或点「设置 → 重新加载」即生效。

```
/opt/bkdashboard/
├── bkdashboard/            主程序（升级会覆盖）
├── web/                前端（升级会覆盖）
├── data/               配置、SQLite、日志、备份（升级保留）
└── modules/            扩展（升级保留）
    ├── diskwatch.py    你的模块
    └── ui/
        └── diskwatch.html   你的页面（可选）
```

模块与主程序**运行在同一个进程、同一个解释器、root 身份**下。没有沙箱，没有权限隔离——写错了就是整个面板挂掉。这是刻意的取舍：扩展要能直接读 `/proc`、跑系统命令、动文件，才叫「运维面板的扩展」。

---

## 1.1 三种安装方式

| 方式 | 操作 |
| --- | --- |
| 页面拖拽 | 「插件 → 上传安装」选 `.py` 或 `.zip` |
| 仓库 | 「插件 → 从仓库安装」，索引里带 sha256 才允许装 |
| 手动 | 直接把文件放进 `/opt/bkdashboard/modules/`（含 `ui/`），再点「重新加载」 |

zip 结构：`<标识>.py` + 可选 `ui/<标识>.html`；允许包一层顶层目录（GitHub 下载的 zip 常这样）。
包内只接受 `.py .html .md .json .txt`，拒绝 `..`、绝对路径、符号链接与其它类型，上限 5 MB。
被替换的旧文件会先备份到 `data/backups/modules-<时间戳>/`。

---

## 2. 生命周期

| 时机 | 动作 |
| --- | --- |
| `bk start` / `systemctl restart bkdashboard` | 扫描 `modules/*.py`（按文件名排序），逐个 import，再调用 `setup()` |
| 面板「设置」→ 重新加载 | 先**回收**上一轮模块注册的所有路由，再重新 import |
| 升级（`bk update`） | 只替换代码目录，`modules/` 原样保留，随后重启触发重新加载 |

加载规则：

- 文件名以 `_` 开头或非 `.py` 结尾的一律跳过（`example.py.disabled` 这种不会被加载）。
- 单个模块 import 或 `setup()` 抛异常，只影响它自己：`modules` 列表里显示「失败」+ 异常摘要 + 800 字节 traceback，其他模块照常工作。
- 重新加载会**重新执行模块文件**，模块级变量回到初始值；需要跨重载保持状态就写进 SQLite 或 settings。

---

## 3. 最小模块：只提供接口

```python
# modules/hello.py
from bkdashboard import web

NAME = "示例"
DESC = "一个只读接口"
MENU = "扩展"          # 导航分组名，仅带页面的模块才需要

def setup():
    @web.route("GET", r"/api/x-hello/ping")
    def ping(ctx):
        return {"pong": True, "who": ctx.ip}
```

`setup()` 里用 `web.route` 注册的接口，路径必须以 `/api/` 开头（入口前缀由面板自动加，你不需要关心）。访问：`GET /<入场路径>/api/x-hello/ping`。

> 接口前缀建议统一用 `/api/x-<模块名>/...`，避免与内置接口冲突。内置接口见 `README.md` 的 API 一览。

---

## 4. 带页面的模块

面板支持模块自带一个 HTML 页面，以 iframe 形式挂在侧边栏「扩展」分组下：

1. 放 `modules/ui/<模块文件名>.html`（或模块里写 `UI = "ui/别的.html"`）；
2. 模块 `.py` 里写 `NAME`（导航文字）与 `MENU`（分组，缺省「扩展」）；
3. 重新加载后侧边栏出现入口，地址是 `#mod-<模块文件名>`。

页面由面板同源提供（`GET /api/modules/<slug>/page`），可以直接 `fetch` 面板自己的接口、复用登录态：

```html
<!doctype html>
<html lang="zh-CN" data-theme="auto">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  :root { color-scheme: light dark; --fg:#1f2733; --bg:#fff; --dim:#68727f; --line:#e3e7ee; --accent:#2f6feb; }
  html[data-theme="dark"] { --fg:#e6edf6; --bg:#12161d; --dim:#8d99a8; --line:#252c38; --accent:#6f9bff; }
  @media (prefers-color-scheme: dark) {
    html[data-theme="auto"] { --fg:#e6edf6; --bg:#12161d; --dim:#8d99a8; --line:#252c38; --accent:#6f9bff; }
  }
  body { margin:0; padding:18px; background:var(--bg); color:var(--fg);
         font:13px/1.6 -apple-system,"Segoe UI","PingFang SC",sans-serif; }
  table { width:100%; border-collapse:collapse; }
  th,td { text-align:left; padding:8px 10px; border-bottom:1px solid var(--line); }
  th { color:var(--dim); font-weight:500; font-size:12px; }
  .mono { font-family:ui-monospace,Menlo,Consolas,monospace; }
</style>
</head>
<body>
<table>
  <thead><tr><th>挂载点</th><th>已用</th><th>可用</th><th>使用率</th></tr></thead>
  <tbody id="rows"><tr><td colspan="4">加载中…</td></tr></tbody>
</table>
<script>
  // 页面在 /<entry>/api/modules/<slug>/page 下，接口同级：把 /api/modules/... 换成 /api/...
  var BASE = location.pathname.replace(/api\/modules\/.*$/, "");

  function get(path) {
    return fetch(BASE + "api/" + path, { headers: { "X-BK": "1" }, credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (j) { if (!j.ok) throw new Error(j.error || "请求失败"); return j.data; });
  }

  get("x-hello/disks").then(function (d) {
    document.getElementById("rows").innerHTML = d.rows.map(function (x) {
      return "<tr><td class='mono'>" + x.mount + "</td><td>" + x.used + "</td><td>" +
             x.free + "</td><td>" + x.percent + "%</td></tr>";
    }).join("");
  }).catch(function (e) {
    document.getElementById("rows").innerHTML =
      "<tr><td colspan='4'>" + e.message + "</td></tr>";
  });
</script>
</body>
</html>
```

要点：

- **`BASE` 用 `location.pathname` 截出来**，不要写死 `/effc00d690`——安全入口是随机的。
- POST 请求必须带 `X-BK: 1` 头（面板用它拦跨站表单），并带 `credentials: "same-origin"`。
- 这个响应头放宽了 CSP（允许内联 style/script），所以单文件 HTML 自包含就行；`fetch` 只允许同源。
- 主题跟随面板：读 `document.documentElement.dataset.theme`，`auto` 时用 `prefers-color-scheme` 兜底（上面样式已处理）。
- 页面里的资源不要在 `modules/ui/` 放外链图片或 CDN 脚本——CSP `default-src 'self'` 会拦掉，且服务器可能没外网。

---

## 4.0 插件页面会自动获得面板 UI

面板在返回插件页面时会往 `</head>` 前注入一段 `<style id="bk-ui-kit">`
（源文件 `web/plugin-ui.css`）。它只定义**基础层**：颜色变量、字体、滚动条、
所有表单控件的自绘外观，以及插件普遍在用的几个类名（`.card .chip .mono .dim
.ok .bad .warn .btn .hint .empty` 等）。

规则是：

- 面板定义了的，用面板的 —— 你的按钮、输入框、下拉、复选框会和面板长得一样；
- 面板没定义的，用你自己的 —— **布局类规则不在套件里**，你的栅格、间距、弹窗位置不会被覆盖；
- 套件在插件自己的 `<style>` **之后**加载，所以同名属性以套件为准。

也就是说插件页面不用再自己写一套配色和控件样式，只要用同名变量和类名即可自动跟随面板的
日/夜主题。想覆盖套件里的某一项，用更具体的选择器（例如 `#my-form button`）。

## 4.1 插件页面与面板通信

插件页面在 iframe 里，不能直接碰面板的 JS。需要面板做事时用 `postMessage`
（面板只接受同源消息）：

```js
// 让面板打开终端并附加到一个已存在的 PTY 会话（安装器场景）
window.parent.postMessage({ type: "bk-term-attach", id: sessionId }, location.origin);

// 让面板切换页面
window.parent.postMessage({ type: "bk-nav", page: "term" }, location.origin);
```

面板侧监听器在 `web/app.js` 的 `boot()` 之前，只处理这两种消息，其它一律忽略。
`sing-box` 插件就是靠 `bk-term-attach` 把交互式安装脚本交给面板终端跑的。

---

## 5. 后端 API 参考

### 5.1 路由

```python
from bkdashboard import web

@web.route("GET",  r"/api/x-hello/ping")                      # 需登录
@web.route("POST", r"/api/x-hello/save", need_header=True)    # 需登录 + X-BK 头（默认 True）
@web.route("GET",  r"/api/x-hello/item/(?P<id>\d+)")           # 正则分组 -> ctx.params
@web.route("GET",  r"/api/x-hello/public", auth_required=False)  # 无需登录（谨慎）
```

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `auth_required` | `True` | 校验会话；未登录返回 401，前端自动回登录页 |
| `need_header` | `True` | POST 时要求 `X-BK: 1` 头（CSRF 防护） |

匹配顺序是先注册先匹配，所以路径不要互相包含。

### 5.2 返回值

处理器返回的东西会被自动包成 `{"ok":true,"data":...}`：

| 返回 | 结果 |
| --- | --- |
| `dict` / `list` / `str` / `int` | `{"ok":true,"data":<原样>}` |
| `None` | `{"ok":true}` |
| `web.ok(data)` / `web.err("msg", 400)` | 直接作为响应体，`err` 可带状态码与附加字段 |
| `web.text("...")` | `text/plain` |
| `web.Resp(body, ctype=...)` | 完全自定义（可带 `headers` 覆盖 CSP / 帧策略） |
| `web.StreamResp(path, filename=...)` | 流式下载磁盘文件，不占内存 |

```python
from bkdashboard import web

@web.route("GET", r"/api/x-hello/file")
def download(ctx):
    return web.StreamResp("/var/log/syslog", "syslog.txt")
```

### 5.3 `ctx`（请求上下文）

| 成员 | 说明 |
| --- | --- |
| `ctx.method` | 请求方法 |
| `ctx.path` | 已解码的完整路径（含入口前缀） |
| `ctx.query` | 查询参数 dict，`ctx.get("k", 默认值)` 取 |
| `ctx.params` | 正则命名分组，如 `ctx.params["id"]` |
| `ctx.ip` / `ctx.ua` | 客户端 IP / User-Agent |
| `ctx.session` | 登录会话（含 `user_id`、`username`），`ctx.user` 取 id |
| `ctx.json()` | 读取并解析 JSON 请求体（上限 2MB，超限返回 `{}`） |
| `ctx.clen` / `ctx.read_n` | 请求体长度 / 已读字节，流式读取时用 |
| `ctx.mark_body_done()` | 自己读完了请求体后调用，否则连接复用会错位 |
| `ctx.drain()` | 丢弃剩余请求体 |

**流式上传（大文件）**：按 `ctx.clen` 从 `ctx.h.rfile` 分块读，边界处务必 `mark_body_done()`。参考内置的 `api_ops.upload`。

### 5.4 数据与配置

```python
from bkdashboard import conf, db

db.q("SELECT * FROM events LIMIT 10")            # list[dict]
db.q1("SELECT * FROM settings WHERE key=?", ("k",))  # dict | None
db.x("INSERT INTO mod_hello(ts,msg) VALUES(?,?)", (1, "hi"))
db.xmany("INSERT INTO mod_hello(ts,msg) VALUES(?,?)", [(1, "a"), (2, "b")])
db.get_setting("mod_hello.enabled")              # settings 表，字符串
db.set_setting("mod_hello.enabled", "1")
db.log_event("扩展", "hello", "做了点事", {"k": "v"})   # 写事件表，设置页可见

conf.load()          # 面板配置 dict（port / entry / user …），只读，改它请用 conf.save
conf.DATA_DIR        # /opt/bkdashboard/data
conf.LOG_DIR         # /opt/bkdashboard/data/logs
```

自己建表**必须用自有前缀**（`mod_<模块名>_xxx`），并在启动时 `CREATE TABLE IF NOT EXISTS`。不要改内置表结构——升级迁移按自己的节奏跑，你的改动会被下一次迁移打乱。

```python
def setup():
    db.x("CREATE TABLE IF NOT EXISTS mod_hello_log("
         "id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, msg TEXT)")
```

SQLite 连接是 `check_same_thread=False` + 每语句新建游标，多线程写要注意 `OperationalError: database is locked`，重试即可。

### 5.5 系统数据

```python
from bkdashboard import sysinfo

sysinfo.SYS.overview()        # 概览快照（cpu/mem/disks/net/load/top 进程…）
sysinfo.SYS.procs("mem", 20)  # 进程列表
sysinfo.SYS.demo              # True 时是演示数据（Windows/无 /proc 环境）
```

直接读 `/proc`、`subprocess` 都可以，但**别在请求线程里跑超过 1 秒的命令**——面板是 ThreadingHTTPServer，慢请求会拖慢前端轮询（概览每 3 秒一次），并且会被写进 `error.log` 的慢请求记录。重活放后台线程 + 缓存结果：

```python
import threading, time
_cache = {"ts": 0, "data": None}

def refresh():
    while True:
        _cache["data"] = heavy_scan()
        _cache["ts"] = time.time()
        time.sleep(60)

def setup():
    threading.Thread(target=refresh, daemon=True).start()

@web.route("GET", r"/api/x-hello/scan")
def scan(ctx):
    return {"ts": _cache["ts"], "data": _cache["data"]}
```

### 5.6 日志

```python
from bkdashboard import web
web.write_error_log("hello: %s" % some_error)   # -> data/logs/error.log
```

---

## 6. 完整示例：磁盘阈值监控

```python
# modules/diskwatch.py
"""磁盘使用率监控：超阈值记事件，页面展示各挂载点。"""

import os
import shutil
import time

from bkdashboard import db, web

NAME = "磁盘监控"
DESC = "按挂载点检查使用率，超过阈值写入事件"
MENU = "扩展"
THRESHOLD = 85


def _mounts():
    rows = []
    with open("/proc/mounts", "r", encoding="utf-8") as f:
        for line in f:
            dev, mnt, fstype = line.split()[:3]
            if fstype in ("proc", "sysfs", "tmpfs", "devtmpfs", "overlay", "squashfs", "cgroup2"):
                continue
            try:
                u = shutil.disk_usage(mnt)
            except OSError:
                continue
            if u.total < 1024 ** 3:      # 跳过 <1G 的挂载点（/boot/efi 之类）
                continue
            rows.append({"mount": mnt, "used": u.used, "free": u.free, "total": u.total,
                         "percent": round(100.0 * u.used / u.total, 1)})
    return rows


def _watch():
    while True:
        try:
            for m in _mounts():
                if m["percent"] >= THRESHOLD:
                    key = "mod_diskwatch.%s" % m["mount"]
                    last = db.get_setting(key) or "0"
                    if time.time() - float(last) > 3600:      # 每小时最多记一次
                        db.log_event("扩展", "disk", "%s 使用率 %s%%" % (m["mount"], m["percent"]),
                                     {"mount": m["mount"]})
                        db.set_setting(key, str(int(time.time())))
        except Exception as e:
            web.write_error_log("diskwatch: %s" % e)
        time.sleep(300)


def setup():
    import threading
    threading.Thread(target=_watch, daemon=True).start()

    @web.route("GET", r"/api/x-diskwatch/disks")
    def disks(ctx):
        return {"threshold": THRESHOLD, "rows": _mounts()}
```

页面文件 `modules/ui/diskwatch.html` 用第 4 节的模板，把 `x-hello/disks` 改成 `x-diskwatch/disks`，`percent` 超过 `threshold` 时标红即可。

---

## 7. 调试

| 现象 | 查哪里 |
| --- | --- |
| 模块列表显示「失败」 | 设置页那行的异常摘要；点「重新加载」后再看 |
| 接口 404 | 路径必须以 `/api/` 开头；`error.log` 里有 `route-miss GET /api/...` |
| 接口 500 | `data/logs/error.log` 的 traceback（`web.write_error_log` 也会写这里） |
| 页面空白 | 浏览器控制台；iframe 页面按 F12 时选 iframe 上下文 |
| 改了代码不生效 | 是否点了「重新加载」；结论：重载会回收旧路由，但**模块级全局变量会重置** |
| 前端报「未登录」 | 模块页 fetch 忘了 `credentials: "same-origin"` 或没带 cookie |

命令行验证（在服务器上）：

```bash
cd /opt/bkdashboard
python3 -c "import sys;sys.path.insert(0,'.');from bkdashboard import modules;print(modules.load_all())"
grep -n "route-miss\|Traceback" data/logs/error.log | tail
```

---

## 8. 常见坑

1. **路由重复注册**：面板在重新加载前会回收 `__module__` 以 `bkmod_` 开头的处理器；如果你的处理器被别的模块引用、包了一层，回收可能失效——不要给 `web.route` 包装饰器。
2. **忘了读请求体**：POST 处理器不调 `ctx.json()` 也不 `drain()`，keep-alive 下残留字节会被当成下一个请求行，表现为 `501`、`Failed to fetch`。面板会在响应后兜底清理，但流式读取路径必须自己 `mark_body_done()`。
3. **慢请求**：超过 1.5 秒会写 `error.log`；概览轮询是 3 秒一次，别在请求线程里 `subprocess` 长命令。
4. **静态资源位置**：只能放 `modules/ui/`，通过 iframe 页面引用相对路径；`web/static/` 是主程序的，升级会覆盖。
5. **改内置表**：不要。升级迁移不认你的字段，轻则丢数据重则起不来。
6. **权限**：模块以 root 跑，写文件都有效——也意味着一个 `os.path.join` 写错可能删到系统目录。路径一律 `os.path.realpath` 后再校验前缀。
7. **端口/入口假设**：接口路径前缀是随机的，前端一律从 `location.pathname` 推；后端一律用 `/api/...` 相对路径注册。
8. **升级兼容**：模块可能跨越多个面板版本存活。用到 `ctx` / `web` 的新成员时，加 `getattr` 兜底，别让旧面板直接崩。

---

## 9. 内置能力：地区限制（可复用）

面板自带 `bkdashboard.geo` 与 `bkdashboard.geoip`，模块可以直接用它们做「按归属地判断」：

```python
from bkdashboard import geo

def setup():
    @web.route("GET", r"/api/x/mine/where")
    def where(ctx):
        info = geo.lookup(ctx.ip)          # {"found":True,"country":"中国","province":"某省",...}
        ok, reason = geo.check(ctx.ip)     # 按当前面板规则判定
        return {"ip": ctx.ip, "region": geo.region_text(ctx.ip), "allowed": ok, "reason": reason}
```

要点：

- 库文件在 `data/geoip/`，**没有库时 `lookup()` 返回 `found=False`**，别直接下标取字段。
- `geo.check()` 读的是面板当前的地区规则；只想自己判断就用 `geo.lookup()`。
- 面板在 `dispatch` 最前面已经做了一次地区拦截，被拦的请求根本到不了模块。

---

## 10. 发布与共用

模块是单文件 + 一个 HTML，直接分发即可：

```bash
tar -czf diskwatch.tar.gz -C modules diskwatch.py ui/diskwatch.html
# 目标机
tar -xzf diskwatch.tar.gz -C /opt/bkdashboard/modules
bk restart   # 或设置页点「重新加载」
```

多个模块共存时，注意：导航分组同名会合并；接口前缀不要撞；后台线程用 `daemon=True`（否则停服务会挂住）。

---

## 11. 版本目录约定

本项目在 `D://AI-Build//BKDashboard//` 下按版本号分文件夹存放：

```
BKDashboard/
├── README.md            ← 总说明（跨版本共用）
├── docs/                ← 开发与配置文档（跨版本共用）
│   ├── EXTEND.md
│   └── UPDATE-FEED.md
├── V1.3.1/              ← 该版本的完整源码 + dist/
└── V1.4.0/              ← 下一个版本
```

**改版本时的流程**：

1. 复制上一个版本目录：`cp -r V1.3.1 V1.4.0`（Windows 下直接复制文件夹）。
2. 在新目录里改 `VERSION` 与 `bkdashboard/__init__.py` 的 `__version__`（保持一致）。
3. 改代码 → `python scripts/build.py "更新说明"`（会自动同步 `web/index.html` 的 `?v=` 缓存参数）。
4. 部署：`dist/bkdashboard-<版本>.tar.gz` 传到服务器 `/root/bkup/`，再走
   `updater.apply_package()` 或面板「检查更新」。
5. 文档留在 `BKDashboard/` 根目录（不要复制到每个版本目录里），改完记得同步。

> 旧版本目录留着做对照即可，不再修改；`dist/` 里的历史包不需要保留。
