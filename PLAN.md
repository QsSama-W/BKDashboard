# bkpanel 计划书 v1.0

轻量 Linux 服务器运维面板。最低规格：**1 核 / 200MB 内存 / 1GB 磁盘**，纯 Python 标准库实现，零第三方依赖。

---

## 1. 目标与约束

| 项 | 取值 |
| --- | --- |
| 资源预算 | 常驻 RSS ≤ 45MB，空闲 CPU ≤ 0.3%，无定时任务风暴 |
| 运行时依赖 | 系统自带 `python3 (≥3.8)`；不依赖 pip 包、不依赖 nginx、不依赖 node |
| 安装目录 | `/opt/bkpanel`（代码与运行时数据分离，升级不碰 data） |
| 数据库 | SQLite（`/opt/bkpanel/data/bkpanel.db`，WAL 模式） |
| 进程模型 | 单进程 + 按连接派生线程（ThreadingHTTPServer），不做多进程 |
| 支持系统 | Debian/Ubuntu、CentOS/RHEL/Rocky/Alma、Alpine、Fedora、openSUSE |
| 初始化 | 服务 `bkpanel.service`（systemd）/ `bkpanel`（openrc） |

**非目标（v1 明确不做）**：多用户与权限分级、站点/数据库一键部署（这是宝塔的活儿）、插件市场、集群、云厂商安全组 API 直连（云安全组给指引；本机防火墙的接管见 §14）。

---

## 2. 技术选型与理由

| 选择 | 理由 |
| --- | --- |
| 标准库 `http.server` + 自研路由 | 省掉 uvicorn/FastAPI 约 60~80MB 常驻内存，200MB 机器上这是生死线 |
| 直接解析 `/proc` 与 `/sys`（不用 psutil） | psutil 编译依赖在 Alpine/精简镜像上经常失败；自解析少 10MB 内存、启动快 |
| SQLite + 内存环形缓冲 | 图表用最近 24h 采样（60s/点，1440 行/天，保留 7 天）足够，写入量可忽略 |
| 原生 WebSocket（自实现握手与帧） | 终端需要低延迟；标准库无 WS，但握手与帧编解码约 150 行可控 |
| 前端零框架（原生 JS + CSS 变量） | 无构建步骤，升级即覆盖文件；避免 node 工具链 |
| 单一配置文件 `data/config.json` + 单一 DB | 备份 = 拷 `data/` 目录，升级 = 覆盖代码目录 |

---

## 3. 目录结构

```
/opt/bkpanel/
├── bk                     # CLI 入口（软链到 /usr/local/bin/bk）
├── install.sh             # 安装/修复脚本（幂等）
├── VERSION
├── systemd/bkpanel.service
├── bkpanel/               # 代码（升级时整体替换）
│   ├── main.py            # 进程入口
│   ├── cli.py             # bk 子命令与交互菜单
│   ├── conf.py            # config.json 读写、随机端口/入口/密码
│   ├── db.py              # schema 建表与迁移
│   ├── auth.py            # 口令哈希、会话、登录限速、安全入口校验
│   ├── web.py             # HTTP 服务、路由、静态资源、WebSocket
│   ├── sysinfo.py         # CPU/内存/磁盘/负载/网络/IO/进程采集
│   ├── api_system.py      # 概览/进程/记录类接口
│   ├── api_ops.py         # 文件/计划任务/日志/fail2ban 接口
│   ├── api_admin.py       # 设置/版本更新/服务/模块接口
│   ├── files.py cronjob.py logs.py fail2ban.py
│   ├── term.py            # PTY 会话
│   ├── guard.py           # 已装面板检测
│   ├── updater.py singbox.py modules.py
├── web/                   # 前端（升级时整体替换）
│   ├── index.html app.js style.css vendor/xterm.*
├── modules/               # 扩展模块目录（升级保留）
└── data/                  # 运行时数据（升级永不覆盖）
    ├── config.json bkpanel.db logs/ tmp/ backups/
```

---

## 4. 数据模型（SQLite）

```sql
meta(key PK, value)                       -- schema_version / installed_at / panel_version
users(id PK, name UNIQUE, pw_hash, pw_salt, pw_iter, created, updated, last_login)
sessions(sid PK, user_id, ip, ua, created, last_seen, expires)
login_log(id PK, ts, ip, ua, ok, reason)  -- 登录审计，保留 5000 条
events(id PK, ts, actor, kind, message, extra)  -- 面板操作审计
metrics(ts PK, cpu, mem, disk_pct, net_rx, net_tx, io_r, io_w, load1)  -- 7 天
settings(key PK, value)                   -- 可扩展键值
```

迁移策略：`schema_version` 单调递增，`db.migrate()` 顺序执行缺失的迁移函数；只做加表/加列（`ALTER TABLE ADD COLUMN` 容错），不做破坏性变更。

---

## 5. 安全设计

1. **口令**：PBKDF2-HMAC-SHA256，200000 迭代，16 字节随机盐；安装时生成 16 位强密码，**仅安装输出打印一次**，库内只有哈希。终端 `bk passwd` 重置（root 权限即最高权限）。
2. **安全入口**：`/<entry>/` 随机 10 位十六进制路径前缀；非该前缀一律 404（不暴露面板存在），首页重定向也走入口。`bk entry` 修改，改后旧入口立即失效。
3. **会话**：HttpOnly + SameSite=Lax 的 `bk_sid`；服务端 600s 空闲滑动超时（可配 60~86400），超时/重启后仍受 expires 约束；退出即删；同 IP 会话数上限 5。
4. **登录限速**：同 IP 连续失败 5 次锁 15 分钟；失败也计入 `login_log`；面板自身不做 fail2ban 依赖，内建等效防护。
5. **传输**：默认 HTTP；提供 `bk tls on --cert --key` 预留（v1 用 Caddy/Nginx 反代或自签，见 §11 待办）。
6. **危险操作**：kill 进程、删文件、改防火墙、执行 shell 一律写 `events` 审计；删文件走确认令牌（前端二次确认 + 后端 `confirm=1`）。
7. **路径安全**：文件模块 `os.path.realpath` 规范化，拒绝 `..` 越界后仍以 root 身份受路径白名单根 `/` 约束；默认禁止读写 `data/config.json`（防止口令哈希与入口泄露）与 `/proc/kcore` 等特殊文件。

---

## 6. 安装流程

```
install.sh
 ├─ 0. root 检查、系统识别、架构识别
 ├─ 1. 依赖：python3(≥3.8)、curl/wget、tar、openssl、ss、crontab（缺则按包管理器装）
 ├─ 2. 已装面板检测（guard.py 全表扫描，命中即中止）
 ├─ 3. 复制代码到 /opt/bkpanel（保留 data/），或从远端 tarball 拉取
 ├─ 4. 初始化：随机端口(20000-60000 且未被占用) / 随机入口 / 随机密码 → 写 config.json，建库
 ├─ 5. 注册服务并启动（systemd / openrc），等待 200 健康检查
 ├─ 6. 防火墙放行端口 TCP v4+v6（ufw / firewalld / nft / iptables 自动识别）
 ├─ 7. 输出：访问地址、安全入口、用户名、密码（仅此一次，同时提示 bk passwd 修改）
 └─ 8. 云厂商检测（阿里云/腾讯云/AWS…）→ 打印「还需在控制台安全组放行该端口」的明确指引
```

**已装面板检测清单**（命中任意一项即拒绝，`--force` 可绕过但会二次确认）：

宝塔 bt / aaPanel / 1Panel / AMH / 小皮 phpstudy / WDCP / 旗鱼云梯 / kangle / 护卫神 / 宝塔 Windows 版残留 / EasyPanel / Webmin / Cockpit / VestaCP / HestiaCP / ISPConfig / Plesk / DirectAdmin / CWP / Ajenti / Froxlor / Nginx Proxy Manager / RunCloud / CloudPanel / Moss / Hestia。
判定依据三层：①命令存在（bt/1pctl/amh/aaPanel…）②特征目录（`/www/server/panel`、`/usr/local/1panel`、`/etc/webmin`…）③监听端口（8888/8443/8090/2087/2222/8443…）。

---

## 7. 功能模块与实现要点

| 模块 | 内容 | 实现要点 |
| --- | --- | --- |
| 概览 | CPU 总/各核、内存/交换、负载、运行时长、磁盘使用、实时网络速率、磁盘 IO | `/proc/stat`、`/proc/meminfo`、`/proc/loadavg`、`/proc/diskstats`、`/proc/net/dev` 差分；1s 采样缓存 |
| 图表 | 24h CPU/内存/网络/IO 曲线 | `metrics` 表 + 后台采样线程（60s），前端自绘 SVG 折线（无图表库） |
| 进程 | 列表（PID/用户/CPU/内存/命令/状态）、排序、搜索、结束进程 | `/proc/<pid>/{stat,status,cmdline}`；CPU% 用两次采样差值；SIGTERM→SIGKILL 二次确认 |
| 流量 | 各网卡累计与速率、连接数 | `/proc/net/dev`、`/proc/net/tcp` 统计 ESTABLISHED |
| 磁盘 IO | 各设备读写速率与累计 | `/proc/diskstats`，过滤 loop/ram |
| SSH 记录 | 最近成功/失败登录、来源 IP、用户 | 解析 `/var/log/auth.log`、`/var/log/secure`、`/var/log/messages`；兜底 `last -n 30` |
| 文件 | 浏览/新建/重命名/删除/上传/下载/在线编辑（≤512KB）/权限 | `os.scandir` + 流式上传下载；编辑器 CodeMirror 不引入，用 textarea + 等宽字体 |
| 计划任务 | root crontab 读写、`/etc/cron.d` 查看、启停 cron 服务 | `crontab -l/-`、`/etc/crontab`、`/etc/cron.d/*`；保存前语法校验（5 段 + 命令） |
| 日志 | 白名单日志列表、tail N 行、实时跟随 | `/var/log`、nginx/mysql 常见路径自动发现；`journalctl -n` 兜底；gzip 不支持（提示） |
| 防火墙 | 状态、规则表、放行/删除端口、v4+v6 同步、持久化 | 抽象 4 种后端，统一 `open/close/list`；iptables 直接 `-I INPUT`，ufw 用 `allow`，firewalld 用 `--add-port`，nft 写 `inet filter` |
| fail2ban | 运行状态、jail 列表、封禁记录、解封/封禁、一键安装 | `fail2ban-client status`/`get <jail> banip`；未安装则给一键安装（apt/apk/yum） |
| 终端 | 全功能 PTY shell、窗口自适应、多会话 | `pty.openpty` + `Popen(/bin/bash -l)`，WebSocket 双向，`TIOCSWINSZ` 同步行列 |
| sing-box | 可选安装、状态、日志、配置查看 | 自动拉取 `Uxnar/script` 仓库脚本（raw 主源 + jsdelivr 备源），在面板终端内以 PTY 交互执行，保留原脚本全部菜单 |
| 设置 | 改密码、改端口、改入口、会话超时、版本检查/更新、重启服务 | 全部走 `bk` 同一套函数，避免双实现 |
| 扩展 | `modules/*.py` 自动加载 | 约定 `NAME/MENU/register(router)`；提供示例 `modules/example.py.disabled` |

---

## 8. 接口一览（全部挂在 `/<entry>/api` 下）

```
POST /login  /logout            GET  /session
GET  /overview  /metrics?hours=  /procs?sort=&limit=  /disks  /net  /io  /ssh
POST /proc/kill
GET  /files?path=  /file/read?path=  /file/download?path=
POST /file/save  /file/mkdir  /file/rename  /file/delete  /file/chmod  /file/upload
GET  /cron  POST /cron/save     GET /cron/files
GET  /logs  /log/tail?path=&lines=
GET  /fw/status  /fw/rules   POST /fw/open  /fw/close
GET  /f2b/status  POST /f2b/install  /f2b/unban  /f2b/ban
GET  /term/ws (WebSocket)  POST /term/new  /term/close
GET  /singbox/status  POST /singbox/install
GET  /version  POST /update/check  /update/run
POST /setting/password  /setting/port  /setting/entry  /setting/timeout  /service/restart
```

统一响应：`{"ok":true,"data":...}` / `{"ok":false,"error":"..."}`；HTTP 状态码同步（401 未登录、403 限速、404 入口不对）。

---

## 9. 更新机制（数据零丢失）

- 远端 `manifest.json`：`{"version":"1.0.1","url":"...tar.gz","sha256":"...","notes":"..."}`，默认指向 `Uxnar/bkpanel` 仓库 raw；`bk update --feed <url>` 可换源。
- 流程：检查版本 → 下载到 `data/tmp` → 校验 sha256 → 解压到 `data/staging` → 备份现有代码到 `data/backups/<ts>` → 原子替换 `bkpanel/ web/ VERSION bk install.sh`（`data/ modules/` 保留）→ `db.migrate()` → 重启服务 → 健康检查失败则自动回滚备份。
- CLI `bk update` 与面板「检查更新」共用 `updater.py`，无网络时仅提示，不影响面板运行。

---

## 10. 里程碑

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| P0 骨架 | 配置/DB/认证/路由/静态壳；登录→空面板 | 登录成功、错误密码被限速、非入口 404、600s 空闲踢出 |
| P1 监控 | 概览/图表/进程/流量/IO/SSH 记录 | 数值与 `top`/`free`/`df` 误差 <2%，1 核下 CPU 增量 <1% |
| P2 运维 | 文件/计划任务/日志/防火墙/fail2ban | 放行端口后 `ss -lntp` 与规则表可见，v4+v6 双栈生效 |
| P3 终端与扩展 | PTY 终端、sing-box 安装、模块加载、更新 | 终端可跑 `vi/top`，窗口自适应；更新后 data 完整 |
| P4 安装器与文档 | install.sh、guard、CLI 菜单、README | 全新最小系统一条命令装完，输出一次密码，端口已放行 |

本计划书即为施工顺序：**先骨架（P0），再按 P1→P2→P3→P4 逐层加功能，不跳步**。

---

## 11. 风险与对策

| 风险 | 对策 |
| --- | --- |
| 200MB 机器 OOM | 全局限流：进程列表 500 行、文件列表 2000 项、日志 tail ≤2000 行；大文件流式处理，不整读 |
| 不同发行版防火墙差异 | 4 后端抽象 + 安装时实探测；失败不阻断安装，改为打印手工命令 |
| iptables 规则重启丢失 | 写规则同时调用 `netfilter-persistent save` / 写 `/etc/iptables/rules.v4|v6` |
| WebSocket 被反代破坏 | 终端同时支持 `?poll=1` 降级（前端自动切换） |
| 升级把用户数据覆盖 | 代码/数据目录物理分离；升级只替换代码，替换前整目录备份 |
| 已有面板机器冲突 | guard 三层检测，默认拒绝安装 |
| 云安全组未放行 | 安装末尾打印云厂商专属提示，面板「连通性自检」给出 URL 与端口 |

## 12. 后续预留（不在 v1 交付）

TLS 证书托管、云安全组 API、告警通知（邮件/webhook）、备份到对象存储、多用户权限、Docker 管理、网站/数据库一键部署。
接口已预留：`modules/` 插件机制 + `settings` 键值表 + `updater` 远端清单。

---

## 13. 交付状态（v1.0.0）

| 里程碑 | 状态 | 说明 |
| --- | --- | --- |
| P0 骨架 | 完成 | 配置/DB/路由/认证/静态壳；登录、限速、入口 404、空闲超时均已实测 |
| P1 监控 | 完成 | `/proc` 直读，2s 采样；图表数据入库 7 天；演示模式可本地预览 |
| P2 运维 | 完成 | 文件（上传/下载/编辑/权限）、crontab、日志、防火墙四后端、fail2ban |
| P3 终端与扩展 | 完成 | PTY + 自实现 WebSocket（含分片与 ping/pong 单测）、sing-box 拉取安装、模块加载、校验式更新 |
| P4 安装器与文档 | 完成 | install.sh（本地/远端双路径）、guard 20 类面板检测、bk 菜单、README |

### 真机验证（Debian 13 / 1 核 / 968MB，2026-12-05）

在 39.109.51.188 上完成安装、7 次远端更新与 18 项回归：

- 更新链：manifest → 下载 → sha256 → 覆盖代码 → 备份 → 重启，`data/config.json`、SQLite、`modules/` 全程保留，旧版自动留档 `data/backups/upd-*`。
- 采集：概览接口 2~3ms；进程 95 个；图表 60s 采样入库；面板常驻 RSS 27~33MB（systemd 显示的 144M 含 page cache，非进程占用）。
- 终端：WebSocket 101 握手 → 命令执行 → 输出回传闭环通过（真机 + 浏览器各一次）。
- SSH 记录：机器无 `/var/log/auth.log`（纯 journald），自动回退解析 `journalctl -u ssh`，成功 45 条、来源标注 journald。
- 防火墙：iptables 后端，放行面板与 SSH（31412）双栈 v4+v6，重复放行自动去重，删除按规则原文精确匹配；`INPUT` 默认 ACCEPT 时界面明确提示「只放行不拦截」。
- sing-box：读取 `/etc/sing-box/uris.txt`，展示 v4/v6 两条 VLESS Reality 链接并可一键复制。
- 修复项：keep-alive 未消费请求体导致的 501/Failed to fetch、终端 WsConn 二次包装崩溃、概览渲染 undefined、每核 CPU 恒 0、日志白名单报错。

剩余未验证：Alpine（openrc）、ufw/firewalld 后端、fail2ban 一键安装、Windows 端口占用差异——均在无此类环境的机器上，逻辑已做分支但未实测。

---

## 14. 2.2.0 防火墙接管（重做）

### 历史失败路径

- **2.0.10 / 2.0.11**：直接把 `INPUT` 默认策略改成 DROP，规则写错或进程崩溃都会留下永久拒绝状态 → 失联。
- **2.0.12–2.0.17**：改走 ufw 的默认拒绝；ufw 启用 / 重载与 allow 列表、IPv6 不同步仍会挡掉 SSH。
- **2.0.18–2.0.21**：自建 `BKD_IN` 链，但用本机回环连接「自检」——回环本来就有单独放行，测了等于没测；启动自动重建，旧端口残留仍可能挡住。
- **2.0.22–2.0.23**：退化为仅管理放行规则。
- **2.0.24 起**：整体移除。

### 2.2.0 的约束与实现

1. **永不修改默认策略**：规则全部在自建链 `BKFW`，`INPUT` 只有一条跳转到它。删跳转即恢复系统防火墙。
2. **必须能点出面板端口与 SSH 端口**：SSH 端口来自 `sshd_config`、实际监听端口和 22 兜底；任一为空就拒绝接管。
3. **先建后验，最后挂载**：链先写满，再 `-S` 读回逐条核对（回环、ESTABLISHED、面板 / SSH / 放行端口、ICMP、末尾 DROP），全部通过才插跳转；任何一步失败立即拆掉。
4. **新连接验证**：接管后强制关闭操作者 IP 的每个 HTTP 响应，只有 TCP 连接是在规则生效之后才被 accept 的请求才算数；30 秒内没有新连接 → 删跳转。
5. **重启 fail-open**：面板每次启动先删自己的跳转与链，再读状态；已确认的接管不会带过重启。规则被外部清掉时看门狗标记失效。
6. **自救**：`bk fw off` / `bk fw confirm` / `bk fw status`；卸载脚本也会删这个链。接管流程不碰默认策略与 ufw / firewalld 规则；唯一例外是从旧版 `BKD_IN` 残留恢复被其改成 DROP 的 `INPUT`。
