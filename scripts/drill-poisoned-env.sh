#!/bin/bash
# 污染环境演练：在 ELECTRON_RUN_AS_NODE=1 下验证修复路径仍能把 App 拉起来。
#
#   scripts/drill-poisoned-env.sh              # 两组对照都跑（会重启 Companion）
#   scripts/drill-poisoned-env.sh --check-only # 只体检，不动 App
#
# 为什么是「显式演练」而不是自动化测试
# ------------------------------------
# 它要**真的重启 Companion**：屏幕会黑几秒、当前页会回到 HOME。这种事不能
# 混进 `unittest discover`（那会在 CI 或别人跑测试时突然黑屏）。纯逻辑的回归
# 在 `tests/test_applaunch.py`，33 条，不碰真 App。
#
# 演练的是什么
# ------------
# 2026-11-21 那次黑屏的根因：宿主（某些 AI 工作台类 Electron 应用）
# 往它派生的 shell 里注入 `ELECTRON_RUN_AS_NODE=1`，这个变量让 Companion 的
# 二进制变成 **Node 解释器**——不启动 App，跑完就退，退出码 0、不写日志。
# `open -a Companion` 返回 0，屏幕却一直黑着，**全链路没有任何错误信息**。
#
# 复用上轮定位根因的对照实验方法，跑两组：
#
#   A 组（污染 + 裸 open）      预期**失败** —— 证明这个坑真实存在
#   B 组（污染 + 修复路径）      预期**成功** —— 证明修复有效
#   C 组（干净环境 + 修复路径）  预期**成功** —— 证明修复没有副作用
#
# A 组失败是**演练成功的一部分**：如果 A 组也起来了，说明这台机器的环境变了
# （比如宿主不再注入那个变量），演练本身就失去了意义，要重新确认根因。
#
# 边界：只重启 Companion，不写库、不动配置、不删任何文件。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2

CHECK="python3 tools/companion-check.py"
APP_BIN="/Applications/Companion.app/Contents/MacOS/Companion"
POISON_NODE_OPTIONS='--require=/nonexistent/host-shim.cjs'

say()  { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
ok()   { printf '  \033[1;32m✓\033[0m %s\n' "$*"; }
bad()  { printf '  \033[1;31m✗\033[0m %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }

if [ "${1:-}" = "--check-only" ]; then
    say "只体检（不动 App）"
    note "当前环境污染：$(python3 -c 'import sys;sys.path.insert(0,".");from panel.core import applaunch as a;print(" / ".join(a.poisoned()) or "无")')"
    $CHECK
    exit $?
fi

if [ ! -x "$APP_BIN" ]; then
    bad "找不到 $APP_BIN —— 这台机器没装 Companion，演练无法进行"
    exit 2
fi

FAILED=0

# --- A 组：污染 + 裸 open，预期失败 --------------------------------------
#
# 这一组**故意用错的方式**启动，用来证明坑还在。它不会破坏什么：Node 模式
# 的进程秒退，不写库、不改配置。
say "A 组：污染环境 + 裸 open（预期起不来 —— 这是在复现根因）"
python3 tools/companion-check.py --quiet 2>/dev/null && {
    note "先停掉正在跑的 Companion"
    python3 - <<'PY'
import sys; sys.path.insert(0, ".")
from panel.core import applaunch
applaunch.stop()
PY
}
ELECTRON_RUN_AS_NODE=1 NODE_OPTIONS="$POISON_NODE_OPTIONS" open -a Companion
sleep 8
if $CHECK --quiet 2>/dev/null; then
    bad "A 组竟然起来了 —— 环境可能变了，根因需要重新确认"
    note "（比如宿主不再注入 ELECTRON_RUN_AS_NODE，或 macOS 改了行为）"
    FAILED=1
else
    ok "A 组如预期起不来：坑真实存在"
    note "$($CHECK 2>&1 | head -1)"
fi

# --- B 组：污染 + 修复路径，预期成功 ------------------------------------
say "B 组：污染环境 + 修复路径（预期成功 —— 这是在验证修复）"
if ELECTRON_RUN_AS_NODE=1 NODE_OPTIONS="$POISON_NODE_OPTIONS" $CHECK --restart; then
    ok "B 组成功：污染环境下修复路径仍能把 App 拉起来"
else
    bad "B 组失败：修复路径在污染环境下失效了 —— 这是回归"
    FAILED=1
fi

# --- C 组：干净环境 + 修复路径，预期成功 --------------------------------
say "C 组：干净环境 + 修复路径（预期成功 —— 验证修复无副作用）"
if env -u ELECTRON_RUN_AS_NODE -u NODE_OPTIONS $CHECK --restart; then
    ok "C 组成功：干净环境不受影响"
else
    bad "C 组失败：修复把正常环境搞坏了"
    FAILED=1
fi

# --- 收尾：确认调用者环境没被改动 ---------------------------------------
say "收尾：确认演练没有改动调用者环境"
STILL="$(python3 -c 'import sys;sys.path.insert(0,".");from panel.core import applaunch as a;print(",".join(a.poisoned()))')"
if [ -n "$STILL" ]; then
    ok "调用者环境里的 $STILL 还在（修复只清那一次调用，没动 shell）"
else
    note "调用者环境本来就是干净的（不在宿主里跑），这条无从验证"
fi

say "结果"
if [ "$FAILED" = 0 ]; then
    ok "三组对照全部符合预期，回归防线有效"
    note "纯逻辑回归：python3 -m unittest discover -s tests"
    exit 0
else
    bad "有对照组不符合预期，见上面各行"
    exit 1
fi