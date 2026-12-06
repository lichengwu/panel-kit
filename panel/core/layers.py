"""图层 DSL：Companion 的一块屏是由若干个矩形和文字叠出来的。

Companion 的图层模型
--------------------
`style.layers` 是一个数组，第一个必须是 `canvas`（画布本身），后面依次叠放。
每个属性都长成 `{isExpression: bool, value: ...}` —— 也就是说**每个属性
都能吃表达式**，这一点比想象中强：颜色、尺寸、字号、对齐方式都可以由变量驱动，
不必为每一种状态另出一张图。

四类图层：
  canvas  画布，一个控件只有一个
  box     矩形（背景、色块、分隔条），支持圆角与描边
  text    文字，支持多行（\\n 换行）、自动字号、自动缩小
  image   base64 位图

本框架**不用 image 层**。原因是实证：现网 54 个控件里 image 图层为 0，
中文在 `companion-sans` 下正常显示，靠 box + text 就能画出所有需要的东西。
少一条位图链路，就少一处"改配色要重出 60 张图"的隐患。

坐标单位：全部是 0-100 的百分比，相对控件自身。`w=100, h=100` 就是铺满。
"""
from __future__ import annotations

from typing import List, Optional

from . import expr as E

#: 所有文字统一用这支字体。换字体会让中英文基线不一致，不值得。
FONT = "companion-sans"

#: fontsize is a percentage of element height, not pixels. Companion 5.1
#: ElementRenderer: fontSize = (element.fontsize * innerHeight) / 100 /
#: lineBoxRatio. fontsize=17 in a 20%-high box (22px on a 112px cell) renders at
#: about 3.8px. The field name and the unit differ by an order of magnitude.
#: Widgets therefore call fs(wanted_px, box_height_pct) instead of writing
#: fontsize. LINE_BOX is the x-height ratio of companion-sans; 1.25 is the
#: calibrated value at which a 40px main value measures 40px on a 112px cell.
LINE_BOX = 1.25


def fs(px: float, band_pct: float, box_px: float = 112) -> int:
    """按"想要多高的字"算 Companion 的 fontsize。

    `px`      希望的视觉字高（像素，按画布逻辑像素算）
    `band_pct` 这段文字所在的框高，占画布高度的百分比
    `box_px`  画布的逻辑高度（按键 112、条屏 124）

    反算是 `fontsize = px * LINE_BOX / 框高像素 * 100`，钳在 3..200 之间
    （Companion 的字段范围）。
    """
    band = box_px * band_pct / 100.0
    if band <= 0:
        raise ValueError("band_pct 必须为正：没有框高就算不出字号")
    return max(3, min(200, int(round(px * LINE_BOX / band * 100))))



def _attr(value) -> dict:
    """把 Python 值包成 Companion 的 `{isExpression, value}`。"""
    if isinstance(value, E.Bound):
        return value.to_companion()
    if isinstance(value, E.Expr):
        return {"isExpression": True, "value": str(value)}
    return {"isExpression": False, "value": value}


def canvas(decoration: str = "full", status_icons: str = "default") -> dict:
    """画布。每个控件的第一层，`usage: auto` 表示随控件自动尺寸。

    ⚠️ 值必须是 `auto`，不是 `automatic`。Companion 的枚举是
    `ButtonGraphicsElementUsage.Automatic = 'auto'`（见 `shared-lib/lib/
    Model/StyleModel.ts`），写成 `automatic` 不会被纠正，只会让所有靠
    usage 找图层的代码（REST 改色、OSC 改色、内置 bgcolor action）全部
    静默失败——`updateFromLegacyProperties` 找不到元素就 `return false`，
    而 HTTP 层照样回 `"ok"`。这个 bug 从 v17 一直活到 v53，2026-11-23
    查"能不能不重启就变色"时才挖出来。
    """
    return {
        "decoration": _attr(decoration),
        "id": "canvas",
        "name": "Canvas",
        "showStatusIcons": _attr(status_icons),
        "type": "canvas",
        "usage": "auto",
    }


def box(
    color,
    *,
    x: float = 0,
    y: float = 0,
    w: float = 100,
    h: float = 100,
    radius: float = 8,
    opacity: float = 100,
    border: Optional[int] = None,
    border_width: float = 0,
    border_position: str = "inside",
    id: Optional[str] = None,
    name: str = "Background",
    enabled: bool = True,
    usage: str = "auto",
) -> dict:
    """一块矩形。圆角默认 8，与现网全部控件一致，换了会显得不齐。

    `usage` 只在我们自己用的三个值里选，别写别的拼法：

        auto    什么都不代表，Companion 的兜底选择会选第一个这样的 box
        color   "这块底色归外部改"。`POST /api/location/P/R/C/style` 的
                `bgcolor` 精确命中它（`selectLayerForUsage` 优先按 usage 找，
                找不到才退回第一个 auto 的 box）

    `wash` 用 `color`，主题底色 `bg` 用 `auto`——这样运行期染色改的永远是
    那层 13% 的淡染，而不是把整块底涂成告警色。
    """
    return {
        "borderColor": _attr(border if border is not None else 0),
        "borderPosition": _attr(border_position),
        "borderWidth": _attr(border_width),
        "color": _attr(color),
        "cornerRadius": _attr(radius),
        "enabled": _attr(enabled),
        "height": _attr(h),
        "id": id or "box",
        "name": name,
        "opacity": _attr(opacity),
        "pinnedProperties": [],
        "rotation": _attr(0),
        "type": "box",
        "usage": usage,
        "width": _attr(w),
        "x": _attr(x),
        "y": _attr(y),
    }


def text(
    value,
    *,
    color,
    x: float = 0,
    y: float = 0,
    w: float = 100,
    h: float = 100,
    size="auto",
    weight: str = "bold",
    halign: str = "center",
    valign: str = "center",
    shrink: bool = True,
    opacity: float = 100,
    outline: Optional[int] = None,
    id: Optional[str] = None,
    name: str = "Text",
    enabled: bool = True,
) -> dict:
    """一段文字。多行用 `\\n` 分隔。

    `size="auto"` 让 Companion 自己撑满；`shrink=True` 保证过长时缩小而不是
    被裁掉。两者一起用是本仓库的默认姿势——面板上每一格都是固定尺寸，
    内容却是变长的（主机名、IP），必须有东西替你把字塞进去。
    """
    return {
        "color": _attr(color),
        "enabled": _attr(enabled),
        "font": _attr(FONT),
        "fontsize": _attr(size),
        "fontsizeAllowShrink": _attr(shrink),
        "halign": _attr(halign),
        "height": _attr(h),
        "id": id or "text",
        "name": name,
        "opacity": _attr(opacity),
        "outlineColor": _attr(outline if outline is not None else 0xFF000000),
        "pinnedProperties": [],
        "rotation": _attr(0),
        "styles": _attr([]),
        "text": _attr(value),
        "type": "text",
        "usage": "auto",
        "valign": _attr(valign),
        "weight": _attr(weight),
        "width": _attr(w),
        "x": _attr(x),
        "y": _attr(y),
    }


def image(base64_png: str, *, x=0, y=0, w=100, h=100, halign="center", valign="center",
          id=None, name="Image", enabled=True) -> dict:
    """位图层。框架内不用它，留着是为了将来真要画图表。

    一旦用上就进入"改一个颜色要重出 N 张图"的世界，用之前想清楚。
    """
    return {
        "base64Image": _attr(base64_png),
        "enabled": _attr(enabled),
        "halign": _attr(halign),
        "height": _attr(h),
        "id": id or "image",
        "name": name,
        "opacity": _attr(100),
        "pinnedProperties": [],
        "rotation": _attr(0),
        "type": "image",
        "usage": "auto",
        "valign": _attr(valign),
        "width": _attr(w),
        "x": _attr(x),
        "y": _attr(y),
    }


def pct(px: float, total: float) -> float:
    """像素 → 图层百分比。

    图层的 x/y/w/h 都是**控件自身的百分比**，不是像素。这个换算看着琐碎，
    但漏了的代价很大：176 宽的条屏上写 `w=164` 会被当成 164%（即 288px），
    超出部分直接裁掉，不报错。所以组件里凡是按像素想的尺寸，一律过这个函数。
    """
    if not total:
        raise ValueError("total 不能为 0：没有尺寸就算不出百分比")
    return px * 100.0 / total


class Style:
    """图层收集器，负责给每层编号并守住"第一层必须是 canvas"。

    编号必须唯一：Companion 用 id 定位 feedback 要覆盖哪一层
    （`styleOverrides: [{elementId: "box0", ...}]`）。重号会让反馈改错图层，
    表现是"状态变了但颜色没变"，比崩溃更难查。
    """

    def __init__(self) -> None:
        self._layers: List[dict] = [canvas()]
        self._seq = 0
        #: 这一格的颜色该跟着哪条指标走，形如 `"net.cpu"`；整源染色写 `"net"`。
        #: 由 `Cell.render()` 带出来，`Control` 再原样抄走，`apply` 时落成
        #: 一份 `tint-map.json` 给运行期染色器（`scripts/tint.py`）。
        #:
        #: 空串 = 这格不参与运行期染色（动作格、主题格、纯读数格）。
        #: 这不是装饰性字段：染色器靠它决定"哪个坐标推哪种颜色"，
        #: 少一格就少一格会变色，而屏上看起来只是"那格不灵"。
        self.metric: str = ""
        #: 这格是不是一个**有状态的开关**（舱灯、净化器、空调）。
        #: `{"var": "bambu_raw", "path": ["p1s", "lid"], "on": ["开"]}` 或 None。
        #: 和 `metric` 一样只是"给 apply 抄一份"的元信息，渲染时不用它。
        self.switch: Optional[dict] = None

    def _next_id(self, kind: str) -> str:
        self._seq += 1
        return "%s%d" % (kind, self._seq)

    def box(self, color, **kw) -> "Style":
        kw.setdefault("id", self._next_id("box"))
        self._layers.append(box(color, **kw))
        return self

    def text(self, value, *, color, **kw) -> "Style":
        kw.setdefault("id", self._next_id("text"))
        self._layers.append(text(value, color=color, **kw))
        return self

    def image(self, b64: str, **kw) -> "Style":
        kw.setdefault("id", self._next_id("image"))
        self._layers.append(image(b64, **kw))
        return self

    def add(self, layer: dict) -> "Style":
        """塞一个已经构造好的图层（组件库之间复用时用）。"""
        if layer.get("type") == "canvas":
            raise ValueError("canvas 已经加过了，一个控件只能有一个")
        self._layers.append(layer)
        return self

    def layer_id(self, index: int = 1) -> str:
        """取第 n 层的 id，给 feedback 的 styleOverrides 用。"""
        return self._layers[index]["id"]

    def build(self) -> dict:
        return {"layers": self._layers}

    def __len__(self) -> int:
        return len(self._layers)
