#!/bin/sh
# 换主题：改配置 + 重启进程。
#
#   ./scripts/set-theme.sh neon          # 霓虹，默认（延续原来的夜紫观感）
#   ./scripts/set-theme.sh paper         # 浅色，白天靠窗用
#   ./scripts/set-theme.sh ink           # 墨朱：暖黑 + 纸白 + 朱红
#   ./scripts/set-theme.sh paper --no-restart
#   ./scripts/set-theme.sh frost --detach   # 屏上那格用的：丢到后台整条跑完
#
# 九套（2026-11-22 加 ink 墨朱 / blueprint 蓝图 / jade 青瓷 / frost 霜白）：
# neon 霓虹 / signal 信号 / cyber 赛博 / ember 余烬 / paper 纸白 /
# ink 墨朱 / blueprint 蓝图 / jade 青瓷 / frost 霜白。浅色两套是 paper 与 frost，
# 而屏上那格「主题」只在前者与 neon 之间切换（见 theme.counterpart）。
#
# 两条入口，同一条路：HOME 最后一格按一下（调本脚本 --no-restart，
# 再让 Companion 自己重启，约 2 秒）；或者在这里敲（killall + open，约 10 秒）。
#
# 为什么要重启：Companion 只在**进程启动**时按库里的定义把控件画出来。
# 运行中改变量不会重算已经上屏的格子（八组对照实验，见
# docs/框架-面板即代码.md §5.2），所以"换配色"这件事在它这里没有热路径。
# 重启换来的是页数和控件数不随主题数增长——这是刻意的取舍。
#
# 这条规矩 v17 之后有了第二处用途：**告警变色**也走"重建"这条路
# （`panel repaint`）。配色和告警共用同一条机制，不是巧合——它们都是
# "运行期改不了、只能重画"的东西。
set -e

theme="$1"
cd "$(dirname "$0")/.."

# 名字不再在这里手写一遍：写死过一次 5 套，加了 4 套忘了改，敲新名字直接
# 被拒。唯一出处是 panel/core/theme.py 的 BY_ID。
if ! python3 -c 'import sys; from panel.core.theme import BY_ID; sys.exit(0 if sys.argv[1] in BY_ID else 1)' "$theme"; then
    echo "用法: $0 <主题> [--no-restart]" >&2
    python3 -c 'from panel.core.theme import THEMES; print("可选：" + " / ".join("%s(%s)" % (t.id, t.name) for t in THEMES))' >&2
    exit 1
fi
shift

# `--detach`：**屏上那格「主题」用的入口**。
#
# 那一格的调用者是 Companion 自己。换配色这条链的正确顺序是
# 「停 → 写库 → 起」，而 Companion 的动作里只有 `app_restart`（停+起一体），
# 排不出"先停、再写"。所以整条链交给这个脚本，脚本自己 fork 到后台、
# 立刻返回（按键不卡），后台那份跑完整条。
#
# 为什么不沿用老的两条动作（`exec(apply)` + `app_restart`）：除了顺序排不出，
# 它还有个更糟的失效模式——写库失败时动作链不会有人再把 App 起回来，
# 面板就停在黑屏上。现在脚本里写库失败会显式 `--restart` 兜底。
for a in "$@"; do
    if [ "$a" = "--detach" ]; then
        # 关键：新开一个 **session**，不能只是 nohup。
        #
        # 脚本的调用者是 Companion 自己，而这条链的第一步就是把它杀掉。
        # `nohup … &` 只挡 SIGHUP，挡不住"退出时按进程组收子进程"——
        # 2026-11-22 实测：按下格子后 App 被杀、脚本跟着一起死，
        # 库没写、也没人把它起回来，屏直接黑着（`/tmp` 里连日志都没有）。
        # `start_new_session=True` 会让子进程 setsid，从此和 Companion
        # 不在一个会话里，杀不到它。
        /usr/bin/python3 -c '
import subprocess, sys
log = open("/tmp/n4-set-theme.log", "a")
subprocess.Popen(["/bin/sh", sys.argv[1], sys.argv[2]],
                 stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                 start_new_session=True, cwd=sys.argv[3])
' "$0" "$theme" "$(pwd)" >/dev/null 2>&1
        echo "已在后台换到 ${theme}（约 10 秒后屏上生效）"
        exit 0
    fi
done

# `--no-restart`：只写库，不起进程（改库前先停 App 时用）。
no_restart=0
for a in "$@"; do
    if [ "$a" = "--no-restart" ]; then no_restart=1; fi
done

# 兜底：这条脚本一旦把 Companion 停掉，后面**任何一行**崩掉（语法错、python 抛
# 异常、参数写错……）都会让屏幕停在"没进程 = 黑屏，按什么都没反应"。
# 2026-11-22 就这么死过一回：第 84 行少了个 `if`，sh 在 `--stop` 之后报语法错误
# 退出，apply 和 restart 全没跑到，面板变砖。
# trap 在退出时检查一次：不是 --no-restart、且 Companion 确实不在跑，就起回来。
_rescue() {
    if [ "$no_restart" = "1" ]; then return 0; fi
    if ! pgrep -f "/Applications/Companion.app/Contents/MacOS/Companion" >/dev/null 2>&1; then
        echo "！脚本异常退出，Companion 没在跑 —— 现在起回来" >&2
        python3 tools/companion-check.py --restart >&2 || true
    fi
}
trap _rescue EXIT

# 先停、再写、后起。这个顺序是被实测逼出来的（2026-11-22）：
# Companion 退出时会把内存里的控件表写回库，`apply` 在它还活着时写的颜色
# 会被这次回写盖掉——第一次跑 `set-theme.sh blueprint-lit` 就是这样：
# 命令说成功了、库里也是新配色，重启后屏上一格没变（还是霓虹）。
if [ "$no_restart" = "0" ]; then
    python3 tools/companion-check.py --stop >/dev/null 2>&1 || true
fi

if ! python3 -m panel apply --theme "$theme"; then
    echo "✗ 写库失败，先把 Companion 起回来（配色仍是原来那套）" >&2
    # 被 Companion 的 exec 拉起来时，环境和终端里**不是一回事**（2026-11-22：
    # exec 里的 python3 是系统 3.9，终端里是 Homebrew 3.12）。把当时看到的
    # 解释器、家目录、库路径记下来，否则只剩一句 "unable to open database file"。
    {
        echo "== $(date '+%F %T') theme=$theme"
        echo "HOME=$HOME PWD=$(pwd) UID=$(id -u) user=$(id -un) TMPDIR=${TMPDIR-<unset>}"
        echo "python3 = $(command -v python3) $(python3 -c 'import sys;print(sys.version.split()[0])' 2>&1)"
        python3 - <<'PY' 2>&1
import os, sqlite3, sys
sys.path.insert(0, ".")
from panel.deploy import db as d
p = d.default_db()
print("default_db =", p, "exists =", os.path.exists(p))
try:
    c = sqlite3.connect(p, timeout=5.0)
    print("  open OK pages =", c.execute("SELECT count(*) FROM pages").fetchone()[0])
    c.close()
except Exception as e:
    print("  open FAIL %s: %s" % (type(e).__name__, e))
PY
    } >>/tmp/n4-theme-fail.log 2>&1
    python3 tools/companion-check.py --restart >&2
    exit 1
fi

if [ "$no_restart" = "1" ]; then
    echo
    echo "已写入。重启后生效：python3 tools/companion-check.py --restart"
    echo "  （别裸 open -a Companion：宿主注入的 ELECTRON_RUN_AS_NODE 会让它变成 Node）"
    exit 0
fi

echo
echo "重启 Companion…"
# 停 → 干净环境起 → 等"真的以 App 模式在跑"，全交给 companion-check.py。
# 为什么不在这个脚本里自己拼 killall + open：
#   1. `ELECTRON_RUN_AS_NODE=1`（某些 AI 工作台类 Electron 宿主注入的）会让
#      Companion 变成 Node 解释器，秒退且无任何报错。裸 `open -a` 必然踩到。
#   2. "进程存在"不等于"起来了"——要看渲染进程 + HTTP 200。
# 这两件事的唯一出处是 panel/core/applaunch.py，别在这里再写一遍。
# 根因见 docs/incident-20261121-companion-起不来.md。
if python3 tools/companion-check.py --restart; then
    echo "已切到 ${theme}。设备上几秒后就会换成新配色。"
else
    echo "✗ 主题已写入，但 Companion 启动自检没过——屏幕可能还是旧配色。" >&2
    echo "  排查：python3 tools/companion-check.py" >&2
    exit 1
fi
