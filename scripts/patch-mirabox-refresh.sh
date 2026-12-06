#!/usr/bin/env bash
# patch-mirabox-refresh.sh
#
# 把 Mirabox Stream Dock 驱动的「每张图发一次 STP 刷新」改成「攒一批、只发一次」。
#
# 为什么：驱动 setKeyImage() 结尾是 await this.refresh()，而 Companion 是逐格下发
# （drawControls 每次只带一个 controlId，并发上限 3）。所以翻一页 = 14 次 STP 提交，
# 真机上看到的是从左到右"扫"过去，不是一帧换完。协议本身支持整帧提交：
# STP 之前的所有 BAT 图像更新会在同一帧上屏。
#
# 改法：把 setKeyImage 尾部的 await this.refresh() 换成延迟 60ms 的合并刷新。
# 一页 14 格的图仍然逐张发，但只在最后发一次 STP。
#
# 实测（2026-10-29，N4 / Companion 5.1.1 / 驱动 1.3.0）：
#   改前 翻页 = 14 次 STP
#   改后 翻页 = 1 次 STP（日志 "STP after 14 images"）
#   代价 整页上屏固定晚 60ms
#
# 用法：
#   ./patch-mirabox-refresh.sh              # 打补丁（已打过会跳过）
#   ./patch-mirabox-refresh.sh --delay 80   # 改合并窗口（默认 60ms）
#   ./patch-mirabox-refresh.sh --revert     # 还原
#   ./patch-mirabox-refresh.sh --check      # 只看状态，不动手
#   ./patch-mirabox-refresh.sh --trace on   # 打开合并计数日志 /tmp/n4-stp.log
#   ./patch-mirabox-refresh.sh --trace off  # 关掉
#
# 注意：改的是已安装的模块副本，Companion 升级驱动会被覆盖 —— 升级后重跑本脚本。
# 补丁前后都要重启 Companion 才生效。

set -euo pipefail

MOD_ID="mirabox-stream-dock"
SURF_DIR="$HOME/Library/Application Support/Companion/surfaces"
DELAY=60
ACTION=apply
TRACE=""

while [ $# -gt 0 ]; do
	case "$1" in
		--revert) ACTION=revert ;;
		--check) ACTION=check ;;
		--delay) DELAY="$2"; shift ;;
		--trace) ACTION=trace; TRACE="$2"; shift ;;
		-h|--help) sed -n '2,30p' "$0"; exit 0 ;;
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
BACKUP="$TARGET/main.js.orig"

MARK="__n4flush"
OLD_CALL=",await this.refresh()}"
NEW_CALL=",this.__n4flush()}async __n4flush(){this.__n4n=(this.__n4n||0)+1,clearTimeout(this.__n4t),this.__n4t=setTimeout(()=>{const n=this.__n4n||0;this.__n4n=0,this.__trace(n),this.refresh().catch(()=>{})},__DELAY__)}__TRACE_METHOD__"

patched() { grep -q "$MARK" "$MAIN" 2>/dev/null; }

case "$ACTION" in
	trace)
		if [ "$TRACE" = "on" ]; then touch /tmp/n4-stp-trace; echo "已打开：合并计数写到 /tmp/n4-stp.log"
		else rm -f /tmp/n4-stp-trace; echo "已关闭合并计数"; fi
		exit 0
		;;

	check)
		echo "模块目录：$TARGET"
		if patched; then
			echo "状态：已打补丁（含 ${MARK}）"
			[ -f /tmp/n4-stp-trace ] && echo "计数日志：开（/tmp/n4-stp.log）" || echo "计数日志：关"
		else
			echo "状态：原始（每张图一次 STP）"
		fi
		[ -f "$BACKUP" ] && echo "备份：$BACKUP" || echo "备份：无"
		exit 0
		;;

	revert)
		if [ ! -f "$BACKUP" ]; then
			echo "没有备份，无法还原：$BACKUP" >&2
			exit 1
		fi
		cp "$BACKUP" "$MAIN"
		node --check "$MAIN"
		echo "已还原 $STAMP → 每张图一次 STP（重启 Companion 生效）"
		exit 0
		;;
esac

# apply
if patched; then
	echo "已经是打过补丁的状态，跳过。目录：$TARGET"
	echo "（想改合并窗口就先 --revert 再 --delay N）"
	exit 0
fi

if [ "$(grep -c -F "$OLD_CALL" "$MAIN")" != "1" ]; then
	echo "替换点不唯一或不存在，中止。请确认驱动版本是否变了。" >&2
	exit 1
fi

[ -f "$BACKUP" ] || cp "$MAIN" "$BACKUP"

python3 - "$MAIN" "$OLD_CALL" "$NEW_CALL" "$DELAY" <<'PY'
import sys
path, old, new, delay = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
trace_method = (
	'__trace(n){import("node:fs").then(f=>{f.existsSync("/tmp/n4-stp-trace")'
	'&&f.appendFileSync("/tmp/n4-stp.log",new Date().toISOString()+" STP after "+n+" images\\n")'
	'}).catch(()=>{})}'
)
body = new.replace("__DELAY__", delay).replace("__TRACE_METHOD__", trace_method)
s = open(path, encoding="utf8").read()
assert s.count(old) == 1
open(path, "w", encoding="utf8").write(s.replace(old, body))
print("已写入，长度 %d → %d" % (len(s), len(s) - len(old) + len(body)))
PY

node --check "$MAIN"
echo "语法 OK。备份：$BACKUP"
echo "重启 Companion 后生效（killall Companion && open -a Companion）"
