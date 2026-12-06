#!/usr/bin/env bash
# patch-mirabox-screenoff.sh
#
# 让「亮度 0」真的关屏，而不是把背光压到最低。
#
# 为什么：面板上的「关屏」档发的是 set_brightness(0)，驱动把它算成
# LIG n=0 发给硬件——`LIG` 是**亮度**命令，0 在这一档语义是"最暗"，
# 不是"断电"。所以真机上看得到画面，只是暗了（用户 2026-11-15 的原话：
# 「关屏幕好像还是有内容展示，只是亮度变了」）。
#
# 协议里本来就有一条独立的关屏命令，驱动没实现它：
#
#   DIS  [68,73,83]  屏幕开（驱动有，叫 wakeScreen）
#   HAN  [72,65,78]  屏幕关（驱动没有）
#   STP  [83,84,80]  刷新/重新打开输入（屏幕切换之后要补一条）
#
# 出处：MiraBox StreamDock 协议逆向（applearon/libtransport-decomp，
# docs/PROTOCOL.md + src/packets.hpp；在 Stream Dock 293 上验证过）。
# 包里其余命令（CLE / LIG / LBT / LOG / BAT / CONNEC）与本地驱动逐字对得上，
# 所以 HAN 这一条的可信度不是猜的。
#
# 改法：把设备层 setBrightness() 换成分档——
#
#   亮度 <= 0   发 HAN 关屏 → 再发 STP 保住按键输入（否则关了就按不醒）
#   亮度 >  0   上一次是关屏就先发 DIS 唤醒 → 再发 LIG 定亮度
#
# 只在上一次确实是 0 的时候补 DIS，避免每次转旋钮都闪一下。
#
# 为什么改驱动而不是改面板：这一层的能力差异必须收在能力层，面板只该说
# "我要 0%"。改面板的话，每换一台设备（或换个驱动版本）语义都对不上。
#
# 用法：
#   ./patch-mirabox-screenoff.sh           # 打补丁（已打过会跳过）
#   ./patch-mirabox-screenoff.sh --check   # 只看状态
#   ./patch-mirabox-screenoff.sh --revert  # 还原
#
# 注意：改的是已安装的模块副本，Companion 升级驱动会覆盖 —— 升级后重跑。
# 与 patch-mirabox-refresh.sh 互不冲突（两个补丁改的是不同位置），先打哪个都行。
# 打完要重启 Companion。

set -euo pipefail

MOD_ID="mirabox-stream-dock"
SURF_DIR="$HOME/Library/Application Support/Companion/surfaces"
ACTION=apply

while [ $# -gt 0 ]; do
	case "$1" in
		--revert) ACTION=revert ;;
		--check) ACTION=check ;;
		-h|--help) sed -n '2,40p' "$0"; exit 0 ;;
		*) echo "未知参数: $1" >&2; exit 2 ;;
	esac
	shift
done

# 找已安装的最新版本目录（版本号按数字比较，1.10.0 要排在 1.9.0 之后）
TARGET="$(python3 - "$SURF_DIR" "$MOD_ID" <<'PY'
import os, sys, re
base, mod = sys.argv[1], sys.argv[2]
cands = []
if os.path.isdir(base):
    for d in os.listdir(base):
        if d.startswith(mod + "-"):
            ver = d[len(mod) + 1:]
            if re.fullmatch(r"\d+(\.\d+)*", ver):
                cands.append((tuple(int(x) for x in ver.split(".")), os.path.join(base, d)))
if cands:
    print(sorted(cands)[-1][1])
PY
)"

if [ -z "$TARGET" ] || [ ! -f "$TARGET/main.js" ]; then
	echo "找不到已安装的 $MOD_ID 模块（${SURF_DIR}）" >&2
	echo "先在 Companion 里启用这台设备，让它自动装一次驱动。" >&2
	exit 1
fi

MAIN="$TARGET/main.js"
STAMP="$(basename "$TARGET")"
BACKUP="$TARGET/main.js.before-screenoff"

MARK="__n4screen"
OLD='async setBrightness(o){const t=Math.max(Math.min(o,100),0),e=Math.pow(t/100,.75),n=Math.round(100*e);await this.sendCmdSimple([76,73,71,0,0,n])'
NEW='async setBrightness(o){const t=Math.max(Math.min(o,100),0),e=Math.pow(t/100,.75),n=Math.round(100*e);if(0>=t){this.__n4screen=!0,await this.sendCmdSimple([72,65,78]).catch(o=>{console.error("Sending screen off to Stream Dock failed "+o)}),await this.refresh().catch(()=>{});return}this.__n4screen&&(this.__n4screen=!1,await this.sendCmdSimple([68,73,83]).catch(o=>{console.error("Sending screen on to Stream Dock failed "+o)})),await this.sendCmdSimple([76,73,71,0,0,n])'

patched() { grep -q "$MARK" "$MAIN" 2>/dev/null; }

case "$ACTION" in
	check)
		echo "模块目录：$TARGET"
		if patched; then
			echo "状态：已打补丁（亮度 0 = 真关屏，含 ${MARK}）"
		else
			echo "状态：原始（亮度 0 只是最暗）"
		fi
		[ -f "$BACKUP" ] && echo "备份：$BACKUP" || echo "备份：无"
		exit 0
		;;

	revert)
		if [ ! -f "$BACKUP" ]; then
			echo "没有备份，无法还原：$BACKUP" >&2
			echo "（可以用 Companion 重装驱动来复原）" >&2
			exit 1
		fi
		cp "$BACKUP" "$MAIN"
		node --check "$MAIN"
		echo "已还原 $STAMP → 亮度 0 回到「最暗」（重启 Companion 生效）"
		exit 0
		;;
esac

# apply
if patched; then
	echo "已经是打过补丁的状态，跳过。目录：$TARGET"
	exit 0
fi

if [ "$(grep -c -F "$OLD" "$MAIN")" != "1" ]; then
	echo "替换点不唯一或不存在，中止。请确认驱动版本是否变了。" >&2
	echo "要找的片段：" >&2
	echo "  $OLD" >&2
	exit 1
fi

[ -f "$BACKUP" ] || cp "$MAIN" "$BACKUP"

python3 - "$MAIN" "$OLD" "$NEW" <<'PY'
import sys
path, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
s = open(path, encoding="utf8").read()
assert s.count(old) == 1
open(path, "w", encoding="utf8").write(s.replace(old, new))
print("已写入，长度 %d → %d" % (len(s), len(s) - len(old) + len(new)))
PY

node --check "$MAIN"
echo "语法 OK。备份：$BACKUP"
echo
echo "现在：亮度 0 → 发 HAN 关屏（补一条 STP 保住按键），亮度 >0 → 先 DIS 唤醒再定亮度。"
echo "重启 Companion 后生效：killall Companion && open -a Companion"
