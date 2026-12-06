#!/bin/bash
# 每 5 分钟把「该是什么颜色」全量重推一遍——告警变色的兜底。
#
# 它**不再重启 Companion**（v54，2026-11-23）
# ------------------------------------------
# 老版本干的事是：算状态指纹 → 变了就重写库、重启 App。重启是为了让
# Companion 重新按库渲染，因为颜色是构建期常量。代价是每次变色黑屏两三秒，
# 而 CPU 温度在 75°C 那条线来回跳，于是"设备时不时自己重启"。
#
# 现在变色走 `scripts/tint.py`：`POST /api/location/P/R/C/style`，Companion
# 收到后自己删渲染缓存、重绘那一格。不黑屏、不跳页、不换进程。那条路由
# `trigger:tint-poll` 每 5 秒驱动，是**主力**。
#
# 这个 launchd 任务于是降级成兜底，每 5 分钟无条件全量推一次。它能救的
# 两种场面都不会报错，只会表现为"屏上颜色不对"：
#
#     触发器被谁停用了（`tools/panel-triggers.py list` 能看到）
#     Companion 换过进程，内存里的颜色全丢（改色不落库）
#
# 装法（二选一，见 README「让告警自己变色」一节）：
#   launchd  ~/Library/LaunchAgents/com.panel-kit.repaint.plist  StartInterval 300
#   cron     */5 * * * * /path/to/companion-kit/scripts/panel-repaint.sh
#
# 代价
# ----
# 一格里 120ms（含解释器启动），34 格全推也只有一瞬。它不拉数据——读的是
# 别的触发器写好的 `*_raw` 变量。秒级的东西仍然在触发器那条路上。
#
# 退出码
# ------
#   0  正常（无论有没有推）
#   1  染色失败（测试门禁没过 / 脚本报错）
#   2  环境不对（找不到仓库、找不到 python、染色表没了）
#   3  已有一次在跑，本次跳过
#
# 测试门禁：推色之前先跑 `tests/`（0.3 秒）。没过就**不推**并记日志——
# 屏上停旧色还能看，推一批读不懂的坐标过去更糟。绕过用 PANEL_SKIP_TESTS=1。
#
# 手动跑：scripts/panel-repaint.sh -v        # 多说几句
#         scripts/panel-repaint.sh --dry-run # 只说会不会动，不动手
#
# 想真的重建面板（改了布局、加了场景）：那还是 `python3 -m panel build` 之后手动跑 apply 子命令，
# 它会重启 Companion——构建期的事就该重启，运行时的事才不该。

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${PANEL_LOG_DIR:-$HOME/Library/Logs/companion-kit}"
LOG="$LOG_DIR/panel-repaint.log"
LOCK_DIR="${TMPDIR:-/tmp}/panel-repaint.lock"
MAX_LOG=$((512 * 1024))

VERBOSE=0
DRY_RUN=0
PANEL_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -v|--verbose) VERBOSE=1 ;;
    --dry-run)    DRY_RUN=1 ;;
    # 透传给 repaint。`--db` 只为一件事存在：拿一份数据库副本试——把库里
    # 某个指纹改旧，就能在不碰线上那份的前提下看到"状态变了"这一支真的
    # 写得进日志。不加这个参数时它用的永远是 Companion 真正的库。
    # 透传给 tint.py。`--base` 只为一件事存在：换一个 Companion 实例试
    # （默认 `http://127.0.0.1:8000`）。以前这里是 `--db`，v54 起染色器
    # 走 REST 不走库，所以换成了地址。
    --base)       shift; [ $# -gt 0 ] || { echo "--base 后面要跟地址" >&2; exit 2; }
                  PANEL_ARGS+=(--base "$1") ;;
    --base=*)     PANEL_ARGS+=("$1") ;;
    *) echo "不认识的参数：$1" >&2; exit 2 ;;
  esac
  shift
done

mkdir -p "$LOG_DIR" || exit 2

# --- 单实例 -------------------------------------------------------------
# launchd 的 StartInterval 不会等上一次跑完。repaint 要拉四个数据源、
# 写库、再重启 Companion，慢的时候能到二十秒；正好卡在整点上就会叠着跑，
# 第二份 apply 会和第一份抢数据库。用 mkdir 当锁——它在文件系统上是原子的，
# 比 `flock` 可移植（macOS 没有 flock）。
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  holder="$(cat "$LOCK_DIR/pid" 2>/dev/null || echo '?')"
  if [ "$holder" != "?" ] && kill -0 "$holder" 2>/dev/null; then
    [ "$VERBOSE" = 1 ] && echo "上一次还在跑（pid ${holder}），本次跳过"
    exit 3
  fi
  # 锁还在但进程没了 —— 上次被强杀（合盖、重启）。清掉继续。
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR" 2>/dev/null || exit 3
fi
echo $$ > "$LOCK_DIR/pid"
trap 'rm -rf "$LOCK_DIR"' EXIT INT TERM

log() {
  local line
  line="$(date '+%Y-%m-%d %H:%M:%S')  $*"
  echo "$line" >> "$LOG"
  [ "$VERBOSE" = 1 ] && echo "$line"
}

# --- 心跳 ---------------------------------------------------------------
# 一个只报坏消息的定时器，你无法区分"一切正常"和"它根本没在跑"——而这
# 恰好是最需要知道的事：真到告警该变色却没变的那天，日志里那一片空白
# 既可能是"状态没变"，也可能是"launchd 把任务卸了"。
#
# 每小时留一行，代价是一天 24 行（一年不到 400KB，还在截断阈值内），
# 收益是 `tail 日志` 就能回答"它最后一次活着是什么时候"。
HEARTBEAT="$HOME/.cache/n4panel/repaint.beat"
BEAT_EVERY=3600
now=$(date +%s)
last=$(cat "$HEARTBEAT" 2>/dev/null || echo 0)
case "$last" in ''|*[!0-9]*) last=0 ;; esac

beat_due() { [ $((now - last)) -ge $BEAT_EVERY ]; }
stamp_beat() { mkdir -p "$(dirname "$HEARTBEAT")" && echo "$now" > "$HEARTBEAT"; }

# --- 日志别长成山 -------------------------------------------------------
# 只留最近 512KB。这个脚本一天最多动几十次，正常情况下写进去的只是
# 一行"指纹没变"，但真出问题时 repaint 会把整份状态摘要打进去，攒一个月
# 也能到几兆。简单粗暴地从中间截一半，比引入 logrotate 轻。
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" | tr -d ' ')" -gt "$MAX_LOG" ]; then
  tail -c $((MAX_LOG / 2)) "$LOG" > "$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"
fi

# --- 解释器 -------------------------------------------------------------
# 不用裸 `python3`：launchd 给的 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin，
# 而这台机器上的 `python3` 在交互 shell 里指向某个 Electron 宿主自带的那份
# （`~/.<宿主>/binaries/python/...`）。两份都能跑，但同一个脚本在
# 两个环境里用不同解释器是以后排查问题的麻烦。固定成系统那份，
# 行为可复现；要换就用 PANEL_PYTHON 覆盖。
PY="${PANEL_PYTHON:-/usr/bin/python3}"
if [ ! -x "$PY" ]; then
  log "找不到 ${PY}，用 PANEL_PYTHON 指定一个"
  exit 2
fi
PYVER="$("$PY" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null)"
case "$PYVER" in
  3.[1-9]|3.[1-9][0-9]|[4-9].*) ;;
  *) log "python 太旧（${PYVER}），panel 要 3.8+"; exit 2 ;;
esac

# --- 前置条件 -----------------------------------------------------------
cd "$ROOT" || exit 2
if [ ! -f panel/cli.py ]; then
  log "在 ${ROOT} 里找不到 panel/cli.py，仓库结构变了？"
  exit 2
fi

# 清掉这两个变量：status.py 里拉路由器 CGI 用的是 `curl --noproxy '*'`，
# 但 python 自己如果走代理去连别的什么也会撞墙。launchd 环境本来就没有
# 它们，从终端手动跑时才有。
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy

# --- 测试门禁 -----------------------------------------------------------
# 为什么在重画之前跑测试，而不是"出问题再说"
# ----------------------------------------
# 这个脚本是**唯一会自动重启 Companion 的东西**（launchd 每 5 分钟一次）。
# 一旦有人在仓库里写回裸 `open -a Companion`，它就会在无人值守时踩到
# `ELECTRON_RUN_AS_NODE`——App 变 Node 解释器、秒退、屏幕黑着，而且
# **不报任何错**。等到人发现，可能已经黑了几小时。
#
# 所以宁可**屏上停在旧帧**，也不让裸启动的回归悄悄溜过去：旧帧至少还能看，
# 黑屏什么都看不到。`tests/test_applaunch.py` 里的守门测试专门拦这件事
# （AST 判执行点，全仓扫），跑一次 0.3 秒，相对 5 分钟的周期可以忽略。
#
# 用 `PANEL_SKIP_TESTS=1` 可以临时绕过（比如正在改测试本身、或机器上
# 没有 tests/）。**绕过要留日志**——静默跳过的门禁等于没有门禁。
if [ "${PANEL_SKIP_TESTS:-0}" = "1" ]; then
  log "⚠ 测试门禁被 PANEL_SKIP_TESTS=1 跳过（本次不保证没有裸启动回归）"
elif [ -d "$ROOT/tests" ]; then
  # 用相对路径 `-s tests`，**不要加 `-t "$ROOT"`**：那样 unittest 要求
  # tests/ 是个包（有 __init__.py），而系统 python 3.9 会直接
  # `ImportError: Start directory is not importable`。上面已经 cd 到
  # $ROOT，相对路径就够，也和文档里给人的命令完全一致。
  TEST_OUT="$("$PY" -m unittest discover -s tests 2>&1)"
  TEST_RC=$?
  if [ $TEST_RC -ne 0 ]; then
    log "测试门禁没过，本次不重画（屏上仍是旧帧，但不会黑屏）"
    printf '%s\n' "$TEST_OUT" | sed 's/^/    /' >> "$LOG"
    log "  排查：cd $ROOT && $PY -m unittest discover -s tests -v"
    log "  裸启动回归？看 tests/test_applaunch.py 的守门测试；根因见 docs/incident-20261121-companion-起不来.md"
    log "  确认测试本身有问题、要先重画：PANEL_SKIP_TESTS=1 scripts/panel-repaint.sh"
    exit 1
  fi
fi

# macOS 自带的是 bash 3.2，`set -u` 下展开空数组会直接报
# "unbound variable" —— 所以那两处都套了 `${A[@]+...}` 这个老写法。
ARGS=(--all ${PANEL_ARGS[@]+"${PANEL_ARGS[@]}"})
[ "$DRY_RUN" = 1 ] && ARGS+=(--dry-run)
[ "$VERBOSE" = 1 ] && ARGS+=(-v)

# --- 跑 -----------------------------------------------------------------
# 从 v54 起这里**不再重建面板、不再重启 Companion**。
#
# 告警变色改走 `scripts/tint.py`：它读触发器写好的变量、算档位、只对颜色
# 变了的格子 `POST /api/location/P/R/C/style`。Companion 收到后自己删渲染
# 缓存、重绘那一格——屏幕不黑、页不跳、进程不换。那条路每 5 秒跑一次，
# 由 `trigger:tint-poll` 驱动。
#
# 这个 launchd 任务于是只剩兜底：每 5 分钟无条件全量重推一遍。它能救的
# 两种场面是「触发器被谁停用了」和「Companion 换过进程、内存里的颜色全丢」
# （改色不落库），两种情况都不会报错，只会表现为"屏上颜色不对"。
#
# 之所以还留着测试门禁：染色器虽然不走构建流程，但它读的染色表是
# apply 导出的，仓库里真出了破坏性改动时，宁可屏上停在旧色也不要推一批
# 读不懂的坐标过去。
OUT="$("$PY" "$ROOT/scripts/tint.py" "${ARGS[@]}" 2>&1)"
RC=$?

if [ $RC -ne 0 ]; then
  log "染色失败（退出码 ${RC}）"
  printf '%s\n' "$OUT" | sed 's/^/    /' >> "$LOG"
  # 2 = 环境不对（染色表没了 / Companion 不在跑）。这一支最可能是面板
  # 根本没起来，屏是黑的——日志里得说清楚，否则只会看到一行"染色失败"。
  if [ $RC -eq 2 ]; then
    log "  排查：python3 tools/companion-check.py ；染色表在 ~/.cache/n4panel/tint-map.json"
  fi
  exit 1
fi

# 有推送时 tint.py 会打一行「染色 N 格，失败 M 格」。那一行就是"今天几点
# 变过"的痕迹，原样进日志。
if printf '%s' "$OUT" | grep -q "染色 "; then
  if [ "$DRY_RUN" = 1 ]; then
    # dry-run 一格都没推。不加这个前缀，日志里会留下"染色 32 格"这种
    # 看起来像真事儿的记录，下次排查会被它骗。
    log "（dry-run，未推送）$(printf '%s' "$OUT" | tail -1)"
    exit 0
  fi
  log "$(printf '%s' "$OUT" | tail -1)"
  stamp_beat
  exit 0
fi

# --- 没变化时：心跳 ------------------------------------------------------
if [ "$VERBOSE" = 1 ] || [ "$DRY_RUN" = 1 ]; then
  log "$(printf '%s' "$OUT" | head -1)"
elif beat_due; then
  # 顺手看一眼 Companion 在不在。它要是没了，染色器连不上、也不会有输出，
  # 而屏幕是黑的——这时日志里得有一句话说清原因，而不是又一行"没事"。
  note=""
  if ! pgrep -f 'MacOS/Companion' >/dev/null 2>&1; then
    note="；Companion 没在跑，屏幕是黑的（拉起来：python3 tools/companion-check.py --restart）"
  fi
  log "心跳：颜色无变化${note}"
  stamp_beat
fi

exit 0
