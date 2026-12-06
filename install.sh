#!/usr/bin/env bash
# BKDashboard installer. Idempotent: re-running upgrades code, keeps data/ intact.
set -euo pipefail

HOME_DIR="${BKDASHBOARD_HOME:-/opt/bkdashboard}"
SERVICE=bkdashboard
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
PKG_URL="${BKDASHBOARD_PKG_URL:-https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/dist/bkdashboard.tar.gz}"
PKG_MIRROR="${BKDASHBOARD_PKG_MIRROR:-https://cdn.jsdelivr.net/gh/QsSama-W/BKDashboard@main/dist/bkdashboard.tar.gz}"

C_OK=$'\033[32m'; C_ERR=$'\033[31m'; C_WARN=$'\033[33m'; C_DIM=$'\033[2m'; C_0=$'\033[0m'
info() { echo "${C_OK}[*]${C_0} $*"; }
warn() { echo "${C_WARN}[!]${C_0} $*"; }
err()  { echo "${C_ERR}[x]${C_0} $*" >&2; }
die()  { err "$*"; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请以 root 运行（sudo bash install.sh）"

# ---------------- OS ----------------
OS=unknown; PM=""
if [ -f /etc/os-release ]; then
  . /etc/os-release
  OS_ID="${ID:-}"; OS_LIKE="${ID_LIKE:-}"
else
  OS_ID=""; OS_LIKE=""
fi
case "$OS_ID$OS_LIKE" in
  *debian*|*ubuntu*|*kali*|*raspbian*) OS=debian ;;
  *alpine*) OS=alpine ;;
  *centos*|*rhel*|*fedora*|*rocky*|*alma*|*ol*) OS=redhat ;;
  *suse*|*opensuse*) OS=suse ;;
  *) [ -f /etc/debian_version ] && OS=debian || true ;;
esac
for c in apt-get apk dnf yum zypper; do command -v "$c" >/dev/null 2>&1 && { PM="$c"; break; }; done
[ "$OS" = unknown ] && warn "未识别的系统，将按现有环境继续（$PM）"

pkg_install() {
  case "$PM" in
    apt-get) DEBIAN_FRONTEND=noninteractive apt-get install -y -q "$@" ;;
    apk) apk add --no-cache "$@" ;;
    dnf) dnf install -y -q "$@" ;;
    yum) yum install -y -q "$@" ;;
    zypper) zypper --non-interactive install -y "$@" ;;
    *) return 1 ;;
  esac
}

# ---------------- python ----------------
py_ok() { [ -n "${1:-}" ] && "$1" -c 'import sys;sys.exit(0 if sys.version_info>=(3,8) else 1)' 2>/dev/null; }
PY=""
for c in python3 python3.12 python3.11 python3.10 python3.9 python3.8; do
  if command -v "$c" >/dev/null 2>&1 && py_ok "$(command -v "$c")"; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then
  info "未找到 Python 3.8+，尝试发行版包"
  pkg_install python3 >/dev/null 2>&1 || true
  for c in python3 python3.8; do
    if command -v "$c" >/dev/null 2>&1 && py_ok "$(command -v "$c")"; then
      PY="$(command -v "$c")"; break
    fi
  done
fi

# Fallback: a self-contained Python (Miniconda, never compiled). Opt-in only,
# and the mirror is picked by measured latency - domestic is not assumed.
bootstrap_python() {
  local file arch
  arch="$(uname -m)"
  case "$arch" in
    x86_64|amd64)  file="Miniconda3-py38_23.11.0-2-Linux-x86_64.sh" ;;
    aarch64|arm64) file="Miniconda3-py38_23.11.0-2-Linux-aarch64.sh" ;;
    *) err "未适配的架构 $arch，无法安装独立 Python"; return 1 ;;
  esac
  local cands="
https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda
https://mirrors.ustc.edu.cn/anaconda/miniconda
https://mirrors.huaweicloud.com/anaconda/miniconda
https://repo.anaconda.com/miniconda
"
  local best="" rows="" b out
  if command -v curl >/dev/null 2>&1; then
    for b in $cands; do
      out="$(curl -s -o /dev/null -r 0-0 -w '%{http_code} %{time_total}' --connect-timeout 5 --max-time 12 "$b/$file" 2>/dev/null)" || out="000 999"
      case "$out" in
        200*|206*) rows="$rows
${out#* } $b/$file" ;;
      esac
    done
    best="$(printf '%s\n' "$rows" | sed '/^$/d' | sort -n | head -n1 | cut -d' ' -f2-)"
  else
    for b in $cands; do
      if wget -q --spider -T 8 -t 1 "$b/$file" 2>/dev/null; then best="$b/$file"; break; fi
    done
  fi
  [ -n "$best" ] || { err "独立 Python 的所有镜像都不可达"; return 1; }
  info "独立 Python 镜像（按延迟自动选择）：$best"
  local inst="$HOME_DIR/.miniconda-bootstrap.sh" dest="$HOME_DIR/py"
  mkdir -p "$HOME_DIR"
  if command -v curl >/dev/null 2>&1; then
    curl -fSL --connect-timeout 8 -m 600 "$best" -o "$inst" || { rm -f "$inst"; return 1; }
  else
    wget -q -T 15 -O "$inst" "$best" || { rm -f "$inst"; return 1; }
  fi
  bash "$inst" -b -p "$dest" >/dev/null 2>&1 || { rm -f "$inst"; err "Miniconda 安装失败"; return 1; }
  rm -f "$inst"
  [ -x "$dest/bin/python3" ] || { err "独立 Python 不完整"; return 1; }
  py_ok "$dest/bin/python3" || { err "独立 Python 版本异常"; return 1; }
  BOOTSTRAP_PY="$dest/bin/python3"
  return 0
}

if [ -z "$PY" ]; then
  warn "系统里没有可用的 Python 3.8+（发行版包也装不上）"
  BOOTSTRAP_PY=""; ANSWER=""
  if [ -t 0 ]; then
    printf '是否安装独立 Python 3.8（Miniconda，免编译，约 80MB，装到 %s/py）？[y/N] ' "$HOME_DIR"
    read -r ANSWER || ANSWER=""
    case "$ANSWER" in y|Y|yes|YES) ANSWER=y ;; *) ANSWER="" ;; esac
  elif [ "${BKDASHBOARD_BOOTSTRAP_PY:-}" = "1" ]; then
    ANSWER=y
    info "非交互模式（BKDASHBOARD_BOOTSTRAP_PY=1）：自动安装独立 Python"
  fi
  if [ "$ANSWER" = "y" ]; then
    bootstrap_python || die "独立 Python 安装失败，请手动安装 python3 (>=3.8) 后重试"
    PY="$BOOTSTRAP_PY"
  else
    die "未安装 Python。手动安装 python3 (>=3.8) 后重试；或重新运行并在提示时选择 y（非交互加 BKDASHBOARD_BOOTSTRAP_PY=1）"
  fi
fi
info "Python: $PY ($($PY -V 2>&1))"

# ---------------- hardware ----------------
# Order of the preflight: root -> python -> hardware -> (after staging) panel conflict.
# Hard limits only catch machines that cannot run the panel at all; everything
# else is a warning, and --force (or BKDASHBOARD_SKIP_CHECK=1) skips the lot.
FORCE=0
NO_DETECT=0
for a in "$@"; do [ "$a" = "--force" ] && FORCE=1; done
for a in "$@"; do [ "$a" = "--no-detect" ] && NO_DETECT=1; done
[ "${BKDASHBOARD_SKIP_CHECK:-0}" = "1" ] && FORCE=1

if [ "$FORCE" = 0 ]; then
  # disk: code ~2 MB, optional IP databases 48 MB, backups and the SQLite file grow
  CHECK_DIR="$HOME_DIR"
  while [ ! -d "$CHECK_DIR" ] && [ "$CHECK_DIR" != "/" ]; do CHECK_DIR="$(dirname "$CHECK_DIR")"; done
  AVAIL_KB="$(df -Pk "$CHECK_DIR" 2>/dev/null | awk 'NR==2{print $4}')"
  if [ -n "$AVAIL_KB" ]; then
    AVAIL_MB=$((AVAIL_KB / 1024))
    if [ "$AVAIL_MB" -lt 600 ]; then
      die "磁盘可用空间仅 ${AVAIL_MB} MB，至少需要 600 MB（代码 + IP 归属地库 + 备份 + 日志）。可用 --force 跳过检查"
    elif [ "$AVAIL_MB" -lt 1024 ]; then
      warn "磁盘可用空间 ${AVAIL_MB} MB，偏低；日志与备份会持续占用空间"
    fi
    info "磁盘可用：${AVAIL_MB} MB（$CHECK_DIR）"
  fi

  MEM_MB=""
  if [ -r /proc/meminfo ]; then
    MEM_MB="$(awk '/^MemTotal:/{print int($2/1024)}' /proc/meminfo 2>/dev/null || true)"
  fi
  if [ -n "$MEM_MB" ]; then
    if [ "$MEM_MB" -lt 100 ]; then
      die "内存仅 ${MEM_MB} MB，至少需要 100 MB（面板常驻约 30–45 MB）。可用 --force 跳过检查"
    elif [ "$MEM_MB" -lt 256 ]; then
      warn "内存 ${MEM_MB} MB，偏低；终端与 sing-box 等功能会吃紧"
    fi
    info "内存：${MEM_MB} MB"
  fi

  CPU="$(nproc 2>/dev/null || grep -c '^processor' /proc/cpuinfo 2>/dev/null || echo 1)"
  if [ "${CPU:-1}" -lt 1 ]; then
    warn "无法识别 CPU 核数，继续安装"
  elif [ "$CPU" -eq 1 ]; then
    info "CPU：1 核（面板可正常运行，终端与安装任务会慢一些）"
  else
    info "CPU：${CPU} 核"
  fi
fi

info "检查基础组件"
MISSING=""
for c in tar; do command -v "$c" >/dev/null 2>&1 || MISSING="$MISSING $c"; done
if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then MISSING="$MISSING curl"; fi
if [ -n "$MISSING" ]; then pkg_install $MISSING || warn "部分组件安装失败：$MISSING"; fi

# ---------------- stage code ----------------
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
if [ -n "$SRC_DIR" ] && [ -f "$SRC_DIR/bkdashboard/main.py" ]; then
  info "从本地目录安装：$SRC_DIR"
  cp -a "$SRC_DIR/." "$STAGE/"
else
  info "下载安装包"
  URLS="$PKG_URL $PKG_MIRROR"
  OK=0
  for u in $URLS; do
    if command -v curl >/dev/null 2>&1; then
      curl -fsSL --connect-timeout 8 -m 120 "$u" -o "$STAGE/pkg.tar.gz" && OK=1
    else
      wget -q -T 15 -O "$STAGE/pkg.tar.gz" "$u" && OK=1
    fi
    [ "$OK" = 1 ] && break
    warn "镜像不可用：$u"
  done
  [ "$OK" = 1 ] || die "安装包下载失败，可手动下载后 BKDASHBOARD_HOME=... bash install.sh"
  tar -xzf "$STAGE/pkg.tar.gz" -C "$STAGE"
  # packages may wrap content in a single dir
  if [ ! -f "$STAGE/bkdashboard/main.py" ]; then
    SUB="$(find "$STAGE" -maxdepth 1 -type d ! -path "$STAGE" | head -n1)"
    [ -n "$SUB" ] && cp -a "$SUB/." "$STAGE/"
  fi
fi
[ -f "$STAGE/bkdashboard/main.py" ] || die "安装包结构异常（缺少 bkdashboard/main.py）"

# ---------------- panel conflict ----------------
# Refuse to install on top of another hosting panel: they fight over ports,
# users and system services. --force (or BKDASHBOARD_SKIP_CHECK=1) overrides.
if [ "$FORCE" = 0 ]; then
  CONFLICT="$("$PY" - "$STAGE" <<'GUARD' 2>/dev/null || true
import sys
sys.path.insert(0, sys.argv[1])
try:
    from bkdashboard import guard
    hits = guard.find()
except Exception:
    print("")
    sys.exit(0)
print("; ".join("%s（%s）" % (h["name"], "、".join(h["reasons"])) for h in hits))
GUARD
)"
  if [ -n "$CONFLICT" ]; then
    err "检测到已安装的其它面板："
    echo "$CONFLICT" | tr ';' '\n' | sed 's/^ */  - /' >&2
    die "为避免端口、用户与系统服务冲突，不会安装在它们之上。确认无冲突可加 --force 重试"
  fi
  info "面板冲突检测：未发现其它面板"
fi

mkdir -p "$HOME_DIR/data" "$HOME_DIR/modules"
if [ -d "$HOME_DIR/bkdashboard" ] && [ ! -f "$STAGE/.keep_data" ]; then
  BAK="$HOME_DIR/data/backups/code-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$BAK"
  for item in bkdashboard web VERSION bk install.sh uninstall.sh systemd; do
    [ -e "$HOME_DIR/$item" ] && cp -a "$HOME_DIR/$item" "$BAK/" 2>/dev/null || true
  done
  info "旧版本代码已备份：$BAK"
fi
for item in bkdashboard web VERSION bk install.sh uninstall.sh systemd; do
  rm -rf "$HOME_DIR/$item"
done
for item in bkdashboard web VERSION bk install.sh uninstall.sh systemd; do
  [ -e "$STAGE/$item" ] && cp -a "$STAGE/$item" "$HOME_DIR/" 2>/dev/null || true
done
mkdir -p "$HOME_DIR/modules" "$HOME_DIR/web/vendor"
chmod 755 "$HOME_DIR/bk" "$HOME_DIR/install.sh"
chmod 700 "$HOME_DIR/data"
chmod -R go-w "$HOME_DIR/bkdashboard" "$HOME_DIR/web" "$HOME_DIR/systemd" 2>/dev/null || true
find "$HOME_DIR/bkdashboard" -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null || true

# ---------------- init ----------------
info "初始化配置"
# The password lives only in this shell variable: it is passed to init and
# printed at the very end, never written to disk.
PASS="$("$PY" -c 'import secrets,string
al = string.ascii_letters + string.digits + "#@!%&*+-="
print("".join(secrets.choice(al) for _ in range(14)))')"
if [ "$#" -gt 0 ]; then
  "$PY" "$HOME_DIR/bkdashboard/main.py" init --password "$PASS" "$@"
else
  "$PY" "$HOME_DIR/bkdashboard/main.py" init --password "$PASS"
fi

PORT="$("$PY" - <<EOF
import json
print(json.load(open("$HOME_DIR/data/config.json"))["port"])
EOF
)"
ENTRY="$("$PY" - <<EOF
import json
print(json.load(open("$HOME_DIR/data/config.json"))["entry"])
EOF
)"

# ---------------- public address ----------------
if [ "${BKDASHBOARD_NO_DETECT:-0}" = "1" ] || [ "$NO_DETECT" = "1" ]; then
  info "跳过公网地址探测（之后可用 bk url <公网IP或域名> 设置）"
else
  info "探测公网地址（只发一个 GET，不含本机数据；加 --no-detect 可跳过）"
  DETECT="$("$PY" "$HOME_DIR/bkdashboard/main.py" detect-public 2>/dev/null || true)"
  echo "    ${DETECT:-未探测到}"
  if [ -z "$DETECT" ] || echo "$DETECT" | grep -q "public_host=-"; then
    warn "未能探测到公网 IPv4，之后请用 bk url <公网IP或域名> 设置"
  fi
fi

# ---------------- service ----------------
info "安装服务"
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  cat > "/etc/systemd/system/$SERVICE.service" <<EOF
[Unit]
Description=BKDashboard lightweight server panel
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$HOME_DIR
Environment=BKDASHBOARD_HOME=$HOME_DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$PY $HOME_DIR/bkdashboard/main.py serve
Restart=always
RestartSec=3
TimeoutStopSec=15
LimitNOFILE=8192
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable "$SERVICE" >/dev/null 2>&1 || true
  systemctl restart "$SERVICE"
elif command -v rc-update >/dev/null 2>&1; then
  cat > "/etc/init.d/$SERVICE" <<EOF
#!/sbin/openrc-run
name="bkdashboard"
command="$PY"
command_args="$HOME_DIR/bkdashboard/main.py serve"
command_background=true
pidfile="/run/$SERVICE.pid"
export BKDASHBOARD_HOME="$HOME_DIR"
depend() { need net; }
EOF
  chmod 755 "/etc/init.d/$SERVICE"
  rc-update add "$SERVICE" default >/dev/null 2>&1 || true
  rc-service "$SERVICE" restart || rc-service "$SERVICE" start
else
  warn "未找到 systemd/openrc，请手动运行： $PY $HOME_DIR/bkdashboard/main.py serve"
fi

# ---------------- cli ----------------
if [ -n "${BOOTSTRAP_PY:-}" ]; then
  {
    echo '#!/usr/bin/env bash'
    echo 'HOME_DIR="${BKDASHBOARD_HOME:-/opt/bkdashboard}"'
    echo 'export PATH="$HOME_DIR/py/bin:$PATH"'
    echo 'exec "$HOME_DIR/bk" "$@"'
  } > /usr/local/bin/bk
  chmod 755 /usr/local/bin/bk
else
  ln -sf "$HOME_DIR/bk" /usr/local/bin/bk
  chmod 755 /usr/local/bin/bk 2>/dev/null || true
fi
chmod 755 "$HOME_DIR/uninstall.sh" 2>/dev/null || true
ln -sf "$HOME_DIR/uninstall.sh" /usr/local/bin/bk-uninstall 2>/dev/null || true

# health check
sleep 1
if command -v curl >/dev/null 2>&1; then
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:$PORT/$ENTRY/api/health" || echo 000)"
  if [ "$CODE" = "200" ]; then info "健康检查通过"; else warn "健康检查返回 $CODE，请查看 journalctl -u $SERVICE -n 50"; fi
fi

# ---------------- final summary ----------------
# Everything else is done, so the password lands on the last lines of the
# screen instead of scrolling away behind the service output.
# The password only exists in $PASS, so if this last step fails it is gone.
# Do not abort the whole install for it: say what to do instead.
if ! "$PY" "$HOME_DIR/bkdashboard/main.py" banner --password "$PASS"; then
  warn "显示登录信息这一步失败了，密码没有打印出来（服务本身已经装好）"
  warn "请执行： bk passwd   重置登录密码"
fi

echo
echo "${C_DIM}服务：${C_0}systemctl {status|restart|stop} $SERVICE   ${C_DIM}菜单：${C_0}bk   ${C_DIM}日志：${C_0}bk logs"
echo "${C_DIM}提示：密码只在安装时显示一次；忘记可在终端执行 bk passwd${C_0}"
