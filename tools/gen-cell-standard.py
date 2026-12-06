#!/usr/bin/env python3
"""生成 `docs/shots/cell-standard.png`：格子标准的六格样张。

为什么值得一张图
----------------
`spec.py` 里写着"五种形状、四个颜色角色"，但那是文字。加格子的人真正要看的
是"这五种摆在一起长什么样、区别在哪"，尤其要看清三件事：

    ① 五个形状的骨架完全一致（标签带 / 主值 / 第三层）
    ② 区别只在第三层放什么（注脚 / 条 / 波形 / 不用）
    ③ 过线只有三个信号：值变色、判词换词、整格淡染——**没有竖道**

第三格是刻意选的"过线"样例：它和第一格的区别只有颜色，形状一模一样。
这就是 v31 那条分工的证据——形状说类别，颜色说状态。

用法：
    python3 tools/gen-cell-standard.py && \
      CDP_SIZE=1560x420 CDP_FULL=1 python3 tools/cdp.py \
      file:///tmp/stdcells.html docs/shots/cell-standard.png
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from panel.core.theme import NEON                        # noqa: E402
from panel.preview import _layer_html                    # noqa: E402
from panel.widgets.cell import Cell, StatusCell          # noqa: E402

CELL, SCALE = 112, 3
OUT = "/tmp/stdcells.html"


def bar(pct: float) -> str:
    n = max(0, min(6, round(pct / 100 * 6)))
    return "█" * n + "\u3000" * (6 - n)


#: 一格样张：(构造好的 Cell, 说明)。值都是写死的，这样每种形状都能被看见。
CASES = [
    (Cell(label="负载", value="8.1", sub="5分 7.2"),
     "reading · 值 + 注脚"),
    (Cell(label="CPU", unit="%", value="51", mode="bar", bar=bar(51)),
     "meter · 值 + 段条"),
    (Cell(label="交换", unit="吃紧", value="86", mode="bar", bar=bar(86),
          tone="err", tint="err"),
     "meter · 过线（变色 + 判词 + 淡染）"),
    (Cell(label="下行", unit="B/s", value="15M", mode="spark",
          spark="▁▂▁▃▅▇█▆▄▂▁▁▂▃▄▃▂▁▁▁",
          spark_hi="\u3000\u3000\u3000▁▁▃▅▄▂▁\u3000▁▁▂▃▂▁\u3000\u3000",
          tone="rx"),
     "trend · 值 + 两排波形"),
    (StatusCell(label="状态", unit="", value="UP", sub="10.0.0.2",
                dot_tone="ok"),
     "state · reading + 右上红绿灯"),
    (Cell(label="执行", value="全关灯", sub="12 路一起", tone="acc"),
     "action · reading + 左上短条"),
]


def cell_html(cell: Cell, note: str) -> str:
    w = h = CELL * SCALE
    layers = [l for l in cell.render(NEON).build()["layers"]
              if l.get("type") != "canvas"]
    inner = "".join(_layer_html(l, (w, h)) for l in layers)
    return ('<figure><div class="cell" style="width:%dpx;height:%dpx">%s</div>'
            '<figcaption>%s</figcaption></figure>' % (w, h, inner, note))


HEAD = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>格子标准 · 五种形状</title><style>
body{margin:0;padding:26px 30px 22px;background:#0b0e13;color:#c9d1d9;
     font:13px/1.55 -apple-system,'PingFang SC',sans-serif}
h1{font-size:17px;font-weight:600;margin:0 0 4px}
.lead{color:#8b949e;margin:0 0 18px;font-size:12.5px;max-width:1240px}
.grid{display:grid;grid-template-columns:repeat(6,%dpx);gap:14px}
figure{margin:0}
figcaption{margin-top:6px;font-size:11px;color:#7d8590}
.cell{position:relative;overflow:hidden;border-radius:11px}
</style></head><body>
<h1>格子标准 · 五种形状（v31）</h1>
<p class="lead">骨架一致：<b>标签带</b>（左名字 / 右单位或判词）、<b>主值 34px 左对齐</b>、
<b>第三层</b>。区别只在第三层——注脚 / 段条 / 波形 / 不额外放。第三格是"过线"样例：
它和第二格的区别<b>只有颜色</b>，形状一模一样（那道竖道 v31 删了）。</p>
<div class="grid">%s</div></body></html>"""


def main() -> int:
    body = "".join(cell_html(c, n) for c, n in CASES)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(HEAD % (CELL * SCALE, body))
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
