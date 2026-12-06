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
| 安全 | fail2ban 防 SSH 爆破、地区访问限制、PTY 终端 |
| 系统 | 插件管理（上传 / 仓库安装 / 启停 / 删除）、设置（账号、会话、时区、更新） |
| 其它 | 随机安全入口、登录失败锁定、远端一键更新、面板自监控 |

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
# 面板不管理防火墙；端口可达性由系统防火墙 / 云安全组决定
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
| 安全 | fail2ban、地区限制、终端 |
| 系统 | 插件、设置 |

装了带页面的插件后，「扩展」分组会出现它们的入口。

### 常用操作

- **改端口 / 改入口 / 改密码**：终端执行 `bk` 进入菜单，或在面板「设置」里改
- **更新面板**：面板「设置 → 检查更新」，或终端 `bk update`。更新会替换全部代码 —— **包括 `bk` 脚本和 `bk` 菜单本身**（`bkdashboard/cli.py`）以及 Web 终端组件（xterm）—— 然后**重启面板服务**。影响：
  - 面板上的 Web 终端会话会被断开（更新前会提示有几个）
  - 登录会话失效，需要重新登录
  - 正在运行的 `bk` 菜单**不会被打断**，但它用的是更新前的代码，退出重新执行 `bk` 才生效
  - `data/` 与 `modules/` 不受影响
- **看日志**：终端 `bk logs`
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
| `geoip/` | IP 归属地库（不随升级覆盖） |
| `modules/` | 插件（不随升级覆盖） |
| `backups/` | 更新前后的代码备份、地区规则快照 |
| `logs/` | 面板日志 |

升级只替换代码（`bkdashboard/`、`web/`、`install.sh`、`bk`、`systemd/`），`data/` 与 `modules/` 原样保留。

---

## 防火墙与端口可达性

**面板不管理防火墙**（2.0.24 起彻底移除该组件，此前的接管/规则管理反复出过锁死问题）。端口通不通由两层决定：

1. **系统防火墙**（ufw / firewalld / iptables）——你自己装、自己配，面板不读不写；
2. **云安全组 / 商家 NAT 映射**——白名单请配在这里，控制台可救，永远锁不死。

面板自带的安全能力是 **fail2ban 防 SSH 爆破**（安全 → fail2ban）：装好后启用 sshd jail，暴力破解会被自动封禁。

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

**防火墙功能去哪了**
2.0.24 起**防火墙组件整体移除**：不读、不写、不开关任何系统防火墙。历史版本留下的 iptables/ufw 规则（含 BKD_IN 链）请自行清理，例如 `ufw --force disable`、`iptables -D INPUT -j BKD_IN`。要"没开的端口不通"，配云安全组/商家 NAT 白名单；要防 SSH 爆破，用面板的 fail2ban。

**面板装到一半坏了 / 卸载不干净**
用独立卸载脚本，它不依赖面板代码：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/uninstall.sh)
```
```bash
bash uninstall.sh --dry-run      # 先看会删什么
bash uninstall.sh --keep-data    # 保留数据
```

它会清掉服务、代码、`bk` 命令；不碰系统防火墙。

**插件装不上**
插件包必须是 `<标识>.py`（可带 `ui/<标识>.html`），包内只允许 `.py .html .md .json .txt`，单个包不超过 5 MB；从仓库安装时条目必须带 sha256。

---

## English

BKDashboard is a lightweight Linux server panel built entirely on the Python standard library — no pip packages, no build step, ~30–45 MB RSS, targeting 1 vCPU / 200 MB RAM boxes. It covers monitoring, processes, files, cron, logs, SSH audit, fail2ban, geo-based access control, a PTY terminal and a plugin manager.

Install:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/install.sh)
```

---

## License

MIT
