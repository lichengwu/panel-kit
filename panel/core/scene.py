"""场景：一个主子场景就是一个模块，自带那一页的内容，导航和条屏由框架统一补。

分层意图
--------
场景作者只该操心一件事：**这一页的 10 个格子放什么、两颗旋钮做什么**。
其余全部由框架生成，且全站一致：

    4 条条屏     旋钮的镜子，四行模板             → 框架画（context.hud）
    4 个旋钮     K1/K2 页内动作 + K3 亮度 + K4 换区 → 框架挂动作
    首页         HOME，全局一页（见 scenes/home） → 框架生成

这么切的好处是：新增一个场景 = 写一个类 + 注册，不用碰页号、不用碰导航、
不用管条屏怎么排版。坏处是场景不能从零画一整页——目前没有这种需求，
真出现时可以用 `Slot(down=...)` 挂任意动作绕过。

v13 砍掉了什么，为什么
=====================

一、**目录页和详情页一起没了**。旧版每个场景 4–6 个内容页 + 1 个目录页 +
1 个详情页，靠 K3"摊开这一层"来跳。现在每场景只有一页：十格装得下，
就不该再多一层点击。连带消失的有：`ui_sel` / `ui_obj_id` / `ui_sel_ret` /
`ui_obj_ret` 四个全局变量、`CompassCell`、`focus_*` 五个钩子、
`MAX_CONTENT_SUBS` 上限、以及"详情页那个对象还在不在榜上"的一整套查表
表达式（NET 8 段、PVE 9 段 concat）。

二、**格子不再自己维护阈值表**。旧版每个 scene.py 顶部有一张 `LEVELS`，
用 `judge()` 把 `%` 换成"偏高/过载"——但那只改了**文字**，改不了颜色。
现在阈值、判词、颜色全部来自 `core/status.py` 一份表，场景通过
`ctx.tone()` / `ctx.tint()` / `ctx.verdict()` 取。

三、**`refresh()` 钩子没了**。数据源由触发器每 5 秒自己刷，K2 不再是刷新。

四、`reserved()` / `page_names()` 没了：没有占位页要起名字。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .actions import Acts
from .control import Control, Screen

if TYPE_CHECKING:  # 仅类型：core 不在运行期依赖 widgets
    from panel.widgets.cell import Cell


# ----------------------------------------------------------------------
# 数据声明
# ----------------------------------------------------------------------

@dataclass
class VarDecl:
    """一个自定义变量。框架负责建，场景只声明。

    `written_by` 是给校验用的：这条变量的值**由谁写**。

        "action"    本面板的某个动作（exec / api_request 的 targetVariable）
        "trigger"   一个触发器，在面板外面跑（`mac-poll`、`pve-poll` 这些）
        "builtin"   Companion 自己的内建动作（亮度、翻页）
        "script"    面板的动作 exec 出去的那个脚本，自己调 REST 口写
                    （v57：K1 的 `lamp_mode`——按键确实引起了它，但写它的
                    是 `scripts/lamp.py`，校验里"有没有动作写"那条看不见，
                    写成 "action" 会误报 E13）

    为什么值得多写这个字段：v17 的条屏全部改成"读一个 JSON 变量、拆四个
    字段"，于是每个动作旁边都挂了一条回执变量。只要某处 `exec_cmd` 忘了
    传 `into=`，命令照样跑、条屏照样显示默认文案——**屏幕上看不出错**，
    只会让人以为"这个键坏了"。这种事只有校验能替人看出来：先问一句
    "这条变量到底有没有人写"。
    """

    name: str
    description: str
    default: str = "–"
    persist: bool = False
    written_by: str = "action"


@dataclass
class Slot:
    """一格里放什么 + 点它会怎样。

    两种点击写法：

        go=("net", 0)        纯导航，跳到别的场景（一场景一页，sub 恒为 0）
        down=<Acts>          动作（开灯、跑脚本、切主题）

    为什么把"跳哪"写成数据而不是回调：九成的格子点击就是跳页。
    `go=("net", 0)` 比手写一套 set_page 动作短得多，也更不容易写错页号。
    """

    widget: Any
    go: tuple | None = None
    down: Acts | None = None
    notes: str = ""

    def actions(self, ctx, scene) -> Acts | None:
        if self.down is not None:
            return self.down
        if self.go is None:
            return None
        return ctx.goto(self.go)


@dataclass
class Action:
    """一颗旋钮（K1/K2）在这页做的事，同时是它上面那条条屏的内容。

    三行模板见 `widgets/hud.py`。把这些写在这里而不是另开一张表，
    是因为"按下去发生什么"和"屏上写着什么"必须一起改——分开写的那一天，
    条屏就会开始撒谎（写着"备份"，按下去跑的是更新）。

    `acts=None` 表示这一页有这颗键但没挂动作（保留位置，不撒谎）。

    `label` 兼任**没结果时的大字**（v18）：一颗键一辈子做同一件事，所以
    "这键是干什么的"就是它没在跑时最该占满那一行的字。旧版把它放在第一行
    11px 小字里、第二行写"执行"，两条屏并排就是 `执行 / 执行`——一句对
    四条屏都成立的话，等于什么都没说。
    """

    label: str              # 大字（没结果时）：公网测速 / 更新 / 回家 / 清理
    short: str = ""         # 旋钮上的小字。空 = 取 label 前 4 个字符
    top: str = ""           # ① 小字：范围 / 状态句（延迟 89 ms / 客厅灯 · 玄关灯）
    big: object = ""        # ② 大字（有结果时）：931 Mbps / 9.2.26 / 播放中。空 = 用 label
    bottom: object = ""     # ③ 小字：时间戳 / 提示（11-09 14:32 / 连按两次）
    state: object = ""      # 右上角的灯：表达式，'1' 成 / '0' 败 / '2' 已发出 / '' 没跑过
    #: 定字号用的那段字（条屏大字最长的那一帧）。空 = 用 label。
    #: 只有"大字从不写 label"的键需要它，比如串流——它写「播放中 / 已停止」。
    fit: str = ""
    tone: str = "fg"
    #: 条屏③位置的进度条（v48）：`(值的表达式, 量程 hi)`。空 = 不给条。
    #: 给了条就**不要再用 `bottom`**——那一行只有 26px，同时放字和条
    #: 两边都不够（v47 试过，5 段加日期要把字号压到 17px 以下）。
    bar: tuple = ()
    #: 条的填充色 token。空 = 用 `acc`。
    bar_tone: str = ""
    acts: Acts | None = None
    #: 转动旋钮（v52）。空 = 这颗键在这一页只吃按下——K1/K2 原本就是这样，
    #: 因为"一页两件事"时按下就够表达了。打印机页是第一个需要"同一台机器
    #: 两件事"的场景：按 = 暂停（会改变现实，要两道确认），转 = 调档（随时
    #: 可逆，转一格就是一格），一件都不能挪走。
    rotate_left: Acts | None = None
    rotate_right: Acts | None = None
    #: 松手时做的事（v57）。**只有想区分长短按时才需要它**：Companion 的
    #: 按下与松手是两个独立事件，给了 `release` 就把"什么时候动手"挪到
    #: 松手那一刻——按下只记时刻，松手再算按了多久。
    #:
    #: 代价说清楚：短按变成"松手时生效"（一次点按约 100ms 之后）。所以
    #: **不要给普通按键加它**，除非按下和松手真的要做两件事。
    #:
    #: 现在的使用者只有 K1 桌面灯：`down` 记时刻、`up` 判单击/双击
    #: （N4 固件把两者一起发，所以 `up` 只是个信号点，不携带"按了多久"）。
    release: Acts | None = None
    #: 条屏按下时**另做**一件事（v57）。空 = 沿用 `acts`（这条是默认，
    #: 也是 `frame()` 一直以来的行为：条屏是放大的旋钮，按它等于按旋钮）。
    #:
    #: 什么时候该分开：`acts` 变成了"只记时刻、什么都不做"（见 `release`），
    #: 而条屏不能跟着变哑——它比旋钮大三倍，是拇指最先落到的地方。
    #: K1 用它让条屏继续"按一下开关"，而旋钮本体负责长短按。
    hud_acts: Acts | None = None

    def __post_init__(self) -> None:
        if not self.short:
            self.short = self.label[:4]


@dataclass
class PageSpec:
    """一个场景的那一页：10 格 + 最多两颗旋钮。

    没有 `title` 字段（v13）：一场景一页之后，页名就是场景名，再存一个
    "这一页叫什么"只会多出一处要和 `Scene.name` 对齐的地方。
    """

    cells: Sequence[Slot | Cell] = ()
    #: K1 / K2。少于 2 个时框架会把缺的那颗画成"无操作"。
    actions: Sequence[Action] = ()
    #: 只用于给格子的 note 加前缀（`网络 · 第 3 格`），翻库时好认。
    note: str = ""

    def slots(self) -> list[Slot]:
        return [c if isinstance(c, Slot) else Slot(c) for c in self.cells]


@dataclass
class SceneOutput:
    """框架组装完一个场景的产物。"""

    screens: list[Screen] = field(default_factory=list)
    controls: dict[str, Control] = field(default_factory=dict)
    vars: list[VarDecl] = field(default_factory=list)

class Scene:
    """主子场景基类。子类实现 `page()`，其余交给框架。"""

    id: str = ""
    name: str = ""
    icon: str = "·"          # 单字符，首页用。别用 emoji（见 home/scene.py）

    # --- 子类要实现 ---------------------------------------------------

    def page(self, ctx) -> PageSpec:
        """这一页的十格内容 + 两颗旋钮。`ctx` 用来取状态色和阈值判词。"""
        raise NotImplementedError

    def vars(self) -> list[VarDecl]:
        return []

    # --- 给 HOME 的钩子（框架有兜底）---------------------------------

    def home_value(self) -> object:
        """首页那格的主值：这一套系统现在怎么样。"""
        return "–"

    def home_sub(self) -> object:
        """首页那格的副行：最值得说的一个数。"""
        return ""

    def quick_actions(self) -> Sequence[tuple]:
        """首页要给的高频动作：`[(名字, Acts, 副行), ...]`。

        为什么放在场景里而不是首页里：这些动作属于 HA（它们是 script 调用），
        首页只是**借来摆**。首页不 import HA 的模块，场景之间也就不会互相
        引用——依赖只从框架往下走一层。
        """
        return []

    def knob_actions(self) -> Sequence[Action]:
        """首页要借的两颗旋钮（K1/K2）。

        和 `quick_actions` 同一条理由：动作的定义只有一处，首页只是摆位置。
        首页自己一行动作都不写。
        """
        return []

    # --- 框架调用 -----------------------------------------------------

    def home_label(self):
        """首页领域格的标签（默认用 name）。中文名走 i18n catalog。"""
        return self.name

    def in_sentinel(self) -> bool:
        """参不参与首页哨兵计数。默认参与；没有"好坏"语义的场景
        （如打印机：在打/空闲不是异常）返回 False。"""
        return True

    def home_knobs(self) -> bool:
        """首页 K1/K2 借不借这颗键的动作。默认不借；HA 覆盖返回 True。"""
        return False

    def home_status_expr(self) -> tuple | None:
        """首页哨兵读哪个表达式判"这个系统有没有事"。默认 None = 用
        通用约定（`<id>_raw.status != 'OK'`）。字段形状特殊的场景覆盖它。

        v65 去场景化：HOME 不再按场景名 if 分支——加第七个场景不用改 HOME。
        返回 `(状态表达式, 异常条件模板)`，模板里 `%s` 填状态表达式。
        """
        return None

    def metrics(self) -> tuple | list:
        """本场景的指标注册表（Metric 元组）。默认空——不染色的场景不用给。

        v65 去场景化：具体门槛属于场景，内核只留分级算法。
        场景在自己的 metrics.py 里声明，这里返回它。
        """
        return ()

    def sources(self) -> dict:
        """本场景的数据源拉取方式：`{"cgi": "/cgi-bin/x.cgi"}` 或
        `{"local": ["/abs/path/script"]}`。默认空。"""
        return {}

    def build(self, ctx) -> SceneOutput:
        spec = self.page(ctx)
        page = ctx.book.page(self.id)
        # 页名就是场景名（`NET` / `PVE`）——一场景一页之后，再拼
        # "NET · 总览" 只是把同一个词说两遍，而 Companion 的页面列表
        # 因此长出一堆看不出区别的条目。
        screen = Screen(page=page, name=self.name)
        controls: dict[str, Control] = {}

        for idx, slot in enumerate(spec.slots()[:10]):
            row, col = ctx.device.keys.place(idx)
            cid = ctx.cid(self.id, "c%d" % idx)
            c = Control(cid, slot.widget.render(ctx.theme),
                        notes=slot.notes or (spec.note and "%s · 第 %d 格" % (spec.note, idx + 1)),
                        # 记下"怎么重新画"，将来换肤能靠它把同一格重画一遍
                        reskin=slot.widget.render)
            acts = slot.actions(ctx, self)
            if acts:
                c.down(acts)
            controls[cid] = c
            screen.put(row, col, cid)

        ctx.frame(screen, controls, self.id, spec.actions)
        return SceneOutput(screens=[screen], controls=controls,
                           vars=list(self.vars()))
