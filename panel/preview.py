"""离线预览：不接硬件、不开 Companion，直接把装配结果画成一张图。

为什么值得单独做一层
--------------------
面板的错法几乎都是"看得见但看不出"：字被压到 8px、图层超出画布被裁、
两格间距差 3px。查这些只能看图，不能看 JSON。而接真机看图有两个成本：
要重启 Companion、要人在设备前面。

所以这里把 `Panel` 直接画成 HTML（每个控件按真实像素尺寸定位），
用浏览器截一张图就能看。它画的是**同一份图层数据**，不是另一套设计稿——
图上有问题，设备上就有问题。

和真机的差别（必须知道，否则会被误导）
--------------------------------------
  * 表达式不求值，原样显示成 `⟨表达式⟩`，所以看的是排版不是数据；
  * 字体用系统字，真机是 companion-sans，字宽差 3–5%；
  * 不画旋转/动画/状态图标。
这三条都不影响判断"放不放得下""对齐没对齐"。
"""
from __future__ import annotations

import html
from typing import List

from .core import textfit
from .core.build import Panel
from .core.layers import FONT, LINE_BOX


def _hex(color) -> str:
    """Companion 的 0xRRGGBB 整数 → CSS 颜色。"""
    if isinstance(color, str):
        return color
    if not isinstance(color, int):
        return "transparent"
    return "#%06x" % (color & 0xFFFFFF)


def _val(attr, default=None):
    if isinstance(attr, dict):
        return attr.get("value", default)
    return attr if attr is not None else default


def _is_expr(attr) -> bool:
    return isinstance(attr, dict) and bool(attr.get("isExpression"))


def _geom(attr, default: float) -> float:
    """几何量（x/y/width/height）→ 一个能画的数。

    表达式几何（v48 起 MAC 的 K2 条屏就是：条的长度 = `$.dsk`）在预览里
    **没有运行时值**。这里取 50%：不是猜数据，是让"这条轨道有多长、里面
    该有一段填充"这件事看得见。原来直接把表达式字符串丢给 `%.2f`，于是
    `panel preview` 从 v48 起**整张图渲染不出来**（只在 MAC 那一页上炸，
    报 `TypeError: must be real number, not str`）——一个只用来"看图"的
    工具自己看不到图，坏了两天才被发现。
    """
    v = _val(attr, default)
    if _is_expr(attr) or not isinstance(v, (int, float)):
        return 50.0 if default else 0.0
    return float(v)


def _placeholder(expr: str) -> str:
    """把表达式缩成一个能看出是谁的短标签。

    预览不执行表达式（没有变量的运行时值），但也不能只画一个问号——
    排版判断需要"这格的字大概多长"。取第一个变量名，包成 ⟨net_down⟩，
    长度和真实数值接近，看行宽就够了。
    """
    for marker in ("$(custom:", "$(internal:", "$("):
        i = expr.find(marker)
        if i >= 0:
            j = expr.find(")", i)
            name = expr[i + len(marker):j] if j > i else expr[i + len(marker):]
            return "⟨%s⟩" % name.strip()[:14]
    return "⟨…⟩"


def _layer_html(layer: dict, ctx_size=(112, 112)) -> str:
    t = layer.get("type")
    x, y = _geom(layer.get("x"), 0.0), _geom(layer.get("y"), 0.0)
    w, h = _geom(layer.get("width"), 100.0), _geom(layer.get("height"), 100.0)
    box = "position:absolute;left:%.2f%%;top:%.2f%%;width:%.2f%%;height:%.2f%%;" % (x, y, w, h)

    if t == "box":
        style = box + "background:%s;border-radius:%.2f%%;" % (
            _hex(_val(layer.get("color"))), _val(layer.get("cornerRadius"), 0))
        op = _val(layer.get("opacity"), 100)
        if isinstance(op, (int, float)) and op < 100:
            style += "opacity:%.2f;" % (op / 100.0)
        bw = _val(layer.get("borderWidth"), 0)
        if isinstance(bw, (int, float)) and bw > 0:
            style += "border:%.2fpx solid %s;" % (bw, _hex(_val(layer.get("borderColor"))))
        return '<div style="%s"></div>' % style

    if t == "text":
        raw = _val(layer.get("text"), "")
        lid = str(layer.get("id") or "")
        if lid.startswith("lamp"):
            # 右上角那颗灯是"四层文字只亮一层"的写法（见 widgets/hud.py）：
            # 四个表达式各画一个实心圆，谁的状态命中谁才非空。预览没有变量值，
            # 画四个 ⟨…⟩ 占位只会把角落糊成一团，所以只画"没跑过"那一层。
            if lid != "lamp_idle":
                return ""
            raw = "○"
        elif _is_expr(layer.get("text")):
            raw = _placeholder(str(raw))
        # Companion 的 fontsize 是"元素高度的百分比"，不是像素：
        #   px = fontsize/100 * innerHeight / lineBoxRatio
        # 预览如果直接把它当 px 用，画出来会比真机大十几倍，全成了假警报。
        size_pct = _val(layer.get("fontsize"), 100)
        if not isinstance(size_pct, (int, float)):
            size_pct = 100
        px_h = _val(layer.get("height"), 100) / 100.0 * ctx_size[1]
        size = size_pct / 100.0 * px_h / LINE_BOX
        # 模拟 Companion 的 fontsizeAllowShrink：放不下就缩，而不是裁掉。
        # 预览必须跟着缩——否则图上"字被切掉"全是假警报，真机上根本不会发生。
        if _val(layer.get("fontsizeAllowShrink")):
            px_w = _val(layer.get("width"), 100) / 100.0 * ctx_size[0]
            px_h = _val(layer.get("height"), 100) / 100.0 * ctx_size[1]
            f = textfit.fit(str(raw), box_w=px_w, box_h=px_h, size=size,
                            weight=_val(layer.get("weight"), "medium"))
            if f.ratio > 1:
                size = size / f.ratio
        halign = _val(layer.get("halign"), "center")
        valign = _val(layer.get("valign"), "center")
        justify = {"left": "flex-start", "right": "flex-end"}.get(halign, "center")
        align = {"top": "flex-start", "bottom": "flex-end"}.get(valign, "center")
        weight = 700 if _val(layer.get("weight")) == "bold" else 500
        style = (box + "display:flex;align-items:%s;justify-content:%s;"
                 "font:%.2fpx/1.15 '%s',-apple-system,'PingFang SC',sans-serif;"
                 "font-weight:%d;color:%s;white-space:pre;overflow:hidden;"
                 % (align, justify, size * 1.0, FONT, weight, _hex(_val(layer.get("color")))))
        return '<div style="%s">%s</div>' % (style, html.escape(str(raw)))

    return ""


def _control_html(control: dict, w: int, h: int) -> str:
    layers = control["style"]["layers"]
    inner = "".join(_layer_html(l, (w, h)) for l in layers if l.get("type") != "canvas")
    return ('<div class="ctl" style="width:%dpx;height:%dpx">%s</div>' % (w, h, inner))


def render_html(panel: Panel, *, scale: float = 1.0) -> str:
    """把整块面板画成一页 HTML：一页一个 panel，按真实坐标排。"""
    dev = panel.device
    key_w, key_h = dev.keys.width, dev.keys.height
    hud_w, hud_h = dev.huds.width, dev.huds.height
    gap = 10
    grid_w = dev.columns * (key_w + gap)
    rows = []

    for screen in panel.screens:
        cells: List[str] = []
        max_row = max(dev.rows, max(r for r, _ in screen.slots) + 1)
        # 每一行的行高不同（条屏 124、按键 112、旋钮 0），先算出每行顶边。
        row_offsets = [0]
        for r in range(max_row):
            zone = dev.zone_at(r, 0)
            rh = zone.height if zone and zone.width else (key_h if zone is None else 0)
            row_offsets.append(row_offsets[-1] + rh + gap)
        deck_w = max(grid_w, dev.columns * (hud_w + gap))
        for row in range(max_row):
            for col in range(dev.columns):
                cid = screen.slots.get((row, col))
                if not cid or cid not in panel.controls:
                    continue
                zone = dev.zone_at(row, col)
                if zone is not None and not zone.width:
                    # 旋钮那一排没有屏（N4 的 row 3 是实体旋钮），画出来会
                    # 让人以为下面还有一行显示区。跳过，并在页脚说明。
                    continue
                w = zone.width if zone and zone.width else key_w
                h = zone.height if zone and zone.height else key_h
                # 条屏比按键宽（176 vs 112），按按键的列距排会互相压住——
                # 上一版预览里 4 条 HUD 叠成一片，看着像"字溢出了格子"，
                # 其实真机上是 4 条独立的宽条屏。按各自的行距/列距排。
                col_step = (hud_w + gap) if w != key_w else (key_w + gap)
                left = col * col_step
                top = row_offsets[row]
                cells.append(
                    '<div class="slot" style="left:%dpx;top:%dpx">%s</div>'
                    % (left, top, _control_html(panel.controls[cid].to_companion(), w, h)))
        rows.append(
            '<section><h3>页 %d · %s</h3><div class="deck" style="width:%dpx;height:%dpx">%s</div>'
            '<div class="note">两排共 10 个内容格 · 中间那排 4 条是旋钮的三行屏 · '
            '最下一排的 4 个实体旋钮（N4 这里没有屏）不画</div></section>'
            % (screen.page, html.escape(screen.name), deck_w,
               row_offsets[max_row] - gap, "".join(cells)))

    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>%(title)s · 离线预览</title><style>
body{background:#0b0e13;color:#c9d1d9;font:13px/1.6 -apple-system,'PingFang SC',sans-serif;margin:0;padding:28px}
h1{font-size:18px;font-weight:600;margin:0 0 6px}
.meta{color:#7d8590;margin-bottom:22px}
section{margin:0 0 26px}
h3{font-size:12px;font-weight:600;color:#8b949e;margin:0 0 8px;letter-spacing:.04em}
.deck{position:relative;background:#05070a;border:1px solid #1c222b;border-radius:14px;padding:12px}
.slot{position:absolute}
.ctl{position:relative;overflow:hidden;border-radius:8px}
.note{color:#6e7681;font-size:12px;margin-top:8px}
</style></head><body>
<h1>%(title)s</h1>
<div class="meta">%(meta)s</div>
%(body)s
</body></html>""" % {
        "title": html.escape(panel.device.name + " · 离线预览"),
        "meta": html.escape("%s / %d 页 / %d 控件" % (
            panel.book.describe().replace("\n", " · "), panel.book.total_pages, len(panel.controls))),
        "body": "\n".join(rows),
    }


def write(panel: Panel, path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        f.write(render_html(panel))
    return path
