#!/bin/sh
# deploy-fnos.sh — 把面板采集器装到飞牛 fnOS（Debian 12）。幂等，可重复跑。
#
# 为什么要装这一个文件：面板要知道 fnOS 的 CPU/内存/磁盘/温度/RAID，而
# fnOS 没有对外的原生 API，之前依赖的 glances 从来没装过（所以那半边一直
# DOWN）。现在改成"ssh 过去跑一条命令"，设备上只留这一个零依赖的脚本，
# 不装常驻服务、不开端口、重启不用谁拉起。
#
# 前提（两跳都是 ssh 密钥免密，见 docs/框架-面板即代码.md §3.6）：
#   ① 本机 → fnOS 免密（这个脚本用）：
#        ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_fnos -N ''
#        ssh-copy-id -i ~/.ssh/id_ed25519_fnos.pub <user>@<fnos>
#   ② 路由器 → fnOS 免密（naspanel.uc 用，密钥 /root/.ssh/id_ed25519_naspanel）：
#        在路由器上 ssh-keygen，把公钥追加进 fnOS 的 ~/.ssh/authorized_keys。
#        两条的 FNOS_SSH 目标填进路由器 /etc/panel-kit.conf。
#
# 用法：
#   FNOS=user@host sh collectors/deploy-fnos.sh          # 装/更新采集器
#   FNOS=user@host sh collectors/deploy-fnos.sh --check  # 只验不装
set -eu

FNOS="${FNOS:?用法: FNOS=user@host sh collectors/deploy-fnos.sh}"
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SRC="$HERE/fnos-collector.sh"
# 装在用户目录而不是 /usr/local/bin：fnOS 的普通账号没有 sudo（实测），
# /usr/local/bin 要 root。$HOME 可写，且 ssh 远端命令用绝对路径调用它，
# 不依赖 PATH。换设备/换用户时这个路径跟着 HOME 走，不用改代码。
# （路径直接写在下面的 ssh 命令里：\$HOME 要在远端登录后展开，不能先存变量）
SSH_OPTS="-o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new"

say() { printf '\033[1;36m==> %s\033[0m\n' "$*"; }
ok()  { printf '\033[1;32m  OK %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m  FAIL %s\033[0m\n' "$*" >&2; exit 1; }

[ -f "$SRC" ] || die "找不到采集器 $SRC"

say "1/3 免密可达（$FNOS）"
ssh $SSH_OPTS "$FNOS" 'echo ok' >/dev/null 2>&1 \
    || die "ssh 不通或不是免密：先按脚本头注配好密钥（BatchMode 下不会问密码）"
ok "ssh 免密 OK"

if [ "${1:-}" = "--check" ]; then
    say "2/3 采集器自检（不安装）"
    ssh $SSH_OPTS "$FNOS" "sh -s" < "$SRC" | head -3
    exit 0
fi

say "2/3 安装采集器 → ~/.local/bin（用户目录，不需 root）"
# 经 stdin 传输再原地落盘：不依赖 scp（某些精简系统没有），也不把路径拼进命令行。
# 远端用 \$HOME 在登录后展开，所以 DST 里的 \$ 要原样传过去（单引号）。
ssh $SSH_OPTS "$FNOS" 'mkdir -p "$HOME/.local/bin" && cat > "$HOME/.local/bin/fnos-collector.sh.tmp" && chmod 755 "$HOME/.local/bin/fnos-collector.sh.tmp" && mv "$HOME/.local/bin/fnos-collector.sh.tmp" "$HOME/.local/bin/fnos-collector.sh"' < "$SRC"
ok "已安装（755，原子替换，用户目录）"

say "3/3 验证：在 fnOS 上真跑一次"
OUT=$(ssh $SSH_OPTS "$FNOS" "sh \$HOME/.local/bin/fnos-collector.sh" 2>&1)
printf '%s\n' "$OUT" | grep -q '===END===' || die "采集器输出不完整：$(printf '%s' "$OUT" | head -c 200)"
# 只打印形状，不打印可能的敏感值（主机名等）
printf '%s\n' "$OUT" | awk '/^===/ {next} /^\{/ {print "  quicklook: " substr($0,1,60) "..."; next} {print "  segment: " substr($0,1,40) "..."}'
ok "采集器在 fnOS 上跑通，分段完整"
echo
echo "下一步：路由器 /etc/panel-kit.conf 的 FNOS_SSH 填 $FNOS，然后 router/deploy.sh 重推 CGI。"
echo "注意：naspanel.uc 用绝对路径 ~/.local/bin/fnos-collector.sh 调用（ssh 登录后 HOME 展开），"
echo "      所以路由器 ssh 用的用户必须和这里装采集器的用户是同一个。"
