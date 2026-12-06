#!/bin/sh
# 换语言：改 site.json 的 lang + 重建上屏。和换主题同一条机制——
# 文案是 apply 时烤进控件的，运行期改不了，只能重建（见 core/i18n.py）。
#
#   ./scripts/set-lang.sh en             # 英文
#   ./scripts/set-lang.sh zh             # 中文（默认）
#   ./scripts/set-lang.sh en --detach    # HOME K4 按下用的：后台整条跑完
#
# 为什么挂在 HOME 的 K4 按下：那颗键在首页本来就没有"上一层"可去
# （它自己就是最外层），按下是空动作。语言切换是低频但全局的操作，
# 放这里不占任何场景的键位，也不和"转=换区"冲突。
set -e
set -e

lang="$1"
cd "$(dirname "$0")/.."

# 名字不再在这里手写一遍：写死过一次 5 套，加了 4 套忘了改，敲新名字直接
# 被拒。唯一出处是 panel/core/theme.py 的 BY_ID。
case "$lang" in
    zh|en) ;;
    *) echo "用法: $0 <zh|en> [--detach]" >&2; exit 1 ;;
esac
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
log = open("/tmp/pk-set-lang.log", "a")
subprocess.Popen(["/bin/sh", sys.argv[1], sys.argv[2]],
                 stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                 start_new_session=True, cwd=sys.argv[3])
' "$0" "$lang" "$(pwd)" >/dev/null 2>&1
        echo "已在后台换到 ${lang}（约 10 秒后屏上生效）"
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

# 把 catalog 拷到路由器供 CGI 读（tr() 用）。路由器地址从 site.json 拿。
ROUTER_HOST=$(python3 -c 'import sys; sys.path.insert(0,"."); from panel.core import site; print(site.get("router.host",""))' 2>/dev/null)
if [ -n "$ROUTER_HOST" ] && [ "$lang" != "zh" ]; then
    scp -o ConnectTimeout=4 "panel/i18n/${lang}.json" "root@${ROUTER_HOST}:/etc/panel-kit-lang.json" 2>/dev/null || true
elif [ -n "$ROUTER_HOST" ]; then
    ssh -o ConnectTimeout=4 "root@${ROUTER_HOST}" "rm -f /etc/panel-kit-lang.json" 2>/dev/null || true
fi

if ! python3 -m panel apply --lang "$lang" --yes; then
    echo "✗ 写库失败，先把 Companion 起回来（语言仍是原来那套）" >&2
    # 被 Companion 的 exec 拉起来时，环境和终端里**不是一回事**（2026-11-22：
    # exec 里的 python3 是系统 3.9，终端里是 Homebrew 3.12）。把当时看到的
    # 解释器、家目录、库路径记下来，否则只剩一句 "unable to open database file"。
    {
        echo "== $(date '+%F %T') lang=$lang"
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
    } >>/tmp/pk-lang-fail.log 2>&1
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
