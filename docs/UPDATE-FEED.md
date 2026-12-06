# 配置远程更新仓库

面板的「检查更新 / 一键更新」靠一个 **manifest.json（更新源）** + 一个 **tar.gz 安装包** 工作。
本文说明怎么搭、怎么改、怎么排错。

---

## 1. 原理

```
面板  ──GET──▶  manifest.json          （只读元数据：版本号、下载地址、sha256）
面板  ──GET──▶  bkdashboard-<ver>.tar.gz   （真正要装的代码包）
```

更新流程（`bkdashboard/updater.py`）：

1. 拉取 manifest.json，解析出 `version` / `url` / `sha256`。
2. 版本号按数字分段比较，`latest > current` 才认为有更新。
3. 下载安装包到 `data/tmp/bkdashboard-update.tar.gz`，**校验 sha256**，不匹配直接失败。
4. 解压到 `data/tmp/staging-<时间戳>`，校验包内必须含 `bkdashboard/` 目录。
5. 把现有 `bkdashboard/ web/ docs/ VERSION install.sh bk systemd/` **移动**到
   `data/backups/upd-<时间戳>/`（原子替换，出错自动回滚）。
6. 把新代码复制进去，`data/`（配置、数据库、日志）和 `modules/` **永不覆盖**。
7. 重启服务。

所以更新不会丢数据；万一中途失败，会自动把旧代码搬回来。

---

## 2. manifest.json 字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `version` | 是 | 版本号，如 `1.2.1`。比较时取数字分段（`1.10.0 > 1.9.9`） |
| `url` | 是 | 安装包完整地址，必须能被面板所在服务器直接 GET 到 |
| `sha256` | 是 | 安装包 sha256（64 位十六进制），下载后强制校验 |
| `size` | 否 | 字节数，仅用于展示 |
| `date` | 否 | ISO8601 时间，仅展示 |
| `notes` | 否 | 更新说明，会显示在「检查更新」结果里 |

示例：

```json
{
  "version": "1.3.1",
  "date": "2026-12-05T08:52:47Z",
  "url": "https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/dist/bkdashboard-1.3.1.tar.gz",
  "sha256": "c2ea2d14a9a320b49521ba7a50e3fa2ed97c0fb3aef5dfbe1364dd6939485e34",
  "size": 186978,
  "notes": "fix: persist the region rollback countdown so bk geo clear also cancels it"
}
```

> `scripts/build.py` 会自动生成这份文件（连同 `dist/bkdashboard-<ver>.tar.gz` 和
> `dist/bkdashboard.tar.gz` 别名），不用手写。

---

## 3. 发布一个新版本

```bash
# 1) 改代码，确认版本号（VERSION 与 bkdashboard/__init__.py 的 __version__ 保持一致）
printf '1.3.2\n' > VERSION

# 2) 构建（自动把 index.html 的 ?v= 缓存参数同步成新版本号）
python scripts/build.py "本次更新说明"

# 3) 产出
#    dist/bkdashboard-1.3.2.tar.gz
#    dist/bkdashboard.tar.gz            （install.sh 一键安装用的固定别名）
#    dist/manifest.json
```

构建脚本会做两件保护：

- 打包前把仓库里所有文本文件统一成 **LF**（Windows 上写出来的 CRLF 会让
  `bk` 的 shebang 变成 `env: 'bash\r': No such file or directory`）；
- 打包后校验 `bk` / `install.sh` 的 shebang 不含 CR，否则直接拒绝出包。

**把 `dist/` 里的三样东西放到你的更新源即可。**

---

## 4. 把更新源指给面板

三种方式，优先级从高到低：

### 4.1 命令行临时指定（只影响这一次）

```bash
bk update --feed https://example.com/bkdashboard/manifest.json
```

### 4.2 面板界面

「设置 → 版本 → 检查更新」用的是配置文件里的源；要换源见下条。

### 4.3 写进配置（永久生效）

配置文件：`/opt/bkdashboard/data/config.json`

```json
{
  "update": {
    "feed": "https://example.com/bkdashboard/manifest.json"
  }
}
```

改完不用重启，下次「检查更新」立即生效。默认值在 `bkdashboard/conf.py`：

```python
"update": {
    "feed": "https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/dist/manifest.json",
},
```

---

## 5. 更新源放在哪

| 方案 | 地址形态 | 说明 |
|---|---|---|
| GitHub Raw | `https://raw.githubusercontent.com/<user>/<repo>/<branch>/manifest.json` | 最省事；国内服务器可能拉不动，需要配合镜像 |
| jsDelivr 镜像 | `https://cdn.jsdelivr.net/gh/<user>/<repo>@<branch>/manifest.json` | 国内可达性好；注意 jsDelivr 有缓存，更新后可能延迟几分钟 |
| 自建 HTTP/Nginx | `https://your-domain/bkdashboard/manifest.json` | 完全可控，推荐生产使用 |
| 内网文件服务 | `http://10.x.x.x/bkdashboard/manifest.json` | 纯内网环境；注意面板会拒绝非 http(s) 之外的方式 |

**注意事项**

- 必须是 **http/https**，服务器端能直接 GET（面板不做代理、不带 Cookie）。
- 安装包和 manifest 建议放同一目录，路径相对稳定。
- 服务器若在墙内，优先用 jsDelivr 或自建；GitHub Raw 可能超时（`check` 的超时是 12 秒）。
- 面板下载上限 64 MB；manifest 上限 512 KB。
- 面板请求时会带 `User-Agent: bkdashboard/<当前版本>`，方便在 CDN 侧做统计。

---

## 6. 排错

| 现象 | 原因 / 处理 |
|---|---|
| `未配置更新源` | `data/config.json` 里 `update.feed` 为空 |
| `无法访问更新源：<错误>` | 网络不通 / DNS / 证书问题。先在服务器上 `curl -sI <feed>` 验证 |
| `sha256 校验失败` | manifest 里的 sha256 与实际包不符，重新构建并重新上传三样文件 |
| `安装包结构不正确：缺少 bkdashboard/ 目录` | 打包方式不对，必须用 `scripts/build.py` 产出的包 |
| 提示 `已是最新版本` | manifest 的 `version` 不大于本地版本；确认版本号写对 |
| 更新后 `bk` 报 `env: 'bash\r'` | 包里脚本是 CRLF；用新版 `scripts/build.py` 重新构建 |

日志在 `/opt/bkdashboard/data/logs/error.log`；每次更新前的自动备份在
`/opt/bkdashboard/data/backups/upd-<时间戳>/`，需要回退时把里面的目录覆盖回去即可。

---

## 7. 版本目录约定

项目在 `D://AI-Build//BKDashboard//` 下按版本号分文件夹：

```
BKDashboard/
├── README.md         ← 总说明
├── docs/             ← 本文档与开发文档（跨版本共用）
├── V1.3.1/           ← 当前版本源码 + dist/
└── V1.3.2/           ← 下一个版本（复制上一版目录后改版本号）
```

发新版本时在新目录里改 `VERSION` 与 `bkdashboard/__init__.py`，再执行 `python scripts/build.py`；
文档留在 `BKDashboard/` 根目录，不要复制进每个版本目录。

---

## 8. 完整自检清单

```bash
# 服务器侧
curl -sI https://你的源/manifest.json          # 200
curl -s  https://你的源/manifest.json | python3 -m json.tool
curl -s  https://你的源/bkdashboard-1.3.1.tar.gz | sha256sum   # 与 manifest 一致

# 面板侧
bk update --feed https://你的源/manifest.json   # 能看到「当前版本 / 远端」
```

三项都对，就可以放心用界面上的「检查更新 → 更新」。
