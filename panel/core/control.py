"""控件：Companion 面板上的一格。按键、HUD 条、旋钮，在数据里是同一种东西。

一个 `button-layered` 控件 = 图层（长什么样）+ 动作槽（按下/旋转做什么）
+ 反馈（什么时候变样）。

旋钮不是特殊类型
----------------
N4 的 4 个旋钮在 Companion 里也是 `button-layered`，只是把
`options.rotaryActions` 设成 true，就会多出 `rotate_left` / `rotate_right`
两个动作槽。所以框架里 `Control` 一个类通吃，用 `rotary=True` 打开旋转。

这也意味着：旋钮和按键**共享同一套图层和反馈机制**。旋钮的屏（row 2 的条屏）
和旋钮本体（row 3）是两个控件，各自定义，靠命名约定配对（见 widgets.knob）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple

from . import expr as E
from .actions import Acts
from .layers import Style

if TYPE_CHECKING:                     # 仅类型检查：运行期不引入 theme 依赖
    from .theme import Theme


#: `variable_value` 反馈支持的比较方式。**只有这四个**。
#:
#: 别按常识补 gte / lte / contains：Companion 的 op 是个 dropdown，值不在
#: choices 里不会报错，只是这条反馈整条失效（日志里一句 "Value is not in the
#: list of choices" 就完事，面板上表现为"这段永远不亮"）。
#:
#: 比较是**数值**的：`gt` 展开成 `"$var" > parseFloat(阈值)`，字符串 "9" 与
#: 60 比较得到 false，不会被误判成"9 > 60"（查 Companion 5.1 的
#: `executeFeedback` 确认过）。
OPS = ("eq", "ne", "gt", "lt")


class Overrides:
    """一组"把某层的某属性改成某值"的声明。

    这是状态可视化的全部机制：变量等于某个值 → 覆盖图层属性。
    比"换一张图"省得多，也比"再画一层"干净。
    """

    def __init__(self) -> None:
        self._items: List[dict] = []

    def set(self, layer_id: str, prop: str, value) -> "Overrides":
        """改一层的属性。`prop` 是 Companion 的属性名（color / text / width…）。"""
        self._items.append({
            "elementId": layer_id,
            "elementProperty": prop,
            "override": E.num(value).to_companion(),
            "overrideId": "ov-%d" % (len(self._items) + 1),
        })
        return self

    def color(self, layer_id: str, value) -> "Overrides":
        return self.set(layer_id, "color", value)

    def text(self, layer_id: str, value) -> "Overrides":
        return self.set(layer_id, "text", value)

    def build(self) -> List[dict]:
        return list(self._items)


def _tr_notes(text):
    """notes 是 Companion UI 备注（不上 LCD），en 构建时也翻。

    整串查 catalog；查不到按中文片段逐个翻（"网络 · 第 2 格"这种
    格式化串没有整串词条）。
    """
    if not isinstance(text, str) or not text:
        return text
    from .i18n import t as _t, lang as _lang
    if _lang() == "zh":
        return text
    whole = _t(text)
    if whole != text:
        return whole
    import re
    return re.sub(r"[\u4e00-\u9fff]+", lambda m: _t(m.group(0)), text)


@dataclass
class Control:
    """面板上的一格。"""

    id: str
    style: Style
    notes: str = ""
    rotary: bool = False
    on_down: Optional[Acts] = None
    on_up: Optional[Acts] = None
    on_rotate_left: Optional[Acts] = None
    on_rotate_right: Optional[Acts] = None
    #: 条屏（同一个旋钮上面那块屏）按下时替 `on_down` 干活的动作（v57）。
    #: `frame()` 建条屏时读它；空 = 沿用它自己抄过去的 `on_down`。
    #:
    #: 存在的理由只有一个：K1 的 `on_down` 变成"只记时刻"之后，条屏不能
    #: 跟着变哑——那块屏是拇指最先落的地方，必须还能开关灯。
    hud_down: Optional[Acts] = None
    feedbacks: List[dict] = field(default_factory=list)
    #: 这一格的颜色跟着哪条指标走（`"net.cpu"` / `"net"` / `"home"`）。
    #:
    #: 不填就自动从 `style.metric` 抄一份——`Cell.render()` 已经把 metric
    #: 放在 Style 上了，所以场景代码不需要写第二遍。只有那些"cell 里看不出
    #: 指标"的控件（比如按整个源染色的领域格）才需要显式传。
    #:
    #: 消费方只有一个：`deploy/db.py` 的 `apply()` 把它落成 tint-map.json，
    #: 给 `scripts/tint.py` 在运行期推颜色用。空串 = 这格不参与染色。
    metric: str = ""
    #: 这一格是不是有状态的开关（`{"var": ..., "path": [...], "on": [...]}`）。
    #: 和 `metric` 走同一条路：`Cell.render()` 放在 Style 上，这里抄一份，
    #: `apply` 时落进 tint-map。区别是它的"档位"只有两档（开 / 关），
    #: 由 `scripts/tint.py` 读变量判，不经过 `status.METRICS`。
    switch: Optional[dict] = None
    #: 换肤用：给一套主题，重画一遍样式。有它才能自动生成 K2 的换肤反馈
    #: **当前未使用**：换肤反馈在 Companion 5.1 上不重算（见 docs §5.4），
    #: 主题改成构建期参数。留着这个钩子是为了将来某天它修好了能立刻接回来。
    #:
    #: 用一个闭包而不是"把组件对象存下来"，是因为组件可能要按主题调整尺寸，
    #: 存组件就得在 Control 里重新推导怎么渲染——那是 build 层的事。
    #:
    #: 参数是 Theme（和唯一调用方 `Knob.render(t: Theme)` 一致）：函数参数是
    #: 逆变的，标成更宽的 object 反而接不住它。Theme 只在类型检查时引入，
    #: 运行期 control 不多一条对 theme 的依赖。
    reskin: Callable[["Theme"], Style] | None = None

    def __post_init__(self) -> None:
        # 只收 Style，不收 widget。widget 需要 theme 才能变成图层，
        # 在这里偷偷 render 会让"用哪个主题"这件事变得不可追踪。
        if not hasattr(self.style, "build"):
            raise TypeError(
                f"控件 {self.id} 的 style 是 {type(self.style).__name__}，不是 Style。"
                "组件要先 .render(theme) 再传进来。"
            )
        # 指标名默认跟着图层走：`Cell.render()` 会把它挂在 Style 上。
        # 显式传了就不覆盖（领域格那种"整个源"的口径，cell 自己不知道）。
        if not self.metric:
            self.metric = getattr(self.style, "metric", "") or ""
        # 开关探针同理：显式传了就不覆盖。
        if not self.switch:
            self.switch = getattr(self.style, "switch", None)

    # --- 动作 ---------------------------------------------------------

    def down(self, *acts: Acts) -> "Control":
        self.on_down = _merge(acts)
        return self

    def up(self, *acts: Acts) -> "Control":
        self.on_up = _merge(acts)
        return self

    def rotate(self, left: Optional[Acts] = None, right: Optional[Acts] = None) -> "Control":
        """给旋钮挂旋转动作。只挂左不挂右是合法的，用于"到头了"。"""
        self.rotary = True
        if left is not None:
            self.on_rotate_left = left
        if right is not None:
            self.on_rotate_right = right
        return self

    # --- 反馈 ---------------------------------------------------------

    def when_var(self, variable: str, op: str, value, overrides: Overrides) -> "Control":
        """变量满足条件时改样式。

        `variable` 只写名字（不带 `custom:` 前缀也认）。比较值给 Python 字面量。
        """
        if op not in OPS:
            raise ValueError(f"不支持的比较方式 {op!r}，有：{', '.join(OPS)}")
        name = variable.split(":", 1)[1] if variable.startswith("custom:") else variable
        self.feedbacks.append({
            "children": {},
            "connectionId": "internal",
            "definitionId": "variable_value",
            "id": "fb-%d" % (len(self.feedbacks) + 1),
            "isInverted": E.Bound(False).to_companion(),
            "options": {
                "op": E.Bound(op).to_companion(),
                "value": E.text(value).to_companion(),
                "variable": E.Bound("custom:" + name).to_companion(),
            },
            "styleOverrides": overrides.build(),
            "type": "feedback",
            "upgradeIndex": None,
        })
        return self

    def when_true(self, expression: str, overrides: Overrides) -> "Control":
        """表达式为真时改样式。

        比 `when_var` 强的地方是不受 op 白名单限制：`>=`、`&&`、`? :` 都能写。
        代价是字符串是裸的 JS 表达式，写错了 Companion 也不吭声——所以只在
        `when_var` 表达不了的比较（大于等于、区间、多条件）时才用它。
        """
        self.feedbacks.append({
            "children": {},
            "connectionId": "internal",
            "definitionId": "check_expression",
            "id": "fb-%d" % (len(self.feedbacks) + 1),
            "isInverted": E.Bound(False).to_companion(),
            "options": {"expression": E.text(E.raw(expression)).to_companion()},
            "styleOverrides": overrides.build(),
            "type": "feedback",
            "upgradeIndex": None,
        })
        return self

    # --- 输出 ---------------------------------------------------------

    def to_companion(self) -> dict:
        action_sets: Dict[str, List[dict]] = {"down": _acts(self.on_down, "down"),
                                              "up": _acts(self.on_up, "up")}
        if self.rotary:
            action_sets["rotate_left"] = _acts(self.on_rotate_left, "rotl")
            action_sets["rotate_right"] = _acts(self.on_rotate_right, "rotr")
        # The controls table stores the control body itself (flat, not an
        # {id, value} envelope); Companion picks the renderer from the top-level
        # `type`. Wrapping it renders a black cell with nothing in the logs.
        # _acts wraps multiple actions in a sequential group because
        # steps[].action_sets.down defaults to concurrent: the array is loaded
        # as action_group{execution_mode:"concurrent"}, so in "set_var then
        # set_brightness" the second action could read the old value. Every
        # multi-action in this repo wants ordering (write param then jump, set
        # level then backlight, run command then restart), so it is enforced
        # here. Found 2026-10-28: a flat [exec, app_restart] exited 2ms after
        # the press and the exec command never ran.
        return {
            "type": "button-layered",
            "style": self.style.build(),
            "options": {
                "canModifyStyleInApis": True,
                "notes": _tr_notes(self.notes),
                "rotaryActions": self.rotary,
                "stepExpression": "",
                "stepProgression": "auto",
            },
            "feedbacks": self.feedbacks,
            "steps": {"0": {"action_sets": action_sets, "options": {"runWhileHeld": []}}},
            "localVariables": [],
        }


def _acts(a: Optional[Acts], setname: str) -> List[dict]:
    """把一串动作序列化成 Companion 的一个动作集。

    多条动作必须显式包成 `action_group{execution_mode:"sequential"}`，
    原因见下面的注释——不包就是并发，并发会毁了"先写变量再读变量"。
    """
    items = a.build() if a else []
    if len(items) <= 1:
        return items
    return [{
        "children": {"default": items},
        "connectionId": "internal",
        "definitionId": "action_group",
        "id": "grp-%s" % setname,
        "options": {"execution_mode": E.Bound("sequential").to_companion()},
        "type": "action",
        "upgradeIndex": None,
    }]


def _merge(acts: Sequence[Acts]) -> Acts:
    if len(acts) == 1:
        return acts[0]
    out = Acts()
    for a in acts:
        for item in a.build():
            out._items.append(item)
    return out


#: 换肤只覆盖这一个属性。
#:
#: 不覆盖 opacity / 字号 / 尺寸：那些是"这个控件长什么样"里与配色无关的部分，
@dataclass
class Screen:
    """一页：N 个坐标 → 控件 id。

    `Screen` 只管"哪格放谁"，具体长什么样在 Control 里。
    分开的好处是同一批控件可以被多页复用（比如全站共用的导航旋钮）。

    `placeholder` 标出"只为补页号连续而存在"的页。它必须和真页面分开，
    否则校验层没法回答"有没有哪个跳转指向了一张没有内容的页"——
    而那正是这次重构要消灭的第一号 bug（跨场景偏移落进"待建"页）。
    """

    page: int
    name: str
    slots: Dict[Tuple[int, int], str] = field(default_factory=dict)
    placeholder: bool = False

    def put(self, row: int, col: int, control_id: str) -> "Screen":
        if (row, col) in self.slots:
            raise ValueError(
                f"页 {self.page} 的 ({row},{col}) 已经有 {self.slots[(row, col)]}，"
                f"不能再放 {control_id}"
            )
        self.slots[(row, col)] = control_id
        return self

    def to_companion(self) -> dict:
        """转成 pages 表的 value。行/列是字符串键，列在内层。"""
        controls: Dict[str, Dict[str, str]] = {}
        for (row, col), cid in sorted(self.slots.items()):
            controls.setdefault(str(row), {})[str(col)] = cid
        return {
            "id": self.page,
            "name": self.name,
            "controls": {r: dict(sorted(c.items(), key=lambda kv: int(kv[0])))
                         for r, c in sorted(controls.items(), key=lambda kv: int(kv[0]))},
        }
