#!/usr/bin/env bash
# BKDashboard standalone remover.
#
# Works on its own: no panel code needed, so it can clean up a broken or
# half-installed panel. Removes the service, the code, the data, the bk
# command, and the panel's own firewall chain (BKFW). System firewall policies,
# ufw/firewalld rules and the system's own chains are never touched, so this
# can only open access, never close it.
#
#   bash <(curl -fsSL https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/uninstall.sh)
#   bash uninstall.sh --keep-data     # keep config, IP database, plugins, history
#   bash uninstall.sh --yes           # no prompt
#   bash uninstall.sh --dry-run       # only show what would be removed
set -uo pipefail

HOME_DIR="${BKDASHBOARD_HOME:-/opt/bkdashboard}"
LEGACY_HOME="/opt/bkpanel"
KEEP_DATA=0
ASSUME_YES=0
DRY=0
for a in "$@"; do
  case "$a" in
    --keep-data) KEEP_DATA=1 ;;
    --yes|-y)    ASSUME_YES=1 ;;
    --dry-run)   DRY=1 ;;
    -h|--help)
      sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
  esac
done

C_OK=$'\033[32m'; C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_0=$'\033[0m'
info() { echo "${C_OK}[*]${C_0} $*"; }
warn() { echo "${C_WARN}[!]${C_0} $*"; }
err()  { echo "${C_ERR}[x]${C_0} $*" >&2; }

[ "$(id -u)" -eq 0 ] || { err "请以 root 运行： sudo bash uninstall.sh"; exit 1; }

echo
echo "=============================================================="
echo " BKDashboard 卸载 / 清理"
echo "--------------------------------------------------------------"
echo " 安装目录 : $HOME_DIR  (旧版：$LEGACY_HOME)"
if [ "$KEEP_DATA" = 1 ]; then
  echo " 数据     : 保留（账号、规则、IP 库、插件、历史记录）"
else
  echo " 数据     : ${C_WARN}全部删除，不可恢复${C_0}"
fi
echo " 会删除   : 面板服务、代码、bk 命令"
echo " 防火墙   : 只删面板自己的 BKFW 链与挂载，不动系统默认策略"
echo "=============================================================="
echo

if [ "$DRY" = 1 ]; then
  info "以下内容会被删除（dry-run，未做任何改动）："
  for u in bkdashboard bkpanel; do
    systemctl is-active "$u" >/dev/null 2>&1 && echo "  服务      $u（运行中）"
    [ -f "/etc/systemd/system/$u.service" ] && echo "  unit      /etc/systemd/system/$u.service"
  done
  [ -e /usr/local/bin/bk ] && echo "  命令      /usr/local/bin/bk"
  if command -v iptables >/dev/null 2>&1; then
    iptables -S INPUT 2>/dev/null | grep -q -- "-j BKFW" && echo "  防火墙    本面板的 BKFW 规则链"
  fi
  for d in "$HOME_DIR" "$LEGACY_HOME"; do
    [ -d "$d" ] && echo "  目录      $d $(du -sh "$d" 2>/dev/null | cut -f1)"
  done
  echo
  info "去掉 --dry-run 才会真正执行"
  exit 0
fi

if [ "$ASSUME_YES" != 1 ]; then
  printf "输入 yes 继续: "
  read -r ans
  [ "$ans" = "yes" ] || { echo "已取消"; exit 0; }
fi

# ---------------- service ----------------
info "停止并移除服务"
for u in bkdashboard bkpanel; do
  systemctl stop "$u" 2>/dev/null || true
  systemctl disable "$u" 2>/dev/null || true
done
for u in bkdashboard bkpanel; do
  rm -f "/etc/systemd/system/$u.service"
done
systemctl daemon-reload 2>/dev/null || true
rm -f /usr/local/bin/bk

# ---------------- panel firewall chain ----------------
# Removing the jump first puts traffic back on the system rules; the chain is
# deleted afterwards. Default policies are deliberately left alone.
for bin in iptables ip6tables; do
  command -v "$bin" >/dev/null 2>&1 || continue
  while "$bin" -D INPUT -j BKFW 2>/dev/null; do :; done
  "$bin" -F BKFW 2>/dev/null || true
  "$bin" -X BKFW 2>/dev/null || true
  # leftovers from versions up to 2.0.21
  while "$bin" -D INPUT -j BKD_IN 2>/dev/null; do :; done
  "$bin" -F BKD_IN 2>/dev/null || true
  "$bin" -X BKD_IN 2>/dev/null || true
done
info "已清理面板防火墙规则链（系统策略未改动）"

# ---------------- files ----------------
if [ "$KEEP_DATA" = 1 ]; then
  info "移除代码，保留数据"
  for d in "$HOME_DIR" "$LEGACY_HOME"; do
    [ -d "$d" ] || continue
    for item in bkdashboard bkpanel web systemd docs install.sh uninstall.sh bk VERSION; do
      rm -rf "$d/$item"
    done
  done
else
  info "删除安装目录与全部数据"
  rm -rf "$HOME_DIR" "$LEGACY_HOME"
fi
rm -rf /tmp/bkstage /tmp/bkup 2>/dev/null || true

echo
info "清理完成"
if [ "$KEEP_DATA" = 1 ]; then
  echo "  数据仍在 $HOME_DIR/data ，确认不需要后： rm -rf $HOME_DIR"
fi
echo "  如需重装："
echo "    bash <(curl -fsSL https://raw.githubusercontent.com/QsSama-W/BKDashboard/main/install.sh)"
echo
