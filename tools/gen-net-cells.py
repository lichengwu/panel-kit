#!/usr/bin/env python3
"""生成 `docs/shots/net-v42.png`：NET 页十格 × 活数据样张。

为什么需要这张图
----------------
格子的排版问题（标签被截断、数字换行、条和值不对齐、两根波形并排时谁高谁低）
在**代码里看不出来**——`scene.py` 里那是一行 `Slot(spec.trend(...))`，一个
Emoji 都看不见。只有按真实尺寸渲染一遍才看得见。

虚拟面板也不行：它把每个 112×112 的键画成别的比例，字随框放大，任何字号
都不会换行。那地方适合验"颜色和语义"，不适合验"排得下排不下"。

用法：
    python3 tools/gen-net-cells.py && \
      CDP_SIZE=2400x560 CDP_FULL=1 python3 tools/cdp.py \
      file:///tmp/netsrc.html docs/shots/net-v42.png

数据是**活的**：每次运行都拉一次 `netpanel.cgi`，图上的数字就是当时的路由。
颜色也是活的：过线的格子（比如 GitHub 晚高峰 160ms）会按 `status.py` 的
门槛自己染成 warn，所以这张图顺带能看到"淡染"长什么样。

和 `gen-mac-cells.py` 的关系
---------------------------
照着那份写的，同样的三段：`sample()` 取活数据、`cases()` 定内容、
`check()` 把样张跟 `Net.page()` 逐格比对（label + mode）。比对不是洁癖：
v28 就是样张抄漏了一个 `mode`、画成 40px 而真页面 29px，两张图对不上。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from panel.core.status import Status  # noqa: E402
from panel.preview import _layer_html  # noqa: E402
from panel.widgets import spec  # noqa: E402

OUT_HTML = "/tmp/netsrc.html"
CELL = 112
SCALE = 3          # 3 倍：一个格子在屏幕上 336px，够看清 13px 标签的细节

#: 路由地址。和 `panel.core.status._router()` 的兜底一致；只给样张用，
#: 真运行走 `instances` 表里的连接配置。
from panel.core import site as _site  # noqa: E402

ROUTER = os.environ.get("ROUTER", "http://" + str(_site.get("router.host") or ""))
FEED = "/cgi-bin/netpanel.cgi"


def sample() -> dict:
    """拉一次 netpanel。拉不到就用空 dict——这本身也是一种降级测试。"""
    try:
        # `--noproxy` 等价物：内网请求必须绕开环境代理，否则拿到的是 502，
        # 而 502 的 body 是 HTML，json 解析会报一个和网络无关的错。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(ROUTER + FEED, timeout=8) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:                                    # noqa: BLE001
        return {}


def bar(value, lo: float = 0.0, hi: float = 100.0) -> str:
    """段条。真机上由 `bar_text()` 生成表达式，这里按当前值直接画。

    量程必须和场景一致——温度传 `TEMP_RANGE`，延迟传 `LAT_RANGE`。
    """
    try:
        pct = (float(value) - lo) / (hi - lo) * 100
    except (TypeError, ValueError):
        return "\u3000" * 6
    n = max(0, min(6, round(pct / 100 * 6)))
    return "█" * n + "\u3000" * (6 - n)


def cases(d: dict) -> list:
    """十格的样张内容。**形状从 `spec` 取**，颜色和判词从真门槛取。

    顺序必须和 `Net.page()` 完全一致（`check()` 会逐格比对）：
        公网↓ 公网↑ 内网↓ 内网↑ 内网延迟 ‖ GitHub CPU 温度 WAN 连接
    """
    g = d.get
    st = Status({"net": d} if d else {})

    def unit(key, default="%"):
        return st.label("net", key) or default

    def tone(key, default="fg"):
        return st.tone("net", key) or default

    return [
        # 第一排：通不通 → 累不累 → 出网 → 出国
        {"label": "WAN", "value": g("wan_state", "–"), "sub": g("wan_ip", "–"),
             "tone": tone("wan_state"), "tint": st.tint("net", "wan_state")},
        {"label": "CPU", "unit": unit("cpu"), "value": g("cpu", "–"), "mode": "bar",
             "bar": bar(g("cpu", 0)), "tone": tone("cpu"), "tint": st.tint("net", "cpu")},
        {"label": "公网 ↓", "unit": "b/s", "value": g("down", "–"), "mode": "spark",
             "spark": g("spark_dn", ""), "spark_hi": g("spark_dn_hi", ""), "tone": "rx"},
        {"label": "公网 ↑", "unit": "b/s", "value": g("up", "–"), "mode": "spark",
             "spark": g("spark_up", ""), "spark_hi": g("spark_up_hi", ""), "tone": "tx"},
        {"label": "GitHub", "unit": unit("lat_gh", "ms"), "value": g("lat_gh", "—"),
             "sub": "{}% 丢包".format(g("loss_gh", "–")),
             "tone": tone("lat_gh"), "tint": st.tint("net", "lat_gh")},
        # 第二排：连接表 → 热量 → 家里
        {"label": "连接", "unit": unit("conns_pct", "条"), "value": g("conns", "–"),
             "mode": "bar", "bar": bar(g("conns_pct", 0)),
             "tone": tone("conns_pct"), "tint": st.tint("net", "conns_pct")},
        {"label": "温度", "unit": unit("temp", "°C"), "value": g("temp", "–"), "mode": "bar",
             "bar": bar(g("temp", 0), *spec.TEMP_RANGE),
             "tone": tone("temp"), "tint": st.tint("net", "temp")},
        {"label": "内网", "unit": "b/s", "value": g("lan_down", "–"), "mode": "spark",
             "spark": g("lan_dn", ""), "spark_hi": g("lan_dn_hi", ""), "tone": "rx"},
        {"label": "内网延迟", "unit": unit("lat_lan", "ms"), "value": g("lat_lan", "—"),
             "sub": "{}% 丢包".format(g("loss_lan", "–")),
             "tone": tone("lat_lan"), "tint": st.tint("net", "lat_lan")},
        {"label": "主机", "unit": "台", "value": g("hosts", "–"),
             "sub": "租约 {}".format(g("leases", "–"))},
    ]


def check(cases: list) -> None:
    """样张的十格必须和 `Net.page()` 的十格一一对上（label + mode）。

    `mode` 决定字号：样张和真页面 mode 不一致时，样张会**看起来没问题**
    而真机是另一个样子——v28 的 `GPU温` 就是这么漏的。
    """
    from panel.scenes.net.scene import NET

    class _Ctx:
        def verdict(self, src, key, unit="%"):
            return unit

        def tone(self, *a):
            return "fg"

        def tint(self, *a):
            return ""

        def dot(self, *a):
            return "ok"

    real = [(s.widget.label, s.widget.mode) for s in NET.page(_Ctx()).slots()]
    mine = [(c.get("label", ""), c.get("mode", "read")) for c in cases]
    if real != mine:
        for i, (a, b) in enumerate(zip(real, mine), 1):
            if a != b:
                raise SystemExit("样张第 %d 格对不上：真页面 %s，样张 %s" % (i, a, b))  # noqa: UP031
        raise SystemExit("格数对不上：真页面 %d，样张 %d" % (len(real), len(mine)))  # noqa: UP031


def cell_html(kw: dict, t) -> str:
    w = h = CELL * SCALE
    from panel.widgets.cell import Cell
    layers = [l for l in Cell(**kw).render(t).build()["layers"]
              if l.get("type") != "canvas"]
    inner = "".join(_layer_html(l, (w, h)) for l in layers)
    note = kw.get("sub") or (kw.get("bar") or "").replace("\u3000", "·") or ""
    return ('<figure><div class="cell" style="width:%dpx;height:%dpx">%s</div>'  # noqa: UP031
            '<figcaption>%s%s</figcaption></figure>'
            % (w, h, inner, kw.get("label", ""),
               (" · " + note) if note else ""))


HEAD = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">  # noqa: UP031
<title>NET 页十格 · v45</title><style>
body{margin:0;padding:28px 30px 24px;background:#0b0e13;color:#c9d1d9;
     font:13px/1.55 -apple-system,'PingFang SC',sans-serif}
h1{font-size:18px;font-weight:600;margin:0 0 4px}
.lead{color:#8b949e;margin:0 0 8px;font-size:12.5px;max-width:1760px}
.row{display:grid;grid-template-columns:repeat(5,%dpx);gap:16px;margin:0 0 22px}
figure{margin:0}
figcaption{margin-top:6px;font-size:11px;color:#6e7681}
.cell{position:relative;overflow:hidden;border-radius:11px}
.sep{color:#484f58;font-size:11.5px;margin:0 0 10px;letter-spacing:.04em}
</style></head><body>
""" % (CELL * SCALE)


def main() -> int:
    d = sample()
    cs = cases(d)
    check(cs)

    from panel.core.theme import NEON
    rows = ("".join(cell_html(c, NEON) for c in cs[:5]),
            "".join(cell_html(c, NEON) for c in cs[5:]))

    html = HEAD + """<h1>NET 页十格（v45）</h1>
<p class="lead">纵向成对：第 1 列管网络层状态（WAN / 连接），第 2 列管路由负载
（CPU / 温度），第 3-5 列上排<b>看外面</b>（公网一对 + GitHub）、下排<b>看家里</b>
（内网 + 内网延迟 + 主机）。内网只有一个数、不带箭头——所有 LAN 口求和的口径下
上下行必然相等，那是同一批字节的两个视角。</p>
<p class="sep">数据取于 {} · 公网取 pppoe-wan 网口差分（和路由器后台同源），
内网是 LAN 物理口求和减去公网那一份（桥的计数器不计转发帧，见 docs §5.20）</p>
<div class="row">{}</div>
<div class="row">{}</div>
</body></html>""".format(d.get("ts", "–"), rows[0], rows[1])

    open(OUT_HTML, "w", encoding="utf-8").write(html)
    print("ok", OUT_HTML, len(html), "bytes")
    print("  ts={} WAN {} 公网 {}/{} 内网 {} GitHub {}ms 内网 {}ms CPU {}% 温 {}°C 连 {}".format(d.get("ts"), d.get("wan_state"), d.get("down"), d.get("up"),
             d.get("lan_down"), d.get("lat_gh"),
             d.get("lat_lan"), d.get("cpu"), d.get("temp"), d.get("conns")))
    return 0


if __name__ == "__main__":
    sys.exit(main())