#!/usr/bin/env python3
"""生成 `docs/gallery/host.png`：HOST 页十格 × 当前真数据的样张。

为什么需要这张图
----------------
格子的排版问题（字号差一档、标签被截断、数字换行、条和值不对齐）在**代码里
看不出来**，在虚拟面板里也看不出来（它把 112×112 画成别的比例），只有按真实
尺寸渲染一遍才看得见。这张图就是"上机看一眼"的替代品。

用法：
    python3 tools/gen-mac-cells.py && \
      CDP_SIZE=1900x460 CDP_FULL=1 python3 tools/cdp.py \
      file:///tmp/cellsrc.html docs/gallery/host.png

数据是**活的**：每次运行都调一次 `macstat`，图上的数字就是当时机器的状态。
颜色也是活的：过线的格子（比如交换长期 85%）会按 `status.py` 的门槛
自己染成 warn —— 所以这张图顺带能看到"淡染"长什么样，不用另造一份告警样例。
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

Status = importlib.import_module("panel.core.status").Status        # noqa: E402
NEON = importlib.import_module("panel.core.theme").NEON            # noqa: E402
_layer_html = importlib.import_module("panel.preview")._layer_html  # noqa: E402
spec = importlib.import_module("panel.widgets.spec")                # noqa: E402

OUT_HTML = "/tmp/cellsrc.html"
CELL = 112
SCALE = 3          # 3 倍：一个格子在屏幕上 336px，够看清 13px 标签的细节


def sample() -> dict:
    """跑一次 macstat 拿当前值。跑不起来就用占位符——这本身也是一种降级测试。"""
    try:
        out = subprocess.run([os.path.expanduser("~/.local/bin/macstat")],
                             capture_output=True, text=True, timeout=10).stdout
        d = json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    if os.environ.get("SPARK_DEMO"):
        # 样张要展示**形状**，可这台机器大多数时间是安静的：直接拍一张，
        # 波形是一根平线，"柱子细了"这件事根本看不出来。所以给个开关，
        # 用一段合成曲线替换真实采样，并且在图注里写明（`SPARK_DEMO` 会
        # 传进 HTML 的 lead 段）。默认关闭——默认的样张必须是活数据。
        render = importlib.import_module("panel.core.spark").render
        dn = [0, 0, 2e6, 7e6, 11e6, 14e6, 15e6, 14e6, 13e6, 14e6,
              15e6, 12e6, 9e6, 6e6, 4e6, 2e6, 1e6, 3e5, 0, 0]
        up = [2.3e5, 2.9e5, 2.4e5, 3.1e5, 2.2e5, 2.5e5, 3.4e5, 2.3e5,
              2.4e5, 3.2e5, 2.2e5, 2.5e5, 2.4e5, 3.3e5, 2.3e5, 2.5e5,
              2.4e5, 3.1e5, 2.3e5, 2.5e5]
        d["dn"], d["up"] = "15M", "280K"
        d["spark_dn_hi"], d["spark_dn"] = render(dn)
        d["spark_up_hi"], d["spark_up"] = render(up)
    return d


def bar(value, lo: float = 0.0, hi: float = 100.0) -> str:
    """段条。真机上由 `bar_text()` 生成表达式，这里按当前值直接画。

    量程必须和 `spec.py` 里一致——所以温度那两格传的是 `TEMP_RANGE`。
    """
    try:
        pct = (float(value) - lo) / (hi - lo) * 100
    except (TypeError, ValueError):
        return "\u3000" * 6
    n = max(0, min(6, round(pct / 100 * 6)))
    return "█" * n + "\u3000" * (6 - n)


def cases(d: dict) -> list:
    """十格的样张内容。**形状从 `spec` 取**，颜色和判词从真门槛取。

    v30 及以前这里是手抄的 `Cell(...)`：v28 就抄漏过一个 `mode`，样张画成
    40px、真页面 29px，两张图对不上。现在形状走 `spec.meter/reading/trend`，
    和场景是同一份定义；`check()` 仍然逐个比对 label + mode，防的是"场景那边
    改了形状、样张没改"。
    """
    g = d.get
    st = Status({"host": d} if d else {})

    def unit(key, default="%"):
        return st.label("host", key) or default

    def tone(key, default="fg"):
        return st.tone("host", key) or default

    return [
        dict(label="CPU", unit=unit("cpu"), tone=tone("cpu"), tint=st.tint("host", "cpu"),
             value=g("cpu", "–"), mode="bar", bar=bar(g("cpu", "–"))),
        dict(label="CPU温", unit=unit("ct", "°C"), tone=tone("ct"),
             tint=st.tint("host", "ct"), value=g("ct", "–"), mode="bar",
             bar=bar(g("ct", "–"), *spec.TEMP_RANGE)),
        dict(label="GPU", unit=unit("gm"), tone=tone("gm"), tint=st.tint("host", "gm"),
             value=g("gm", "–"), mode="bar", bar=bar(g("gm", "–"))),
        dict(label="GPU温", unit=unit("gt", "°C"), tone=tone("gt"),
             tint=st.tint("host", "gt"), value=g("gt", "–"), mode="bar",
             bar=bar(g("gt", "–"), *spec.TEMP_RANGE)),
        dict(label="内存", unit=unit("mem"), tone=tone("mem"),
             tint=st.tint("host", "mem"), value=g("mem", "–"), mode="bar",
             bar=bar(g("mem", "–"))),
        dict(label="交换", unit=unit("swp"), tone=tone("swp"),
             tint=st.tint("host", "swp"), value=g("swp", "–"), mode="bar",
             bar=bar(g("swp", "–"))),
        dict(label="负载", value=g("l1", "–"), sub="5分 " + str(g("l5", "–"))),
        dict(label="风扇", value=g("fan", "–"), unit="转",
             sub="进程 " + str(g("prc", "–"))),
        dict(label="下行", unit="B/s", value=g("dn", "–"), mode="spark",
             spark=g("spark_dn", ""), spark_hi=g("spark_dn_hi", ""), tone="rx"),
        dict(label="上行", unit="B/s", value=g("up", "–"), mode="spark",
             spark=g("spark_up", ""), spark_hi=g("spark_up_hi", ""), tone="tx"),
    ]


def check(cases: list) -> None:
    """样张的十格必须和 `Host.page()` 的十格一一对上（label + mode）。

    不是洁癖：`mode` 决定字号，样张和真页面 mode 不一致时，样张会**看起来
    没问题**而真机是另一个样子——v28 的 `GPU温` 就是这么漏的。
    """
    HOST = importlib.import_module("panel.scenes.host.scene").HOST

    class _Ctx:
        def verdict(self, src, key, unit="%"):
            return unit

        def tone(self, *a):
            return "fg"

        def tint(self, *a):
            return ""

        def dot(self, *a):
            return "ok"

    # 真页面现在走 `spec`，返回的是 Cell/StatusCell；`mode` 一样读。
    real = [(s.widget.label, s.widget.mode) for s in HOST.page(_Ctx()).cells]
    mine = [(c.get("label", ""), c.get("mode", "read")) for c in cases]
    if real != mine:
        for i, (a, b) in enumerate(zip(real, mine), 1):
            if a != b:
                raise SystemExit("样张第 %d 格对不上：真页面 %s，样张 %s" % (i, a, b))
        raise SystemExit("格数对不上：真页面 %d，样张 %d" % (len(real), len(mine)))


def cell_html(kw: dict, t) -> str:
    w = h = CELL * SCALE
    Cell = importlib.import_module("panel.widgets.cell").Cell
    layers = [l for l in Cell(**kw).render(t).build()["layers"]
              if l.get("type") != "canvas"]
    inner = "".join(_layer_html(l, (w, h)) for l in layers)
    note = (kw.get("bar") or "").replace("\u3000", "·") or kw.get("sub") or kw.get("spark") or ""
    return ('<figure><div class="cell" style="width:%dpx;height:%dpx">%s</div>'
            '<figcaption>%s · %s</figcaption></figure>'
            % (w, h, inner, kw.get("label", ""), note))


HEAD = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>HOST 页十格 · v48</title><style>
body{margin:0;padding:28px 30px 24px;background:#0b0e13;color:#c9d1d9;
     font:13px/1.55 -apple-system,'PingFang SC',sans-serif}
h1{font-size:18px;font-weight:600;margin:0 0 4px}
.lead{color:#8b949e;margin:0 0 20px;font-size:12.5px;max-width:1180px}
.grid{display:grid;grid-template-columns:repeat(5,%dpx);gap:16px}
figure{margin:0}
figcaption{margin-top:6px;font-size:11px;color:#6e7681}
.cell{position:relative;overflow:hidden;border-radius:11px}
</style></head><body>
<h1>HOST 页 · 十格 · v48</h1>
<p class="lead">每一格都是同一副骨架：<b>标签带</b>（左名字、右单位或判词）、
<b>主值 34px 左对齐</b>、<b>第三层</b>（条 / 波形 / 注脚，三选一）。
占用和温度左右成对，四格都是"数字 + 条"；温度条的量程是 30–100°C，所以空闲时
条只有四分之一。过线的格子只靠<b>整格淡染</b>说话——v30 那道竖道删了。
数字是运行时真值，3 倍放大绘制%s。</p>
<div class="grid">%s</div></body></html>"""


def main() -> int:
    d = sample()
    cs = cases(d)
    check(cs)
    note = ("（<b>波形是示意</b>：SPARK_DEMO=1 用合成曲线，因为这台机器"
            "大多数时候没有流量，拍出来是一条平线）"
            if os.environ.get("SPARK_DEMO") else "")
    html = HEAD % (CELL * SCALE, note,
                   "".join(cell_html(k, NEON) for k in cs))
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(html)
    print("wrote %s（数据：cpu=%s ct=%s gm=%s gt=%s dn=%s up=%s）"
          % (OUT_HTML, d.get("cpu"), d.get("ct"), d.get("gm"),
             d.get("gt"), d.get("dn"), d.get("up")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
