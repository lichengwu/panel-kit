#!/usr/bin/env python3
"""生成 `docs/shots/hud-v18-states.png`：三行条屏 × 七种状态的样张。

为什么需要这张图
----------------
条屏上"执行前 / 执行后"的差别只有一个右上角的灯，而这个灯是**四层文字
只亮一层**做出来的（见 `panel/widgets/hud.py` 的 `_lamp`）。四层叠四个位
置、四个表达式，靠读 JSON 根本看不出长什么样，必须看图。

画法
----
不另起一套设计稿：直接调 `Hud.render()` 拿真图层，再用离线预览的
`_layer_html()` 画出来。图上有问题，设备上就有问题。

唯一的"作弊"是灯：预览不执行表达式，所以这里按目标状态**手工求值**——
把四层里该亮的那一层的 text 换成字面量，其余三层换成空串（空串上屏等于
不画，真机上就是这么生效的）。图层 id 同时从 `lamp_*` 改成 `led_*`，
因为预览遇到 `lamp_*` 会统一画成"没跑过"，会盖掉这里求好的结果。

用法：
    python3 tools/gen-hud-states.py && python3 tools/cdp.py file:///tmp/hudsheetsrc.html docs/shots/hud-v18-states.png
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from panel.core import expr as E                       # noqa: E402
from panel.core.theme import NEON, PAPER, Theme        # noqa: E402
from panel.preview import _layer_html                  # noqa: E402
from panel.widgets.hud import HUD_H, HUD_W, Hud        # noqa: E402

OUT_HTML = "/tmp/hudsheetsrc.html"

#: 放大倍数。1 倍是 176×124，隔一米的实机尺寸；2 倍是"凑近看细节"。
SCALE = 2

#: 状态值 → 该亮的图层 id。和 `hud.LAMP` 一一对应，`""` 是那颗空心圆。
BY_STATE = {"": "lamp_idle", "1": "lamp_ok", "0": "lamp_err",
            "2": "lamp_acc", "3": "lamp_warn"}

#: "没有灯"的标记。必须和 `""` 分开：`""` 是**有灯、但还没跑过**（真机上
#: 是表达式求值成空串，空心圆照画），`None` 才是这块屏压根没有状态可报
#: ——K3 亮度、K4 换区，`Hud` 里 `state` 是空字符串，`_lamp()` 直接 return。
NO_LAMP = None

#: `(标题, 副标题, Hud 参数, 状态值)`。
#:
#: 前五条是"有动作的条屏"（四条屏都可点，底色统一 `bg2`，v40 起不再有
#: `hot` 那种紫底），后两条是 K3/K4 那两块——它们没有灯，用来对照
#: "没有状态可报时"长什么样。
CASES = (
    ("① 还没跑过", "K1 · 回家 · 一次也没按",
     dict(top="HA · 客厅", big="回家", bottom="按一下生效"), ""),
    # ②③④ 都带 `fit="888 Mbps"`：真机上那条条屏的字号是构建期按**最长结果**
    # 定死的，不跟着当次内容变。不传 fit 的话 `412 Mbps` 会按自己算成 28px、
    # `0 Mbps` 算成 34px——同一颗键三个尺寸，正是用户说的"跳跃性"。
    ("② 进行中", "K1 · 公网测速 · 第 4 秒",
     dict(top="公网下行 · 12s", big="412 Mbps", bottom="⠼ 4s",
          fit="888 Mbps"), "3"),
    ("③ 跑成了", "K1 · 公网测速 · ok",
     dict(top="公网下行 · 12s", big="1059 Mbps", bottom="11-10 22:17",
          fit="888 Mbps"), "1"),
    ("④ 跑失败", "K2 · 内网测速 · err",
     dict(top="内网 4 路 · 10s", big="—", bottom="11-10 22:17",
          fit="8.8 Gbps"), "0"),
    ("⑤ 已发出", "K1 · 回家 · HA script 不回报",
     dict(top="HA · 客厅", big="回家", bottom="22:17 已发出"), "2"),
    ("⑥ 没有灯", "K3 · 屏亮度（自动档）",
     dict(top="72% · 318lx", big="自动", bottom="按一下手动",
          fit="关屏"), NO_LAMP),
    ("⑦ 没有灯", "K4 · 换区",
     dict(top="第 3 / 5 区", big="网络", bottom="‹ PVE\u3000MAC ›",
          fit="网络"), NO_LAMP),
)


def state_expr(state):
    """状态值 → 塞进 `Hud.state` 的表达式。

    三种情况，别混：

        有灯 · 没跑过   `''`      表达式非空（第一行要让出灯的位置），求值为空
        有灯 · 某一态   `'1'`     表达式就是这个字面量
        没有灯          `""`      `Hud` 里判空 → 四层灯一层都不生成
    """
    if state is NO_LAMP:
        return ""
    if state == "":
        return E.raw("''")
    return E.raw("'%s'" % state)


def solved(h: Hud, t: Theme, state) -> list:
    """按目标状态把四层灯求值成字面量，其余图层原样返回。

    `state is NO_LAMP` 时没有灯可求，原样返回——这时候 `_lamp()` 本来就
    一层都没生成。
    """
    keep = BY_STATE.get(state)
    out = []
    for layer in h.render(t).build()["layers"]:
        lid = str(layer.get("id") or "")
        if layer.get("type") == "text" and lid.startswith("lamp_"):
            glyph = "○" if lid == "lamp_idle" else "●"
            layer = dict(layer)
            layer["id"] = "led_" + lid[5:]
            layer["text"] = {"isExpression": False,
                             "value": glyph if lid == keep else ""}
        out.append(layer)
    return out


def cell(cap: str, sub: str, kw: dict, t: Theme, state) -> str:
    # `state` 必须真传进 Hud：`_lamp()` 在 state 为空时直接 return，
    # 于是四层灯根本不会生成，图上是"没有灯"——这个坑踩过两次。
    hid = Hud(state=state_expr(state), **kw)
    w, h = HUD_W * SCALE, HUD_H * SCALE
    inner = "".join(_layer_html(l, (w, h)) for l in solved(hid, t, state)
                    if l.get("type") != "canvas")
    return ('<figure><figcaption><b>%s</b><span>%s</span></figcaption>'
            '<div class="hud" style="width:%dpx;height:%dpx">%s</div></figure>'
            % (cap, sub, w, h, inner))


def row(t: Theme, note: str) -> str:
    cells = "".join(cell(cap, sub, kw, t, st) for cap, sub, kw, st in CASES)
    return ('<section><h2>%s<span>%s</span></h2><div class="row">%s</div></section>'
            % (t.name, note, cells))


HEAD = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>HUD v41 · 三行条屏的七种状态</title><style>
body{margin:0;padding:30px 34px 26px;background:#0b0e13;color:#c9d1d9;
     font:13px/1.55 -apple-system,'PingFang SC',sans-serif}
h1{font-size:19px;font-weight:600;margin:0 0 4px}
.lead{color:#8b949e;margin:0 0 22px;font-size:12.5px;max-width:1120px}
.lead code{color:#c9d1d9;background:#161b22;border-radius:4px;padding:1px 5px}
h2{display:flex;align-items:baseline;gap:10px;font-size:12px;font-weight:600;
   color:#8b949e;margin:0 0 10px;letter-spacing:.06em}
h2 span{font-weight:500;color:#6e7681;letter-spacing:0}
section{margin:0 0 20px}
.row{display:flex;gap:16px}
figure{margin:0}
figcaption{display:flex;flex-direction:column;margin:0 0 7px;line-height:1.4}
figcaption b{font-size:12.5px;font-weight:600;color:#c9d1d9}
figcaption span{font-size:11.5px;color:#6e7681}
.hud{position:relative;overflow:hidden;border-radius:0}
.legend{display:flex;gap:26px;margin:6px 0 0;padding:12px 16px;
        background:#11161d;border:1px solid #1c222b;border-radius:10px;
        font-size:12px;color:#8b949e}
.legend i{font-style:normal;font-weight:700;margin-right:5px}
</style></head><body>
<h1>三行条屏 · 七种状态（v41）</h1>
<p class="lead">第 1 行小字说范围，第 2 行大字说名字（有结果就换成结果 + 单位），
第 3 行小字说时间或提示（跑起来时是转圈 + 秒数）。上下两行都是 <b>17px / 700</b>——
15px 的时候笔画只有 1.2px，抗锯齿把它摊成灰的。右上角那颗灯<b>只有 17px</b>，是"五层文字只亮一层"叠出来的。
三行整体<b>下移 5px</b>（v27）：上下各留 8，跟左右内边距一致，俯视时第一行不会被外壳削掉半个头。
四角是<b>直角</b>：底色铺满到 LCD 边缘（v40，<code>HUD_RADIUS=0</code>），圆角是「自己不画的像素」，会把四条屏之间的物理缝放大。放大 2 倍绘制，下图即实机像素的两倍。</p>
"""

FOOT = """
<div class="legend">
  <span><i style="color:#ffc229">●</i>warn 正在跑</span>
  <span><i style="color:#29e57a">●</i>ok 跑成了</span>
  <span><i style="color:#ff4767">●</i>err 跑失败了</span>
  <span><i style="color:#a371f7">●</i>acc 动作发出去了，结果不归这块屏管</span>
  <span><i style="color:#6e7681">○</i>灰空心 还没跑过</span>
</div>
</body></html>
"""


def main() -> int:
    html = (HEAD
            + row(NEON, "暗底 · 默认")
            + row(PAPER, "浅底 · 白天 / 亮环境")
            + FOOT)
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(html)
    print("wrote %s (%d bytes)" % (OUT_HTML, len(html)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
