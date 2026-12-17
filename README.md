# BKDashboard

极简 Linux 服务器运维面板。纯 Python 标准库实现，零第三方依赖、零 pip、零编译，常驻内存约 30–45 MB，1 核 200 MB 的小机器也能跑。

- **项目主页**：https://github.com/QsSama-W/BKDashboard
- **插件仓库**：https://github.com/QsSama-W/BKDashboard-MOD

---

## 功能

| 分类 | 内容 |
| --- | --- |
| 运行 | 概览（CPU / 内存 / 磁盘 / 负载 / 流量 / 磁盘 IO）、监控（历史曲线）、进程（搜索 / 结束）、网络（连接与监听端口） |
| 运维 | 文件管理（浏览 / 编辑 / 上传下载 / 权限）、计划任务、日志（系统与面板日志）、SSH 登录记录 |
| 安全 | 防火墙接管（默认拒绝 + 端口白名单 + IP 黑名单）、fail2ban 防 SSH 爆破、地区访问限制、PTY 终端 |
| 系统 | 插件管理（上传 / 仓库安装 / 启停 / 删除）、设置（账号、会话、时区、更新） |
| 其它 | 随机安全入口、登录失败锁定、远端一键更新、面板自监控 |

### 界面

浅灰雾底 + 近白卡面，材质只有两种：**凸面**（卡片、按钮、弹窗）与**凹槽**（输入框、标签栏、输入区）。凹槽只出现在凸面里，不直接铺在页面底上。

- 概览的六个指标卡带 **270° 开口表盘**：CPU / 内存 / 磁盘按占用率填充，超过 75% 转琥珀、90% 转红。
- 数字全部等宽（`tabular-nums`），刷新时布局不抖；主读数与单位分两档，长数值换行不截断。
- 跟随系统深浅色，侧栏底部可在 **跟随系统 / 浅色 / 深色** 三态间切换，选择记在浏览器本地。
- 宽度 ≤ 900px 时侧栏自动变成底部导航。
- 页面不显示滚动条，长表格、日志、文件列表照常滚动。

### 防火墙接管

面板可以把入站流量接管成「默认拒绝 + 显式放行」，但**不修改系统防火墙的默认策略**：

- 所有规则写在面板自己的链 `BKFW` 里，`INPUT` 只加一条指向它的跳转。删掉跳转，系统原有防火墙立即恢复原样。
- 接管时**始终放行**：当前面板端口、SSH 端口（`sshd_config` + 实际监听端口，任一检测不到就拒绝接管）、回环、已建立连接、ICMP/ICMPv6；放行端口默认 80 / 443，可增删；另可维护 IP / CIDR 黑名单。
- **确认不是点按钮**：规则写入后，面板会强制关闭响应连接，只有浏览器用**规则生效后新建立的 TCP 连接**再次访问成功，接管才落定。30 秒内没有新连接就自动解除——HTTP keep-alive 骗不过去。
- **面板重启自动解除**：启动时先删掉自己的链和跳转（fail-open），再决定是否重新接管。旧规则不可能撑过一次重启或一次升级。
- 接管流程从不改写系统默认目标；唯一例外是升级时发现旧版 `BKD_IN` 残留且 `INPUT` 停在 DROP——此时自动恢复 ACCEPT，否则删掉旧链会把人挡在外面。
- ufw / firewalld 正在运行时，它们的 reload 会重建 `INPUT`，接管会失效；页面会提示，规则被外部清掉时状态会显示「已失效」。

被挡在外面的自救：

```bash
bk fw                # 查看接管状态、放行端口与规则
bk fw off            # 删除 BKFW 链与跳转（系统策略不动）
bk fw on             # 命令行接管：90 秒内 bk fw confirm 保留，否则自动解除
bk fw confirm        # 保留接管
bk fw allow 80 443   # 追加放行端口
bk fw deny 1.2.3.4   # 追加黑名单
```

云安全组 / 商家 NAT 白名单仍然在最外层，面板控制不了那一层。

### 地区访问限制

按 IP 归属地决定是否放行，支持「只允许」与「禁止」两种模式。

- 选地区不用手打：按**大洲页签**选（中国大陆 / 亚洲 / 欧洲 / 非洲 / 北美洲 / 南美洲 / 大洋洲 / 南极洲）。中国大陆页签直辖市排最前，其余按拼音排序，可展开到「省－市」；中国香港、中国澳门、中国台湾列在「亚洲」页签里。
- 地区可以是层级路径：`中国` 覆盖所有省份，`中国|某省` 只覆盖该省，`中国|某省|某市` 到市一级。
- 白名单 IP 或 CIDR 始终放行；内网与本机地址可配置是否放行。
- 使用开源 ip2region 离线库，国家 / 省 / 市三级，查询约 0.05 毫秒。首次使用在面板里点「下载 / 更新 IP 库」。
- **防锁死**：在面板保存规则后有 120 秒倒计时，不确认自动回滚；被挡在外面时用 SSH 执行 `bk geo clear` 立即解除。

### 插件

插件以 root 身份在面板进程里运行，没有沙箱 —— 只安装你信任来源的插件。

面板「插件」页可以：

- 上传 `.py`（单文件）或 `.zip`（`<标识>.py` + 可选 `ui/<标识>.html`）安装
- 从插件仓库索引安装（**没有 sha256 的条目会被拒绝**）
- 停用 / 启用 / 删除（删除前自动备份）

官方插件仓库：https://github.com/QsSama-W/BKDashboard-MOD

| 插件 | 作用 |
| --- | --- |
| frp | frp 内网穿透：frpc 多连接 / frps 单实例的安装、启停、配置与日志 |
| cftun | Cloudflare 账号隧道：隧道、ingress 规则、DNS 绑定 |
| argo | Cloudflare 快速隧道：免账号把本地服务临时暴露到公网 |
| warp | 给纯 IPv6 主机套一个 WARP 的 IPv4 出口 |
| sing-box | sing-box 状态、入站、分享链接、交互式安装 |

---

## 环境要求

| 项目 | 最低 | 建议 |
| --- | --- | --- |
| 系统 | Debian / Ubuntu / RHEL / CentOS / Rocky / Alma / Fedora / Alpine / openSUSE | — |
| Python | 3.8 | 3.10+ |
| 内存 | 100 MB | 256 MB |
| 磁盘可用 | 600 MB | 1 GB |
| 初始化 | systemd | — |
| 网络 | IPv4 或 IPv6 | 面板默认同时监听 IPv4 与 IPv6（一个端口即可） |

安装器会在动系统之前检查 root 权限、Python 版本、硬件规格与其它面板冲突（宝塔 / aaPanel / 1Panel / AMH / 小皮 / Webmin / Cockpit 等 20 种）。硬件不达标会拒绝安装，可用 `--force` 或 `BKDASHBOARD_SKIP_CHECK=1` 跳过。

---

## 安装

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/install.sh)
```

或者下载后执行：

```bash
curl -fsSL https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/install.sh -o install.sh
bash install.sh
```

国内网络可走镜像：

```bash
BKDASHBOARD_PKG_MIRROR=https://cdn.jsdelivr.net/gh/QsSama-W/BKDashboard@main/dist/bkdashboard.tar.gz \
  bash install.sh
```

安装完成后会在**最后几行**打印面板地址、用户名、初始密码（前面的服务安装输出都在它之前）。密码只显示一次、不落盘，请立刻保存；错过了用 `bk passwd` 重置。

### 公网地址

云主机的公网 IP 通常是 NAT 映射、不在网卡上，所以安装器会顺手探测一次（只发一个 GET，不含本机数据），成功就把面板地址换成公网 IP：

```bash
bash install.sh --no-detect        # 不想探测就加这个
```

没探测到也没关系，装完随时可以设置：

```bash
bk url 203.0.113.5            # 公网 IP
bk url panel.example.com      # 域名
bk url                        # 列出所有可用地址（公网 / 内网 / IPv6）
bk url clear                  # 清除设置
```

可选参数：

```bash
bash install.sh --port 8443          # 指定端口
bash install.sh --force              # 跳过硬件与面板冲突检查
```

---

## 使用

### IPv6

面板默认监听 `::`（IPv4 + IPv6 双栈），不需要额外配置，IPv4 客户端会以 `::ffff:a.b.c.d` 形式接入并被正确识别。

如果 IPv6 访问不了，按顺序检查：

```bash
ip -6 addr show                     # 机器有没有全局 IPv6 地址
sysctl net.ipv6.bindv6only          # 应为 0（面板已显式关闭，不依赖这个值）
ss -lntp | grep <面板端口>           # 应看到 [::]:端口
# 端口可达性由云安全组 / 系统防火墙 / 面板接管共同决定
```

最后还要确认云厂商的安全组放行了该端口的 **IPv6** 入站（很多默认只放行 IPv4）。

### 访问地址

面板没有域名时，CLI 显示的是**网卡上的地址**。云主机的公网 IP 通常是 NAT 映射、不在网卡上，所以看到的往往是内网地址。设置一次即可：

```bash
bk url 203.0.113.5            # 公网 IP
bk url panel.example.com      # 域名
bk url https://panel.example.com   # 带协议（不再追加端口）
bk url                        # 列出所有可用地址
bk url clear                  # 清除设置
```

设置后 `bk status`、安装完成提示、菜单里都会把公网地址排在第一位，其余地址（内网 / IPv6）照常列出。

### 登录

浏览器打开安装完成时给出的地址（形如 `http://服务器IP:端口/随机入口/`），输入用户名与密码。

安全入口是随机生成的，**只有通过它才能看到登录页**；直接访问 IP 加端口会得到 404。入口可以在面板「设置」里重置。

### 导航

| 分组 | 页面 |
| --- | --- |
| 运行 | 概览、监控、进程、网络 |
| 运维 | 文件、计划任务、日志、SSH 记录 |
| 安全 | 防火墙、fail2ban、地区限制、终端 |
| 系统 | 插件、设置 |

装了带页面的插件后，「扩展」分组会出现它们的入口。

### 常用操作

- **改端口 / 改入口 / 改密码**：终端执行 `bk` 进入菜单，或在面板「设置」里改
- **更新面板**：面板「设置 → 检查更新」，或终端 `bk update`。更新会替换全部代码 —— **包括 `bk` 脚本和 `bk` 菜单本身**（`bkdashboard/cli.py`）以及 Web 终端组件（xterm）—— 然后**重启面板服务**。影响：
  - 面板上的 Web 终端会话会被断开（更新前会提示有几个）
  - 登录会话失效，需要重新登录
  - **防火墙接管会自动解除**（面板重启一律 fail-open，需要重新启用）
  - 正在运行的 `bk` 菜单**不会被打断**，但它用的是更新前的代码，退出重新执行 `bk` 才生效
  - `data/` 与 `modules/` 不受影响
- **看日志**：终端 `bk logs`
- **换主题**：侧栏底部的主题按钮循环切换「跟随系统 → 浅色 → 深色」
- **解除防火墙接管**：SSH 执行 `bk fw off`；面板重启也会自动解除
- **卸载**：终端 `bk uninstall`（**默认连数据一起删**；想保留账号、规则、IP 库、插件和历史记录用 `bk uninstall --keep-data`）
- **被地区规则挡在外面**：SSH 执行 `bk geo clear`

---

## 终端命令

```
bk                 进入管理菜单
bk status          查看运行状态与访问地址
bk passwd          重置登录密码
bk port <端口>      修改端口
bk entry           重置随机入口
bk update          从远端更新
bk logs            查看面板日志
bk fw              查看防火墙接管状态
bk fw on           命令行接管（90 秒内未 confirm 自动解除）
bk fw off          立即解除接管（自救，系统策略不动）
bk fw confirm      保留命令行发起的接管
bk fw allow 80 443 追加放行端口
bk fw deny 1.2.3.4 追加 IP 黑名单
bk geo             查看地区访问限制
bk geo clear       立即解除地区限制
bk uninstall       卸载并删除全部数据（--keep-data 保留数据）
bk-uninstall       独立卸载脚本（面板代码坏了也能用）
```

服务管理：

```bash
systemctl status bkdashboard
systemctl restart bkdashboard
```

---

## 数据与升级

所有数据都在 `/opt/bkdashboard/data/`：

| 路径 | 内容 |
| --- | --- |
| `config.json` | 账号、端口、入口、地区规则、插件仓库地址 |
| `bkdashboard.db` | 事件、监控历史、设置 |
| `firewall.json` | 防火墙接管：放行端口、IP 黑名单、待确认状态 |
| `geoip/` | IP 归属地库（不随升级覆盖） |
| `modules/` | 插件（不随升级覆盖） |
| `backups/` | 更新前后的代码备份、地区规则快照 |
| `logs/` | 面板日志 |

升级只替换代码（`bkdashboard/`、`web/`、`install.sh`、`bk`、`systemd/`），`data/` 与 `modules/` 原样保留。

---

## 防火墙与端口可达性

端口通不通由三层决定，从外到内：

1. **云安全组 / 商家 NAT 白名单**——最外层，面板控制不了；控制台永远可救。
2. **系统防火墙**（ufw / firewalld / iptables）——面板不修改默认策略，只维护自己的 `BKFW` 链；你在系统里配的 allow 仍照常生效。
3. **面板接管**（可选）——在 `BKFW` 链内拒绝未放行端口；删掉跳转立即回到第 2 层。

安装器仍会放行面板端口与 SSH 端口；接管只是在此基础上收紧。

**为什么不翻默认策略**：2.0.10–2.0.21 反复把 `INPUT` 改成 DROP，规则写错或进程崩溃都会留下一个永久拒绝的状态，这就是「接管就失联」的根源。现在所有规则在自建链里，跳转一删就恢复；面板重启先 fail-open；接管还必须通过「新连接」验证。详见「使用 → 防火墙接管」。

面板自带的安全能力还有 **fail2ban 防 SSH 爆破**（安全 → fail2ban）：装好后启用 sshd jail，暴力破解会被自动封禁。

---

## 常见问题

**安装时提示「检测到已安装的其它面板」**
面板不会装在宝塔、1Panel 等面板之上。确认没有冲突后加 `--force` 重试。

**登录提示「连不上服务器」**
连接被拒绝或被丢弃。依次检查：面板服务是否在跑（`systemctl status bkdashboard`）、
端口是否监听（`ss -lntp`）、系统防火墙 / 云安全组是否放行该端口。

**登录提示「服务器返回了非 JSON 内容」/「网络错误」**
多半是**浏览器里存着旧的安全入口**。重装系统后入口是随机生成的，浏览器 cookie / localStorage 里那个已经失效，登录请求会打到不存在的路径，服务器返回纯 404。

解决：用 `bk status` 给出的完整地址，在**无痕窗口**打开；或者清掉该站点的 cookie 与 localStorage。新版前端会优先用地址栏里的入口，并在登录遇到非 JSON 响应时自动清掉缓存的旧入口。

**面板打不开**
1. `systemctl status bkdashboard` 看服务是否在跑
2. `bk status` 确认端口与入口
3. 云安全组是否放行该端口

**忘记密码**
SSH 登录服务器后执行 `bk passwd` 重置。

**地区限制把自己锁在外面**
SSH 执行 `bk geo clear`，会立即解除并取消自动回滚。

**防火墙接管后被挡在外面**
SSH 执行 `bk fw off`。它只删面板自己的 `BKFW` 链与跳转，系统默认策略和 ufw / firewalld 规则都不动。页面里没通过新连接验证的接管会在 30 秒内自动解除；面板重启也会自动解除。

不要再用 `iptables -P INPUT DROP` 手工接管——那条路径在 2.0.10 / 2.0.11 上都锁死过。历史版本留下的 `BKD_IN` 链会在面板启动和被接管时自动清理；如果检测到该旧链且 `INPUT` 停在 DROP，会自动恢复为 ACCEPT（仅在检测到旧链时）。

**面板装到一半坏了 / 卸载不干净**
用独立卸载脚本，它不依赖面板代码：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/uninstall.sh)
```
```bash
bash uninstall.sh --dry-run      # 先看会删什么
bash uninstall.sh --keep-data    # 保留数据
```

它会清掉服务、代码、`bk` 命令和面板自己的 `BKFW` 链；系统默认策略与 ufw / firewalld 规则不动。

**插件装不上**
插件包必须是 `<标识>.py`（可带 `ui/<标识>.html`），包内只允许 `.py .html .md .json .txt`，单个包不超过 5 MB；从仓库安装时条目必须带 sha256。

---

## English

BKDashboard is a lightweight Linux server panel built entirely on the Python standard library — no pip packages, no build step, ~30–45 MB RSS, targeting 1 vCPU / 200 MB RAM boxes. It covers monitoring, processes, files, cron, logs, SSH audit, firewall takeover, fail2ban, geo-based access control, a PTY terminal and a plugin manager.

The front-end uses a two-material design language (raised cards, inset wells), 270° open gauges on the overview, tabular numerals throughout, and system/light/dark theming.

The firewall never changes a default policy: rules live in the panel's own `BKFW` chain, the takeover is only confirmed by a **newly accepted TCP connection** from the operator, and every panel start removes the jump first (fail-open). `bk fw off` is the one-line rescue.

Install:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/install.sh)
```

---

## License

MIT
