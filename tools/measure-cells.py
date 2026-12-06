#!/usr/bin/env python3
"""量格子：把 `Cell` 按真实尺寸渲染，逐行找墨迹带 —— 字号和基线用数字说。

为什么需要它
------------
「这十个方块里字体大小不一样」「中间那排的字偏小」这类问题，**看代码看不
出来**（`fs(34, 46)` 和 `fs(29, 38)` 都只是数字），看虚拟面板也看不出来
（它把 112×112 画成 288×288），看 3 倍样张能看出来但说不清差多少。这里
把每个格子画成 112px × 4 倍、截图、再用 PIL 逐行找"和底色不同的像素"，
得到每一段文字的墨迹起止——于是"值都在 40–65"是一句可验证的话。

用法
----
    python3 tools/measure-cells.py             # 量默认那几格（MAC 页代表）
    python3 tools/measure-cells.py --png x.png # 顺便留一张图

输出（单位是 112px 格子的逻辑像素）：

    CPU    y10.8–20.2 | y40.2–64.5 | y81.2–97.0

三段分别是标签带、主值、条/波形。两格的主值起止相同 = 同一档字号、同一条
基线。要量别的格子，改下面 `CASES`（字段和 `Cell` 一致，`bar` 给 0–100）。

依赖：Pillow（`pip install pillow`）+ 本仓库的 `tools/cdp.py`（headless Chrome）。
"""
from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from panel.core.spark import render as spark_render  # noqa: E402
from panel.core.theme import NEON               # noqa: E402
from panel.preview import _layer_html          # noqa: E402
from panel.widgets.cell import Cell, bar_text  # noqa: E402

SCALE = 4          # 112 × 4 = 448px 一格，够分辨 1px 的基线差
CELL = 112
W = H = CELL * SCALE
GAP = 8
OUT_HTML = "/tmp/measure-cells.html"
OUT_PNG = "/tmp/measure-cells.png"

#: 波形样例**不手抄字符串**：列数由 `spark.COLS` 定，抄一份 12 个的旧串
#: 就会量出"图没铺满"这种假问题。给一串字节/秒，让算法自己出字符——
#: 顺便也验证了它铺满 107.52px 时有没有超宽。
_SPARK_DEMO = [v * 1024 for v in
               (200, 520, 310, 900, 1400, 2200, 1200, 700, 300, 200,
                500, 800, 600, 400, 200, 300, 500, 900, 600, 400)]
_SPARK_HI, _SPARK_LO = spark_render(_SPARK_DEMO)

#: 默认量这几格：有条的、有副行的、有波形的各一，外加一格无图的对照。
#: `bar` 给百分比（和真机上 `bar_text()` 的入参同义），脚本里换成表达式。
CASES = [
    dict(label="CPU", unit="%", value="44", mode="bar", bar="44"),
    dict(label="CPU温", unit="°C", value="81", mode="bar", bar="73"),
    dict(label="负载", value="9.5", sub="5分 9.6"),
    dict(label="下行", unit="B/s", value="27K", mode="spark",
         spark=_SPARK_LO, spark_hi=_SPARK_HI),
    dict(label="GPU温", unit="°C", value="73", mode="bar", bar="57"),
]


def render(cases, png=OUT_PNG):
    parts = []
    for i, kw in enumerate(cases):
        layers = [l for l in Cell(**kw).render(NEON).build()["layers"]
                  if l.get("type") != "canvas"]
        inner = "".join(_layer_html(l, (W, H)) for l in layers)
        parts.append('<div class="cell" style="left:%dpx;top:0">%s</div>'
                     % (i * (W + GAP), inner))
    html = ("<!DOCTYPE html><html><head><meta charset='utf-8'><style>"
            "body{margin:0;padding:0;background:#000}"
            ".cell{position:absolute;width:%dpx;height:%dpx;overflow:hidden;"
            "border-radius:%dpx}</style></head><body>%s</body></html>"
            % (W, H, 12 * SCALE, "".join(parts)))
    open(OUT_HTML, "w").write(html)
    subprocess.run([sys.executable, "tools/cdp.py", "file://" + OUT_HTML, png],
                   cwd=ROOT, env={**os.environ,
                                  "CDP_SIZE": "%dx%d" % (len(cases) * (W + GAP), H),
                                  "CDP_FULL": "1"},
                   check=True, capture_output=True)


def bands(cases, png=OUT_PNG):
    from PIL import Image

    im = Image.open(png).convert("RGB")
    out = []
    for i, kw in enumerate(cases):
        cell = im.crop((i * (W + GAP), 0, i * (W + GAP) + W, H))
        px = cell.load()
        # 底色取众数：圆角那几个像素是页面底色，"取样角上的点"量不到真底色。
        bg = max(cell.getcolors(1 << 20), key=lambda c: c[0])[1]
        ink_rows = []
        for y in range(H):
            hit = 0
            # 只扫中间 12%–88%：两端是圆角，圆角露出的页面底色会被当成墨迹。
            for x in range(int(W * 0.12), int(W * 0.88), 2):
                r, g, b = px[x, y]
                if (abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > 60
                        and max(r, g, b) > 24):
                    hit += 1
            ink_rows.append(hit)
        found, start = [], None
        for y, n in enumerate(ink_rows):
            if n and start is None:
                start = y
            elif not n and start is not None:
                found.append((start, y - 1))
                start = None
        if start is not None:
            found.append((start, H - 1))
        # 间距小于 3/4 像素的带合并（同一个字的上下沿）
        merged = []
        for s, e in found:
            if merged and s - merged[-1][1] <= 3 * SCALE // 4:
                merged[-1] = (merged[-1][0], e)
            else:
                merged.append((s, e))
        out.append((kw.get("label", "?"),
                    [(round(s / SCALE, 1), round(e / SCALE, 1)) for s, e in merged]))
    return out


def main(argv) -> int:
    png = OUT_PNG
    if "--png" in argv:
        png = argv[argv.index("--png") + 1]
    cases = []
    for kw in CASES:
        kw = dict(kw)
        if "bar" in kw:
            kw["bar"] = bar_text(kw["bar"])
        cases.append(kw)
    render(cases, png)
    print("图：%s" % png)
    for label, bs in bands(cases, png):
        print("%-6s" % label,
              " | ".join("y%.1f–%.1f" % b for b in bs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
