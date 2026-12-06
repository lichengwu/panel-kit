#!/usr/bin/env python3
"""按当前状态给格子重新上色——**不重启 Companion**。

为什么会有这个东西
------------------
从 v17 到 v53，状态变色只有一条路：构建期把颜色写死进图层，状态一变就
换一批控件 id、重写库、重启 App。代价是每次变色黑屏两三秒，而 CPU 温度
在 75°C 那条线上来回跳，于是"设备时不时重启"。

2026-11-23 在 Companion 5.1 的源码里找到另一条：

    POST /api/location/<页>/<行>/<列>/style  {"bgcolor": ..., "color": ...}
    → ServiceApi.getControl().setStyleFields(diff)
    → LayeredButtonStyleEditor.updateFromLegacyProperties()
    → elementConversionCache.delete(id) + commitChange(true)   ← 重绘

它**主动删渲染缓存再触发重绘**，所以颜色当场就变。这个口子一直开着
（`options.canModifyStyleInApis` 我们从 v17 就写的 `true`），只是没人用。

前提只有一个：图层必须有合法的 `usage`（`auto` / `color` / `text`），
否则 Companion 找不到要改哪一层，静默返回 false、HTTP 照样回 `ok`。
构建期已经保证：主题底色 `auto`、淡染层 `wash` 是 `color`、小标题是
第一个 text。

这个脚本干的事
--------------
    1. 读 tint-map.json（`panel apply` 导出的"坐标 → 指标"）
    2. 从 Companion 变量里读五个源的原始快照（**不自己拉数据**）
    3. 用同一套 `status.Metric` 门槛和死区算档位
    4. 跟上一拍推的颜色比，只对**变了的**格子发请求
    5. 零重启、零黑屏

为什么读变量而不是自己拉数据
----------------------------
拉数据是触发器的事（`trigger:net-poll` 每 5 秒、`trigger:nas-poll` 每 30 秒
走 SSH）。染色只需要"现在该是什么色"，那是本地变量里现成的。自己再拉一遍
等于把四个源翻倍，而且 nasstat 走 SSH 要一两秒，染色器会被它拖死。

为什么要有死区
--------------
不重启不等于不会闪。CPU 卡在 70% 那条线上来回跳，每跳一次底色变一次，
比黑屏还难受。`Status(snap, prev)` 的 Schmitt 触发器原样搬过来：升档要把
门槛推远 5%，降档要退回 5% 才算。

为什么 Companion 重启后要全量重推
---------------------------------
**改色是会落库的**（2026-11-23 复核：POST 之后 0.6 秒去读 `controls` 表，
`wash` 已经是新颜色）。v54 当时记的"不落库"是错的——那时 wash 图层的
`usage` 还拼错成 `automatic`，改色其实一直没生效，当然也就没写盘。

所以进程重起本身**不会**把颜色冲掉。真正会冲掉它的是 `panel apply`：
每次装配都按主题重写图层颜色。而 apply 前后 Companion 必然换进程，于是
"pid 变了"正好等于"库里的颜色刚被重置"——只按 pid 推一次就够。

反过来说也有个风险：染色器要是停了，库里的红会**一直留着**。兜底是
`scripts/panel-repaint.sh` 每 5 分钟无条件全量重推一遍（它推的是"现在
真正的状态"，所以顺带自愈）。

用法
----
    scripts/tint.py                 # 增量（给触发器每 5 秒跑）
    scripts/tint.py --all           # 全量重推（调试、或怀疑失同步）
    scripts/tint.py --dry-run -v    # 只说要推什么，不发请求
    scripts/tint.py --db <库>       # 换一个 Companion 实例（测试用）

退出码
------
    0  正常（有没有推都一样）
    2  环境不对（找不到染色表、Companion 不在跑）
    3  Companion 回了非 200（多半是版本不匹配，染色这是锦上添花，不重试）
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys

# 运行期脚本的模块加载器全仓只有一份（见 scripts/_bootstrap.py 头注）。
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import _bootstrap  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

S = importlib.import_module("panel.core.status")  # noqa: E402



_http = _bootstrap.load_http()


_site = _bootstrap.load_site()
STATE_DIR = _site.CACHE_DIR
MAP_FILE = os.path.join(STATE_DIR, "tint-map.json")
STATE_FILE = os.path.join(STATE_DIR, "tint-state.json")

#: 源 → 触发器写进来那份原始 JSON 的变量名（见 `companion/scripts/add-*-poller.py`）。
def _snap_vars():
    """源 → 原始变量名。从场景注册表推导，不写死（v65）。

    约定：数据源变量叫 `<场景id>_raw`（各场景 vars() 里声明）。
    没有 metrics 的场景（如 bambu）不参与染色，不进这张表。
    """
    SCENES = importlib.import_module("panel.scenes").SCENES
    return {sc.id: sc.id + "_raw" for sc in SCENES if sc.metrics()}


SNAP_VARS = _snap_vars()


# ----------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------

def _request(base: str, path: str, body=None, timeout: float = 4.0):
    """发一个请求。返回 (状态码, 文本)。连不上时返回 (0, 原因)。

    实现共享自 `scripts/n4http.py`：绕代理那条坑全仓库只写一份，
    opener 也是进程级共享的（原来每次请求都 build 一个——这脚本
    每 5 秒一轮、一轮至少 5 个请求，等于每 5 秒白建 5 个）。
    """
    return _http.request(base.rstrip("/") + path, data=body, timeout=timeout)


def snapshots(base: str, verbose: bool = False) -> dict:
    """从 Companion 变量里取五个源的快照。取不到的源直接不进字典——
    `Status` 会把它们按"沿用上一代"处理，和 `live()` 断源时的行为一致。
    """
    out = {}
    for src, name in SNAP_VARS.items():
        got = variable(base, name, {})
        if got is None:
            if verbose:
                print("  ! %-4s 取不到 %s" % (src, name))
            continue
        if isinstance(got, dict) and got:
            out[src] = got
        elif verbose:
            print("  ! %-4s %s 是空对象（触发器还没跑过？）" % (src, name))
    return out


def variable(base: str, name: str, cache: dict):
    """读一个 Companion 变量的 JSON 值，**一轮运行内只读一次**。

    和 `snapshots()` 的区别是它不认识"源"：开关探针要读的是 `bambu_raw`
    这种和指标等级无关的变量（打印机状态不参与 `status.METRICS`）。
    缓存按变量名，因为两台打印机读的是同一份 `bambu_raw`——不缓存就是
    每 5 秒多一次 HTTP。
    """
    if name in cache:
        return cache[name]
    code, text = _request(base, "/api/custom-variable/%s/value" % name)
    data = None
    if code != 200 or not text.strip():
        data = None
    else:
        try:
            data = json.loads(text)
        except ValueError:
            # 变量可能被写成裸字符串（`net_raw` 如果被 jsonpath 覆盖过）。
            data = None
    cache[name] = data
    return data


def dig(data, path):
    """按 `["p1s", "lid"]` 往下钻。任一层不对就返回 None。"""
    cur = data
    for part in path or ():
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def switch_on(probe: dict, data) -> "bool | None":
    """这个开关现在开着吗。`None` = 取不到字段，**不知道**（不是"关"）。

    必须区分第三种结果：打印机离线时 `bambu_raw` 里没有 `lid`，这时候
    报"关"会把一格亮着的灯洗白——和断源时把整屏洗成正常是同一种错。
    """
    value = dig(data, probe.get("path"))
    if value is None:
        return None
    return str(value).strip() in tuple(probe.get("on") or ())


# ----------------------------------------------------------------------
# 档位 → 颜色
# ----------------------------------------------------------------------

def _prev_levels(saved: dict) -> dict:
    """状态文件里的 `{"net.cpu": 1}` → `{("net","cpu"): 1}`。"""
    out = {}
    for name, level in (saved or {}).items():
        if "." not in name:
            continue
        src, key = name.split(".", 1)
        if isinstance(level, int):
            out[(src, key)] = level
    return out


def _register_scene_metrics():
    """把各场景的指标注册进 status（和 panel assemble 同一条路）。

    v65 去场景化后内核不自带指标；tint 是独立进程，得自己注册一遍。
    场景列表从 SCENES 读——加场景不用改这里。
    """
    SCENES = importlib.import_module("panel.scenes").SCENES
    S.reset_registry()
    for sc in SCENES:
        src = sc.sources()
        S.register(sc.metrics(),
                   cgi={sc.id: src["cgi"]} if "cgi" in src else None,
                   local={sc.id: src["local"]} if "local" in src else None)


_register_scene_metrics()


def known_metric(metric: str) -> bool:
    """这条口径在 `status.METRICS` 里登记过吗。

    必须查：`Status.level()` 对没登记的 `(src, key)` **静默返回正常**
    （`_cls.get(..., OK)`）。不拦的话，一个拼错的指标名会让那格永远
    停在"正常色"——而屏上看起来只是"这格不灵"，没有任何报错。
    """
    if metric == S.HOME_SRC:
        return True
    if "." in metric:
        src, key = metric.split(".", 1)
        return (src, key) in S._BY_KEY
    return any(m.src == metric for m in S.METRICS)


def level_of(st, metric: str) -> int:
    """一条染色口径现在落在哪一档。

    三种写法，靠点号分：
        net.cpu   单条指标
        net       整个源（首页领域格，取这个源里最严重的）
        home      首页哨兵（所有源里最严重、且只算 `Metric.home` 的）
    """
    if metric == S.HOME_SRC:
        return st.worst()
    if "." in metric:
        src, key = metric.split(".", 1)
        return st.level(src, key)
    return st.source_level(metric)


def color_for(info: dict, level: int, tokens: dict):
    """这一格在 `level` 档该长什么样：`(wash 色, label 色)`。

    wash 是那层 13% 的淡染，label 是小标题。两个都是"改色端点"能命中的
    图层（分别是第一个 `usage=color` 的 box、第一个 text）。

    正常档返回的就是构建期那两个值本身——推它们等于"抹回原样"，
    不需要染色器知道主题长什么样。
    """
    if level <= 0:
        return info.get("wash"), info.get("label")
    return tokens.get("err" if level >= 2 else "warn"), \
        tokens.get("err" if level >= 2 else "warn")


# ----------------------------------------------------------------------
# 状态文件
# ----------------------------------------------------------------------

def load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(data: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, STATE_FILE)


def companion_pid():
    """当前 Companion 主进程的 pid。取不到就是 None。

    只为一件事存在：**`panel apply` 会把图层颜色重写回主题基准色**，而
    apply 前后 Companion 必然换进程。pid 变了就是这个信号——这一轮要全量
    重推，否则"上次推过红色"这条记录会让它以为屏上已经是红的。

    （改色本身会落库，单纯的重启不会丢颜色，见模块头。）
    """
    try:
        out = subprocess.run(["pgrep", "-f", "MacOS/Companion"],
                             capture_output=True, timeout=4)
        pids = [p for p in out.stdout.decode().split() if p.isdigit()]
        return int(pids[0]) if pids else None
    except Exception:                                   # noqa: BLE001
        return None


# ----------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------

def run(base: str, *, force_all: bool = False, dry_run: bool = False,
        verbose: bool = False) -> int:
    try:
        with open(MAP_FILE, encoding="utf-8") as f:
            tmap = json.load(f)
    except (OSError, ValueError) as e:
        print("读不到染色表 %s：%s（先跑一次 panel apply）" % (MAP_FILE, e))
        return 2

    cells = tmap.get("cells") or {}
    tokens = tmap.get("tokens") or {}
    if not cells:
        print("染色表是空的（这一版面板没有登记任何指标）")
        return 0

    vcache: dict = {}
    snap = snapshots(base, verbose=verbose)
    has_switch = any((c or {}).get("kind") == "switch" for c in cells.values())
    if not snap and not has_switch:
        print("五个源一个都没读到，Companion 在跑吗？（%s）" % base)
        return 2

    saved = load_state()
    st = S.Status(snap, _prev_levels(saved.get("levels") or {}))

    pid = companion_pid()
    restarted = bool(pid) and saved.get("pid") != pid
    push_all = force_all or restarted or not saved.get("colors")
    if verbose and restarted:
        print("  * Companion 换过进程（%s → %s），本轮全量重推"
              % (saved.get("pid"), pid))

    before = saved.get("colors") or {}
    after = {}
    pushed = 0
    failed = 0

    for coord, info in sorted(cells.items()):
        if info.get("kind") == "switch":
            plan = _switch_plan(base, info, vcache, verbose)
            if plan is None:
                # 读不到字段（打印机离线、HA 没回话）：**不动**。
                # 洗成"关"等于把一格亮着的灯凭空关掉，比不更新更糟。
                continue
            color = plan["on"] if plan["open"] else plan["off"]
            if color is None:
                continue
            after[coord] = {"wash": color}
            old = before.get(coord) or {}
            if not push_all and old.get("wash") == color:
                continue
            if verbose:
                print("  %s  %s → %s  #%06x"
                      % (coord, "开" if plan["open"] else "关",
                         "亮" if plan["open"] else "常色", color))
            if dry_run:
                pushed += 1
                continue
            if _push(base, coord, {"bgcolor": "#%06x" % color}, verbose):
                pushed += 1
            else:
                failed += 1
            continue

        metric = info.get("metric") or ""
        if not known_metric(metric):
            if verbose:
                print("  ! %s 的指标 %r 没在 status.METRICS 里登记，跳过"
                      % (coord, metric))
            continue
        lv = level_of(st, metric)
        wash, label = color_for(info, lv, tokens)
        if wash is None:
            continue
        after[coord] = {"wash": wash, "label": label}

        old = before.get(coord) or {}
        if not push_all and old.get("wash") == wash and old.get("label") == label:
            continue

        if verbose:
            print("  %s  %s → 档 %d  %s%s"
                  % (coord, metric, lv,
                     "#%06x" % wash, "" if label is None else " / #%06x" % label))
        if dry_run:
            pushed += 1
            continue

        body = {"bgcolor": "#%06x" % wash}
        if label is not None:
            body["color"] = "#%06x" % label
        if _push(base, coord, body, verbose):
            pushed += 1
        else:
            failed += 1

    # dry-run 不写状态：它一个请求都没发，把"已推过"记下来，下一轮真实运行
    # 就会以为屏上已经是这个色 —— 于是调试完那一次真正的染色被跳过。
    if not dry_run:
        save_state({
            "pid": pid,
            "at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
            "levels": st.levels(),
            "colors": after,
        })

    if verbose or pushed or failed:
        print("染色 %d 格，失败 %d 格（共 %d 格参与）"
              % (pushed, failed, len(after)))
    return 0 if failed == 0 else 3


def _switch_plan(base: str, info: dict, vcache: dict, verbose: bool):
    """一个开关格这一轮该怎么画：`{"open": bool, "on": 色, "off": 色}`。

    取不到变量 / 取不到字段时返回 `None`——调用方据此**跳过**这一格。
    """
    probe = info.get("switch") or {}
    name = probe.get("var") or ""
    if not name:
        return None
    data = variable(base, name, vcache)
    if data is None:
        if verbose:
            print("  ! 开关读不到变量 %s，这一格保持原样" % name)
        return None
    state = switch_on(probe, data)
    if state is None:
        if verbose:
            print("  ! %s 里没有 %s，这一格保持原样"
                  % (name, ".".join(probe.get("path") or [])))
        return None
    return {"open": state, "on": info.get("on"), "off": info.get("off")}


def _push(base: str, coord: str, body: dict, verbose: bool = False) -> bool:
    """把一格的颜色推上去。一格失败不放弃整轮：可能是那一格刚被重建、
    坐标暂时没有控件——下一个 5 秒会再试。"""
    page, row, col = coord.split("/")
    code, text = _request(base, "/api/location/%s/%s/%s/style" % (page, row, col),
                          body=body)
    if code == 200:
        return True
    if verbose:
        print("  ! %s 推送失败 HTTP %s %s" % (coord, code, text[:60]))
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="按状态给面板染色，不重启")
    ap.add_argument("--base", default="http://127.0.0.1:8000",
                    help="Companion 的地址（默认本机 8000）")
    ap.add_argument("--all", action="store_true",
                    help="不管有没有变化，全量重推一遍")
    ap.add_argument("--dry-run", action="store_true", help="只说，不发请求")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    return run(a.base, force_all=a.all, dry_run=a.dry_run, verbose=a.verbose)


if __name__ == "__main__":
    sys.exit(main())
