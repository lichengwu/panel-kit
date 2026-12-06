#!/usr/bin/env python3
"""K1 桌面灯（Skydimo）：按一下开关、连按两下换档、转一格调值。

一颗旋钮要装三件事
------------------
N4 的旋钮只有三个事件：按下（`down`）、松开（`up`）、左右转。灯的两个
自由度——亮不亮、多亮——已经用掉按下和转动，颜色只能挤进来。

**为什么不是长按（v57 的失败，v58 改正）**
------------------------------------------
第一版做的是"按住 ≥0.55s 换档"。硬件上根本不成立：N4 的固件在手指按下
那一瞬间就把 `down` 和 `up` **一起**发出来，不跟踪按住多久。实测三次
（2026-11-29，日志带毫秒）：

    down 13:42:01.664   up 13:42:01.675   held=10ms   ← 点按
    down 13:42:04.079   up 13:42:04.094   held=16ms   ← 按住 1 秒以上
    down 13:42:06.608   up 13:42:06.616   held=8ms    ← 又一次

按住三秒和点一下，在协议层是同一个东西。REST 上能测出 789ms 是因为那是
在 API 层手动隔了 0.8 秒，硬件不走那条路。**所以"长按"这个手势在这台
设备上不存在**，别再写回来。

改成**双击**：

    按一下            开 / 关
    连按两下（<320ms） 切「亮度档 ↔ 配色档」
    转                调当前这一档：亮度 ±10%，或换一个配色

代价是单击要等 320ms 才能确认"不是双击"，开关比按下慢一点点。这个延迟
换来的是开关本身不被误触（颜色是低频动作，不该占最高频的那一下）。

实现：`up` **不直接动作**，先写一个 `pending`（带自增 `seq`），再起一个
后台进程 `lamp.py settle <seq>`。那个进程睡 320ms 再回来看：`pending`
还是自己 → 敲开关；已经被第二下改成双击了 → 什么都不做。

后台进程必须 `start_new_session=True`：它要活得比 exec 的 `sh -c` 久。
也必须**先睡再拿锁**——睡在锁里会堵住下一次按键。

条屏按下仍然是**立即**开关（`tap`）：那块屏 176×124，是旋钮面积的三倍，
拇指先落在屏上。它不参与双击，因为它没有可靠的 `up`——见
`panel/core/context.py` 的 `frame()`。

状态存在哪
----------
`~/.cache/panel-kit/lamp-state.json`：`mode` / `bri` / `i` / `t` / `pending` / `seq`。

亮度基数（`bri`）自己记：模块变量是 5 秒轮询刷的，快转时连着几格读到
同一个旧值，表现是"转了半天只动一格"。短按时用设备真值重新对齐一次。

配色索引（`i`）**不存也行**——每次转动都拿设备当前颜色去比对（`/status`
是实时 RPC，不是轮询变量）。存下来只是为了日志能说清"上次是哪个"。

锁：同一颗旋钮连转两格时，Companion 可能让两次 exec 重叠（前一次还没
退出，下一次已经起来）。两个进程各读一遍基数再各加一格，两次写下去
还是同一个数——就是"丢步"。所以整段读-改-写套一把 `flock`。

返回码始终 0：exec 动作不读返回码，非 0 只会在 Companion 日志里多一条
红色警告，反而盖住真正的信息。日志落在 `~/.cache/panel-kit/lamp.log`。
"""
from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import subprocess
import sys
import time

# 运行期脚本的模块加载器全仓只有一份（见 scripts/_bootstrap.py 头注）。
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import _bootstrap  # noqa: E402



_http = _bootstrap.load_http()

COMPANION = "http://127.0.0.1:8000"


_t = _bootstrap.load_i18n().t

def _tr_walk(obj):
    """出口统一翻译（v69 架构）：内部保持中文规范形，出口翻。"""
    if isinstance(obj, dict):
        return {k: _tr_walk(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_tr_walk(v) for v in obj]
    if isinstance(obj, str):
        whole = _t(obj)
        if whole != obj:
            return whole
        import re as _re
        return _re.sub(r"[\u4e00-\u9fff]+", lambda m: _t(m.group(0)), obj)
    return obj


_site = _bootstrap.load_site()
SKY = COMPANION + "/instance/" + _site.get("devices.lamp.module", "conn-skydimo")

#: 配色表。**顺序就是转动的顺序**，从最常用的暖光开始。
#: 名字是条屏上那两个字，hex 是发给 `?color?hex=` 的值（大写，无 `#`）——
#: 设备回读统一是大写带 `#`（实测：送 `aabbcc` 读回 `#AABBCC`），所以比对
#: 时只要在前面补一个 `#`。
PALETTE = (
    ("暖黄", "FFB478"),
    ("暖白", "FFDDB0"),
    ("中性", "FFF2DE"),
    ("冷白", "E4EEFF"),
    ("天蓝", "66B3FF"),
    ("青绿", "46DCC0"),
    ("紫色", "B07CFF"),
    ("粉色", "FF7F9E"),
)

MODE_BRI = "bri"
MODE_COL = "col"

#: 双击窗口。两次按下间隔小于它 → 换档；否则 → 开关。
#:
#: 320ms 是"人连按两下"和"两次独立按"之间的谷：刻意双击通常 120–250ms，
#: 而两次独立的开关动作很难在 320ms 内完成（人按完会看一下屏幕）。窗口
#: 不能压到 200ms——那会把正常的连按漏成两次开关（灯闪两下）。
#:
#: 这个值同时也是 `settle` 进程的睡眠时长：单击的开关就晚这么久生效。
DOUBLE_MS = 320

#: 真长按门槛。**硬件达不到**（N4 把 down/up 一起发，实测 held ≈ 10ms），
#: 只对 REST 调试和"以后换了固件"有意义。留着是因为 `act_up` 里那条
#: 分支不碍事，而且 REST 测试要靠它验证 hold 路径。
HOLD_MS = 550

#: 超过这个时长的"按住"当异常处理：多半是 `down` 的残留时刻
#: （脚本被 kill、页面切走），不是真的按了 5 秒。
HOLD_MAX_MS = 4000

#: 转一格 = 25/255 ≈ 10%。理由见 `panel/scenes/mac/scene.py` 里 LAMP_STEP
#: 的历史注释（5% 一格要转 20 格才见底，10% 是 10 格转满）。
STEP = 25

#: 灯还没被读到过时，转一格给一个"中间偏亮"的起点。
FALLBACK_BRI = 160

STATE = os.environ.get("N4_LAMP_STATE") or _site.cache_path("lamp-state.json")
LOG = _site.cache_path("lamp.log")


def _get(url: str, timeout: float = 3.0, limit: int = 4096) -> tuple:
    """GET，返回 `(状态码, 正文)`。异常不外抛，状态码给 0。

    实现共享自 `scripts/n4http.py`（绕代理那条坑全仓库只写一份）。
    """
    return _http.get(url, timeout=timeout, limit=limit)


def _post_var(name: str, value: str) -> int:
    """写一个 Companion 自定义变量。裸值 + 合法 JSON 的坑见 n4http.post_var。"""
    return _http.post_var(COMPANION, name, value)


def log(line: str) -> None:
    """写一行日志。写不进去就算了——这条脚本不值得让面板报错。

    **带毫秒**（2026-11-29 改）。长按失效这件事的全部证据只在
    "down 和 up 相隔多久"上，而秒级时间戳把 0ms 和 900ms 印成同一行。
    """
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        stamp = time.strftime("%H:%M:%S", time.localtime())
        ms = int((time.time() % 1) * 1000)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s.%03d %s\n" % (stamp, ms, line))
    except Exception:                                          # noqa: BLE001
        pass


# --- 设备 ---------------------------------------------------------------

def status() -> dict:
    """灯的实时状态。读不到给空字典——下面的每处都按"不知道"处理。"""
    code, body = _get(SKY + "/status")
    if code != 200:
        return {}
    try:
        return json.loads(body)
    except ValueError:
        return {}


def set_power(on: bool) -> int:
    code, _ = _get(SKY + "/power?value=" + ("on" if on else "off"))
    return code


def set_bri(value: int) -> int:
    code, _ = _get(SKY + "/brightness?value=%d" % value)
    return code


def set_color(index: int) -> int:
    code, _ = _get(SKY + "/color?hex=" + PALETTE[index][1])
    return code


# --- 状态 ---------------------------------------------------------------

def load() -> dict:
    try:
        with open(STATE, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:                                          # noqa: BLE001
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    mode = raw.get("mode")
    pending = raw.get("pending")
    return {
        "mode": MODE_COL if mode == MODE_COL else MODE_BRI,
        "bri": _as_int(raw.get("bri")),
        "i": _as_int(raw.get("i")),
        "t": raw.get("t") if isinstance(raw.get("t"), (int, float)) else None,
        "pending": pending if isinstance(pending, dict) else None,
        "seq": _as_int(raw.get("seq")) or 0,
    }


def save(state: dict) -> None:
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
    except Exception:                                          # noqa: BLE001
        pass


def _as_int(value):
    """把变量/JSON 里那种"可能是什么都有"的值收成 int，收不了给 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _bri_base(state: dict, st: dict) -> int:
    """亮度基数：**面板记的优先**，没有才问设备，再没有给 160。

    反过来（设备优先）不行：设备读数在两次写之间可能是旧的，而面板记的
    是这一串转动里自己刚写下去的数。这条和 v56 的 `_base()` 一模一样，
    只是从表达式搬进了 Python。
    """
    if isinstance(state.get("bri"), int):
        return state["bri"]
    dev = _as_int(st.get("brightness"))
    if dev is not None and dev >= 0:
        return dev
    return FALLBACK_BRI


def _color_index(st: dict):
    """设备当前颜色在 `PALETTE` 里的下标；不是预设色就给 None。

    每次转动都现比一次，所以"在手机上改过颜色"这件事会被下一次转动
    自动吸收，不会在预设之间乱跳。
    """
    raw = st.get("color")
    if not isinstance(raw, str):
        return None
    current = raw.upper()
    for i, (_, hexv) in enumerate(PALETTE):
        if current == "#" + hexv:
            return i
    return None


# --- 动作 ---------------------------------------------------------------

def act_down(state: dict) -> None:
    """按下：只记时刻，不碰灯。

    不在这里顺手开灯——那会让长按变成"先开一下再切档"。
    """
    state["t"] = time.time()
    log("down")


def act_up(state: dict) -> None:
    """松手：决定这是"一次按下"还是"双击的第二下"。

    三条路：

        ① held 落在长按区间    真长按（硬件达不到，只对 REST 有意义）
        ② 上一次按还在窗口内   双击 → 换档，顺便取消第一下的开关
        ③ 其余                单击候选：记 `pending`，起后台进程等 320ms

    第 ③ 条为什么不在这里直接 tap：因为"这一下是不是双击的第一下"此刻
    还没有答案。等 320ms 的代价换来开关不被误触——颜色是低频动作。
    """
    started = state.get("t")
    state["t"] = None
    held = None
    if isinstance(started, (int, float)):
        held = (time.time() - started) * 1000.0
        # 无条件记一行：长按不生效这类问题，唯一能看的证据就是它。
        log("up held=%.0fms" % held)

    # ① 真长按。硬件上到不了这里，但 REST 调试要用，别删。
    if held is not None and HOLD_MS <= held <= HOLD_MAX_MS:
        if state.get("pending"):
            log("长按取消掉待定的单击 seq=%s" % state["pending"].get("seq"))
        state["pending"] = None
        return act_hold(state)

    # ② 双击：上一按还在窗口里。
    prev = state.get("pending")
    if isinstance(prev, dict) and \
            (time.time() - (prev.get("at") or 0)) * 1000 <= DOUBLE_MS:
        state["pending"] = None
        log("double（间隔 %.0fms）→ 换档" % ((time.time() - prev["at"]) * 1000))
        return act_hold(state)

    # ③ 单击候选。
    seq = (state.get("seq") or 0) + 1
    state["seq"] = seq
    state["pending"] = {"at": time.time(), "seq": seq}
    log("arm seq=%d" % seq)
    _spawn_settle(state, seq)


def act_settle(state: dict, seq) -> None:
    """后台进程醒来：`pending` 还是自己的就敲开关，否则说明被双击吃掉了。

    **不睡在这里**——睡眠在 `main()` 里、拿锁之前。睡在锁里会堵住下一次
    按键（两次 exec 会抢同一把锁）。
    """
    prev = state.get("pending")
    if not isinstance(prev, dict) or prev.get("seq") != _as_int(seq):
        log("settle seq=%s 已取消" % (seq,))
        return
    state["pending"] = None
    act_tap(state)


def _spawn_settle(state: dict, seq: int) -> None:
    """起一个后台进程去敲这一下。

    `start_new_session=True` 是必须的：它要活得比 exec 的 `sh -c` 久，
    否则 Companion 的 4 秒超时一到就把整组进程收掉。

    起不来就直接同步敲——宁可让开关晚 0ms 生效，也不能让它没反应。
    """
    try:
        subprocess.Popen(
            [sys.executable, os.path.realpath(__file__), "settle", str(seq)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:                                     # noqa: BLE001
        log("settle 起不来（%s），同步敲" % e)
        state["pending"] = None
        act_tap(state)


def _settle_delay() -> None:
    """单击的等待时长。抽出来是为了测试里能替换成不睡。"""
    time.sleep(DOUBLE_MS / 1000.0)


def act_tap(state: dict) -> None:
    """开 / 关。方向从设备现算——连按两下就是 开→关→开。"""
    st = status()
    power = st.get("power")
    if power == "on":
        target = False
    elif power == "off":
        target = True
    else:
        # 读不到就想开灯：这是唯一一个"猜错了也不心疼"的方向。
        log("tap: 电源未知（%r），按开灯处理" % (power,))
        target = True
    code = set_power(target)
    # 顺手把基数拉回设备真值：按一下是"我开始用这盏灯了"的动作，
    # 在手机上改过亮度之后，第一下转动才不会跳。
    dev = _as_int(st.get("brightness"))
    if dev is not None:
        state["bri"] = dev
    log("tap %s code=%s" % ("on" if target else "off", code))


def act_hold(state: dict) -> None:
    """长按：切档。**不碰电源**——长按是"换个东西调"，不是"开关"。"""
    st = status()
    mode = MODE_BRI if state["mode"] == MODE_COL else MODE_COL
    state["mode"] = mode
    code = _post_var("lamp_mode", mode)
    if mode == MODE_COL:
        # 进配色档时把索引对齐到设备当前色，第一下转动才是"下一个"。
        i = _color_index(st)
        if i is not None:
            state["i"] = i
    log("hold → %s var=%s" % (mode, code))


def act_rot(state: dict, sign: int) -> None:
    """转一格。`sign` = +1 右 / -1 左。"""
    st = status()
    if state["mode"] == MODE_COL:
        # 基数和亮度同一条规矩：**转动信自己记的**（本回合刚写下去的数），
        # 没有才问设备。每次转都去问设备看着更"实时"，但设备回读要一次
        # RPC，快转时两次读可能拿到同一个旧值——那就是 v56 修掉的丢步。
        i = state.get("i")
        if i is None:
            i = _color_index(st)
        if i is None:
            # 当前不是预设色（在别处调过），又没有可用的下标：顺着方向落在
            # 最近的那一头。落到 0 的话，左转会先"往回走"一整圈，手感是错的。
            i = 0 if sign > 0 else len(PALETTE) - 1
        else:
            i = (i + sign) % len(PALETTE)
        code = set_color(i)
        state["i"] = i
        log("rot col → %s code=%s" % (PALETTE[i][0], code))
    else:
        value = max(0, min(255, _bri_base(state, st) + sign * STEP))
        code = set_bri(value)
        state["bri"] = value
        log("rot bri → %d code=%s" % (value, code))

    # 顺手点亮：灯黑着还转，屏上一片黑，读起来就是"这颗键坏了"。
    # **排在写值之后**：反过来会先以旧值亮一帧再跳到新值，暗处看得见那一下闪。
    if st.get("power") != "on":
        set_power(True)


COMMANDS = {"down", "up", "tap", "rot", "settle", "status"}


def show_status() -> None:
    """诊断用：把"面板记的"和"灯上真有的"并排打出来。

    这两份会不一致（在手机上改过亮度、长按没写进去变量），而屏上只会
    表现成一个不动的数字。要查的时候一眼看到差在哪。
    """
    state = load()
    st = status()
    print("面板  mode=%s bri=%s i=%s" % (state["mode"], state["bri"], state["i"]))
    print("设备  power=%s bri=%s color=%s effect=%s"
          % (st.get("power"), st.get("brightness"),
             st.get("color"), st.get("effect")))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in COMMANDS:
        print("用法: lamp.py {down|up|tap|rot L|R|settle N|status}")
        return 0
    if argv[0] == "status":
        show_status()
        return 0
    cmd, rest = argv[0], argv[1:]
    token = (rest[0] if rest else "R").lower()
    sign = -1 if token in ("l", "left", "-1") else 1

    # 睡眠必须在拿锁之前：`settle` 是后台起的，睡在锁里会把下一次按键
    # 堵 320ms，连按时第二下就赶不上双击窗口了。
    if cmd == "settle":
        _settle_delay()

    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    state = None
    with open(STATE + ".lock", "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = load()
            if cmd == "down":
                act_down(state)
            elif cmd == "up":
                act_up(state)
            elif cmd == "tap":
                act_tap(state)
            elif cmd == "rot":
                act_rot(state, sign)
            elif cmd == "settle":
                act_settle(state, rest[0] if rest else 0)
        finally:
            if state is not None:
                save(state)
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
