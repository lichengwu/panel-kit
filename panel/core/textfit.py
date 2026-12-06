"""文字宽度估算：在写进数据库之前，先算清楚这句话放不放得下。

为什么必须有这一层
------------------
Companion 的文字图层带 `fontsizeAllowShrink`，所以**文字永远不会被裁掉**——
它会自己缩小，一路缩到 7px、6px，看起来像"这一格灰掉了"。这是最坏的失败
方式：不报错、不截断、只是看不清。而面板是隔一米看的，看不清就等于没有。

所以这里做两件事：
  1. 估一句文字在某个字号下有多宽（`width_of`）
  2. 判断它塞进某个框里会被压到多小（`fit`）

估算的准头
----------
按字宽比例表累加，不是渲染。中文字符 1.0em、大写 0.66em 这类比例在同一支
字体（companion-sans）下相当稳定，误差在 ±5% 以内——足够判断"放得下 / 放不下"，
但不够判断"刚好留 2px 白边"。所以阈值留了 6% 余量，宁可多报一次警，
也不要真机上出现一行 8px 的灰字。
"""
from __future__ import annotations

from dataclasses import dataclass

#: 每种字符占几个 em。顺序按命中频率排，先查常见区间。
_EM = (
    (0x0020, 0x0020, 0.30),   # 空格
    (0x0021, 0x002F, 0.36),   # ! " # $ % & ' ( ) * + , - . /
    (0x0030, 0x0039, 0.62),   # 数字
    (0x003A, 0x0040, 0.40),   # : ; < = > ? @
    (0x0041, 0x005A, 0.66),   # 大写
    (0x005B, 0x0060, 0.38),   # [ \ ] ^ _ `
    (0x0061, 0x007A, 0.52),   # 小写
    (0x007B, 0x007E, 0.40),   # { | } ~
    (0x00B7, 0x00B7, 0.44),   # 中点 ·（中文文案里高频）
    (0x2010, 0x2015, 1.00),   # 破折号 ——
    (0x2018, 0x201F, 1.00),   # 弯引号
    (0x2026, 0x2026, 1.00),   # 省略号
    (0x2190, 0x21FF, 1.00),   # 箭头 ↑↓←→
    (0x25A0, 0x25FF, 1.00),   # 几何图形 ■●◆
    (0x3000, 0x303F, 1.00),   # 中文标点
    (0x4E00, 0x9FFF, 1.00),   # 汉字
    (0xFF00, 0xFFEF, 1.00),   # 全角
)

#: 粗体比常规宽一点。只用两个档：bold 和其它。
_WEIGHT = {"bold": 1.03, "medium": 1.0, "regular": 1.0}

#: 框内可用比例。圆角框内边距 + 抗锯齿，实际能用的宽度比 w 小。
#: 取 0.90 而不是 0.94，是因为本表的字宽比例对中文标点偏乐观约 5%——
#: 拿 0.94 时真机上会出现"估算说放得下、实际末尾被吃掉半个字"。
USABLE = 0.90

#: 低于这个字号，屏幕上已经读不出来。面板是隔一米看的。
MIN_LEGIBLE = 10.0


def em_of(ch: str) -> float:
    cp = ord(ch)
    for lo, hi, em in _EM:
        if lo <= cp <= hi:
            return em
    # 表里没有的一律当全角。宁可高估：高估只多一次警告，低估会让字糊成一团。
    return 1.0


def width_of(s: str, size: float, weight: str = "medium") -> float:
    """一句话在 size 像素下的宽度（px）。多行只算最长那行。"""
    if not s:
        return 0.0
    k = _WEIGHT.get(weight, 1.0)
    longest = max((sum(em_of(c) for c in line) for line in s.split("\n")), default=0.0)
    return longest * size * k


def lines_of(s: str) -> int:
    return max(1, len(s.split("\n")))


@dataclass(frozen=True)
class Fit:
    """一次"塞进框里"的结果。

    `shrink_to` 是 Companion 实际会用的字号（它按比例缩放 fontsize）。
    `overflow` 为 True 表示放不下——即使缩到 MIN_LEGIBLE 也还是宽。
    """

    text: str
    box_w: float
    box_h: float
    size: float
    need_w: float
    shrink_to: float
    overflow: bool

    @property
    def ratio(self) -> float:
        return self.need_w / self.box_w if self.box_w else 0.0

    def describe(self) -> str:
        if not self.overflow:
            return "放得下（%.0f/%.0fpx，字号 %.0f）" % (self.need_w, self.box_w, self.shrink_to)
        return ("放不下：「%s」需要 %.0fpx 宽，只有 %.0fpx，"
                "会被压到 %.1fpx" % (self.text[:14], self.need_w, self.box_w, self.shrink_to))


def fit(s: str, *, box_w: float, box_h: float, size: float, weight: str = "medium",
        max_lines: int = 1) -> Fit:
    """判断文字塞进 box 之后还剩多少字号。"""
    usable_w = box_w * USABLE
    need = width_of(s, size, weight)
    # 高度也要够：一行大约 1.25em，超出就是行数超了，同样会触发缩放。
    line_h = size * 1.25
    need_h = line_h * min(lines_of(s), max(max_lines, 1))
    ratio = max(need / usable_w if usable_w else 0.0,
                need_h / box_h if box_h else 0.0)
    shrink_to = size / ratio if ratio > 1 else size
    return Fit(text=s, box_w=usable_w, box_h=box_h, size=size,
               need_w=need, shrink_to=shrink_to, overflow=shrink_to < MIN_LEGIBLE)


def suggest(s: str, *, box_w: float, box_h: float, size: float,
            weight: str = "medium") -> str:
    """给出改法建议：要么删字，要么换行。给不出一句能照做的建议，警告就是噪音。"""
    f = fit(s, box_w=box_w, box_h=box_h, size=size, weight=weight)
    if not f.overflow:
        return ""
    if f.need_w <= 0 or f.size <= 0:
        # 全是空白/换行的图层算不出字宽，给不出建议就别说。
        return ""
    keep = int(len(s) * (box_w * USABLE) / f.need_w)
    return "建议删到 %d 字以内，或在「%s」处换行" % (max(keep, 1), s[max(keep - 1, 0):keep + 1] or "·")
