"""HUD 条屏：旋钮的镜子。

设计前提
--------
N4 有 4 条 176×124 的条屏，就在 4 个旋钮的正上方一列。所以这四条屏**不是**
"多出来的显示区"，而是旋钮状态的唯一出口：旋钮没有屏，转它的时候你必须
能看见它转到了什么。

四条屏能按
----------
条屏是 110×14mm，比直径 12mm 的旋钮大得多，拇指自然落在屏上。所以每条屏
的按下动作**接到它正下方那颗旋钮的按下动作**（见 core/context.py 的
`frame()`）：不引入第二套语义，只是把可点面积放大。

三行模板（v27，2026-11-10：放大、并整体下移 5px 给俯视角让位）
----------------------------------------------------------------
    ① 上    小字   范围 / 状态句     公网下行 · 12s / 屏幕 · 所有页面      17px
    ② 中    大字   动作名，或结果    931 Mbps / 回家                     28–40px
    ③ 下    小字   时间戳 / 提示     11-10 22:17 / 转 5% · 按回 70%      17px
    右上角  灯     一条 17px 的●，见下面「执行前 / 执行后」

v40（2026-11-15）：底色铺满 + 大字多一档 + 三级颜色
-------------------------------------------------
用户对着真机提了三件事，前两件是同一个毛病的两面：

  ① 「四条小屏之间有个 gap，是物理的不能展示，还是你没渲染」——
     **缝是物理的**（四块独立的 176×124 LCD，驱动里 id 1–4 各发各的图），
     画不进去。但我们自己又白丢了一圈：`radius=10` 的圆角让每块屏四角
     各有 10px 没画，点亮的面积比 LCD 小一圈。现在铺满（见 `HUD_RADIUS`）。
     真正让缝"消失"的是下面第 ③ 条：底色统一成近黑之后，四条屏和它们之间
     的外壳是同一个亮度，缝不再是画面里的一个东西，而是没有边界。
  ② 「字体大小、对齐、上下三行的颜色，看是不是要优化」——大字加一档 40
     （只对两个汉字这种短内容生效，长内容照旧走 28/24，见 `BIG_STEPS`）；
     三级颜色定死：第一行 `fg2`（依据/范围）→ 第三行 `fg`（该做什么）→
     大字 `fg`（是什么）。以前三行全是纯白，只有字号在分级。
  ③ 底色统一成 `bg2`。原来"有动作的条屏"是 `acc_bg` 紫、其余近黑，于是
     同一排里前两条紫、后两条黑——而这个区分早就失效了：`frame()` 给
     **四条**条屏都接了 on_down（条屏可点本来就是那条设计的全部意义），
     `hot` 只让其中最左边两条发紫。紫底还会在夜里成为全屋最亮的东西，
     而这台设备就摆在卧室桌上。`hot` 参数一并删掉。

v41（2026-11-15，v40 上机当天）：K3 的颜色回到跟另外三条一样
--------------------------------------------------------------
v40 给 K3 的大字配了三种颜色（自动紫 / 手动白 / 关屏灰），想用颜色说"这块屏
现在听谁的"。上机后用户第一句话是「K3 这个按钮的配色和样式跟 K1、K2、K4
不一样了，你把这几个都调成一样的」。

这条反馈比设计意图更准：**四条屏是一个整体**，颜色在同一排里是"同一种东西"
的信号，不是"这个格子有话说"。五条屏里四条白、一条紫，眼睛先读到的是"这条
不正常"。而且三档里有两档根本没机会被看见——关屏时背光是 0，灰字写在黑屏上
谁也看不见；手动档的白色和"别的屏"没区别，等于只有一档真正在变色。

所以 `bigs`（多色叠层）从 `Hud` 里删掉了，`top_tone` 也删了（它唯一的使用者
就是 K3 的第一行）。现在这块屏上**只有一个上色通道**：右上角那颗灯——它本来
就该靠颜色说话（跑成/失败/进行中），而且它的颜色是"状态"，不是"装饰"。
大字要变的是**字**，模式名本身已经说了三遍"我在哪一档"。

v27 只动了一件事：**三行整体从 y=3 下移到 y=8**。v26 把顶部留白压到 3px
是为了给字号腾地方（几何上算得通），但那是正视的算法；N4 放在桌面上、
人是俯视的，屏幕上沿被外壳压掉几像素，第一行看着像被削了头。下移 5px
之后上下各留 8，跟左右 `PAD` 一样，四边留白终于对上了（见 `ROW_TOP`）。

小字：12 → 15 → 17，三次都因为同一句话（v23 / v24 / v26）
----------------------------------------------------
用户连着两轮说的是同一件事：「上下两行字偏小、颜色有点发灰、看不清」。
第一次当"字号 + 颜色"改（12→15、fg3→fg），上机后用户说**还是发灰**——
因为那不是配色问题，是三件叠在一起的事：

  ① **12px 在 44mm 宽的条屏上，隔半米只能认出字形轮廓**；
  ② 下排原来用 `fg3`，而当时这块屏的底色是 `acc_bg`（#2c2350 紫，那会儿
     还有 `hot` 这个参数，v40 删了），对比度只有 **3.69:1**，比正文最低
     标准 4.5 还低；
  ③ 最要命的一条、v26 才查出来：**第一行一直有 5 条文案在自动缩字**。
     `fontsizeAllowShrink` 是不报错的——它把 `pve1 提交 vzdump · 1/2`
     （10.6em）在 141px 的栏里压到 **11.2px**，把 `延迟 0.42 ms · 路由 · 10 秒`
     压到 **9.9px**。用户看到的"有些格子的字特别小特别灰"，就是这些。

所以 v26 三件事一起做：字号 **15 → 17**、字重 `medium → bold`、**把超长
文案砍短**（`scripts/act.py` 与各场景的常量，全部压到 7.1em 以内，量法与
逐条结果见 `docs/框架-面板即代码.md` §5.8.2）。**只调字号救不了被 shrink
的那几条**——基础字号调大，它们缩得更狠。

透明度也去掉了：v23 给下排留了 88% 当层级，但 alpha 混合在紫底上把近白
兑成灰白，正是"发灰"的另一半来源。层级现在只用字号（17 vs 28）说，
不靠调暗任何东西。

为什么从四行砍到三行
------------------
v17 是"动作名 / 状态 / 大数值 / 时间戳"四行，用户的反馈是一句话：
**四行有点看不清**。124px 里塞四行，每行 17–19px，字高只能给到 11–12px，
而条屏是隔着半米看的。砍掉的是"动作名"那一行——它和第二行本来就是同
一件事的两种说法（`执行` 是动词，`回家` 是宾语），合并之后大字那行直接
写名字。

为什么中间那行写动作名而不是"执行"
--------------------------------
v17 的 K1/K2 大字写的是 `执行`，两条屏并排看是 `执行 / 执行`——它回答的是
"这键会干什么"（会执行），而不是"这键是干什么的"（回家）。等于把四个字
的宽度花在了一句对四条屏都成立的话上。现在没结果时写名字（`回家` /
`公网测速`），有结果时换成结果（`931` + `Mbps`），两种情况都只说你不知道
的那部分。

执行前 / 执行后（右上角那颗灯）
------------------------------
Companion 的图层**颜色不能在运行时变**（八组对照实验，见
`docs/框架-面板即代码.md` §5.2），所以"跑完把底色换掉"这条路是死的。
能做的是**换字**：同一个位置叠五层文字，每层一个固定颜色，表达式让其中
只有一层非空——

    ●  黄  warn   正在跑（v19：按下到出结果之间那 8–80 秒）
    ●  绿  ok     上一次跑成了
    ●  红  err    上一次跑失败了
    ●  紫  acc    动作发出去了，成没成这块屏看不见（HA 的 script 走这条）
    ○  灰  fg3    还没跑过

空字符串上屏等于什么都不画，于是"五层里亮一层"看起来就是一颗会变色的
灯。代价是五层叠五个位置、五个表达式，收益是它真的会变——这是这块屏上
唯一一条"状态改变外观"的通道。

灯的位置在右上角、和第一行同高：那是安全出口指示灯的位置，眼睛不用扫就
能看见，也不占任何一行的宽度（第一行右边界让出 18px，见 `_top_width`）。

大字为什么按"没结果时那行字"选字号
--------------------------------
`_fit_size` 在构建期按字符宽度挑一档，不交给 `fontsizeAllowShrink`：shrink
是按**这一帧**的内容缩的，同一个位置的字会随数据长短跳大小（用户的原话是
"看着有跳跃性"）。没结果时的大字就是动作名，它最长，按它选档最保险——
结果通常比名字短。

⚠️ 虚拟面板判不了这条，别拿它当证据（2026-11-10 才查清）
------------------------------------------------------
`http://127.0.0.1:8000/emulator/n4view1` 上每条条屏都是**正方形**的：
`emulator:*` 这类 surface 只有一组 `stylePresets = {default: 288×288}`，
所有控件（按键、条屏）一律按 288×288 出图；真机上的条屏走的是驱动给的
`btn_176x124`（176×124）。

后果是**比例变了**：`fontsize` 是"框高百分比"，字随画布**高**缩放（×2.32），
而框宽随画布**宽**缩放（×1.64）——虚拟面板里字相对框大了 41%。
按 `465 Mbps` 实测约 4.6em 算：虚拟面板只有 4.66em 的栏宽，永远差一点，
所以在里面**任何字号都会换成两行**；真机有 6.6em，24px/28px 都宽宽松松。

v20 曾据此把这句判成"真机换行"，把 `_HALF_EM` 从 0.58 抬到 0.75，
结果真机上的数字被白缩了一档。v21 改回量出来的 0.62。
判断条屏排版只能看硬件，虚拟面板只用来验逻辑（灯、变量、三态）。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..core import expr as E
from ..core.layers import Style, fs, pct
from ..core.i18n import t as _t
from ..core.theme import Theme

#: 条屏的物理尺寸，来自设备定义（mirabox 模组里写死 176×124）。
HUD_W, HUD_H = 176, 124

#: Background corner radius. 0 = fill to the edges (deliberate, not omitted).
#: The four HUDs are four separate 176x124 LCDs; the black seam between them is
#: the bezel and cannot be drawn. A radius=10 rounded rectangle left 10px in
#: each corner unpainted, so each display looked smaller than it is and the
#: physical seam read as an extra black border on both sides. With radius 0 the
#: lit area equals the LCD area and the seam is its true width.
HUD_RADIUS = 0

#: 左/右内边距。x 从 8 起而不是 6：圆角 10 的内边缘大约在 8，字贴边会显得歪。
PAD = 8
INNER_W = HUD_W - PAD * 2          # 160

#: Row boxes (y, h) in px. Font size is derived from box height by fs():
#: writing fontsize directly yields 3px (it is a percentage of box height).
#:   8-31   top small (17px)   box 23 = 17 x 1.25 minimum
#:   32-89  big               box 57, 34px fills without touching edges
#:   90-116 bottom small (17px) box 26
#: Content starts at y=8, not y=3: N4 is viewed from above and the bezel hides
#: the top few pixels, so measure from the visible top edge. 8+23+1+57+1+26+8 =
#: 124: equal padding on all four sides, same as left/right PAD.
#: 内容在 176×124 里**四边留白一致**，这是这块屏唯一一个既满足俯视
#: 遮挡、又有几何依据的位置。顶部再多就不是"下移几个像素"而是改版式了。
ROW_TOP = (8, 23)
ROW_BIG = (32, 57)
ROW_BOTTOM = (90, 26)

#: 进度条（v48）的几何。占第三行那 26px 的中段 10px，上下各留 8。
#:
#: **为什么第三行整行给条，不留文字**（用户 2026-11-21：「日期影响展示，
#: 就变成一整个进度条得了」）：第三行原来写「条 + 日期」，5 段块字符加
#: `11-21` 已经把 160px 占满，还得把字号压到 17px 以下才塞得进。既然
#: 「上次清理」这个时间点不是每次都要看，就让位给条本身——条要回答的是
#: 「磁盘还剩多少」，那是**每看一眼都在问**的问题。
ROW_BAR_Y = 98
ROW_BAR_H = 10

#: 上下两行小字的字号（像素）。12 → 15（v23）→ 17（v26），理由见模块头。
SMALL_PX = 17

#: 大字号的档位。40 是 v40 新加的最上面一档：
#:   `回家` / `睡觉` / `自动` / `手动`  2 个汉字  ≈  80px → 40
#:   `HOME`                          4 个半角  ≈  99px → 40
#:   `931 Mbps`                      8 个半角  ≈ 129px → 28
#:   `4 盘 PASSED`                    带空格  越过 155px → 24
#:
#: 40 只对"两个汉字"这种短内容生效——档位是**按宽度逐档试**挑的，
#: 长内容自然落到下面几档，不会因为多了一档就整体变大。57px 的大字框
#: 装得下 40px（行盒 40×1.25 = 50），再高一档就会被 `fontsizeAllowShrink`
#: 按住，所以 40 是这块屏的天花板。
BIG_STEPS = (40, 34, 28, 24, 20)

#: 一行的可用宽度（`INNER_W` 160 减去右侧 5px 余量）。
BIG_ROOM = 155

#: 半角字符按多少 em 估宽。**0.62 是量出来的**（2026-11-10）：
#: 把渲染出来的条屏位图按行切墨迹、除以实际字号，`465` 是 1.64em/3 位、
#: `Mbps` 是 2.37em/4 位 —— companion-sans 的粗体数字约 0.55em，小写字母
#: 约 0.60em。取 0.62 留一点余量（大写 M/W 到 0.85em，靠余量兜）。
#:
#: 换算成立体数字：`931 Mbps` = 4.62em，28px 下 129px，框里还剩 26px。
#: 34px 要 157px，越过 `BIG_ROOM`，所以带单位的结果落在 28px 这一档。
_HALF_EM = 0.62

#: 空格按 0.28em：比半角窄一半，按 `_HALF_EM` 估会把 `931 Mbps` 多算 6px。
_SPACE_EM = 0.28

#: 窄标点按 0.30em。`. , : ' !` 和字母一样宽是估不出来的错——
#: `5.96 GB` 里那个点按 0.62 算会多出 5px，把 34px 那一档白白挤掉。
_NARROW_EM = 0.30
_NARROW = ".,:;'’!|()[]"

#: Lamp size and its right padding. The size is tied to SMALL_PX: the lamp is
#: U+25CF (1.0em) and a box smaller than the font clips half a pixel on each
#: side, which reads as an ellipse.
#: Row 1 therefore has 21px less width than rows 2–3, a hard text budget:
#:     (160 - 17 - 4) x 0.90 (textfit.USABLE) = 125px usable
#:     17px x 1.03 (bold width factor) = 17.5px/em  ->  7.1em is the ceiling
#: Beyond it fontsizeAllowShrink kicks in and quietly shrinks the text to 10px
#: with no error and no truncation. Before v26 five strings exceeded it; the
#: worst, 12.1em, rendered at 9.9px.
LAMP_W = SMALL_PX
LAMP_GAP = 4

#: 灯的五档：`(状态值, 颜色 token, 字)`。
#:
#: 状态值由场景给的表达式产出，`""`（空）表示没跑过，单独用空心圆画。
#: `"2"` 留给"发出去了但结果不归这块屏管"——HA 的 script 调用是这种：
#: 灯亮了只说明动作出去了，灯到底开没开，看的是格子里的数字。
#:
#: `"3"` 是**进行中**（v19）：按下之后到出结果之间那段（测速 8 秒、清理
#: 清理 3–100 秒）必须有个东西在动，否则"按了没反应"和"键坏了"是同一件事。
#: 黄而不是紫：紫已经表示"不归这块屏管"，而进行中这块屏是要接着报结果的。
LAMP = (
    ("1", "ok", "●"),
    ("0", "err", "●"),
    ("2", "acc", "●"),
    ("3", "warn", "●"),
)


def _band(px: int) -> float:
    """框高（像素）→ `fs()` 要的"占画布高度的百分比"。"""
    return px * 100.0 / HUD_H


def _width(text) -> float:
    """字符串的估算宽度，单位 em：汉字 1.0，半角 0.62，空格 0.28，窄标点 0.30。

    汉字 1.0 是硬事实（CJK 字体是全角）；其余是上面标定出来的经验值。
    """
    total = 0.0
    for ch in str(text):
        if "\u4e00" <= ch <= "\u9fff":
            total += 1.0
        elif ch == " ":
            total += _SPACE_EM
        elif ch in _NARROW:
            total += _NARROW_EM
        else:
            total += _HALF_EM
    return total


def _fit_size(text) -> int:
    """在 `BIG_STEPS` 里挑最大的、放得下的那一档。

    按**像素宽度**挑，不按字符数分桶（v19 改）：分桶的阈值是拍出来的，
    而"加了一个单位的数值"和"四个汉字"字符数相同、宽度差得远。
    现在逐档试，放不下就降一档。

    注意 `text` 必须是**最长可能出现的那个结果**（各 `scene.py` 传的 `fit`），
    不是动作名：字号是构建期常量，按短的那个算，长的那个就会换行。
    """
    for step in BIG_STEPS:
        if _width(text) * step <= BIG_ROOM:
            return step
    return BIG_STEPS[-1]


@dataclass
class Hud:
    """一条条屏。只放三行字 + 一颗灯，不放进度条、不放折线。

    折线为什么不在这：条屏能腾出来给图的只有 160×20，且 JPEG 上限 10KB，
    2px 的细线会糊成一片；同一份信息在小格里有 96×81。条屏要表达趋势，
    一个字符就够。

    `top` / `big` / `bottom` 可以是 `E.Expr`（每帧重算），这很重要：
    K2 条屏上的"14 小时前"必须是**现在**算出来的，写死就永远停在部署那一刻。
    """

    top: object = ""           # ① 小字：范围 / 状态句
    big: object = ""           # ② 大字：动作名，或「结果 + 单位」
    bottom: object = ""        # ③ 小字：时间戳 / 提示
    state: object = ""         # 灯。必须是**表达式**，见 LAMP
    fit: str = ""              # 定字号用的那段字：没结果时的大字
    tone: str = "fg"
    bg: str = "bg2"
    #: 进度条（v48）：`(当前值表达式, 量程 hi)`。空 = 不画。
    #:
    #: 用**两层 box**（轨道 + 填充），不是字符条。字符条是每段一个三元拼
    #: concat，5 段就是 5 个 17px 的方块——看着是"点点点"，而且只能 5 档。
    #: box 的 `width` 吃表达式，所以填充宽度可以连续：
    #:
    #:     parseFloat(join(jsonpath($(custom:mac_raw), "$.dsk"), '')) / 100 * 160
    #:
    #: 这是 v48 之前不知道的一件事——`layers._attr()` 对 `E.Expr` 会包成
    #: `{isExpression: true}`，所以**几何量也能绑数据**，不只是文字。
    bar: object = None
    #: 条的填充色 token。空 = 用 `acc`。
    bar_tone: str = ""

    # --- 绘制 ---------------------------------------------------------

    def render(self, t: Theme) -> Style:
        # 纯文本过 i18n（Expr 不动，每帧重算的由数据侧负责）
        for f in ("top", "big", "bottom"):
            v = getattr(self, f)
            if isinstance(v, str):
                setattr(self, f, _t(v))
        if isinstance(self.fit, str):
            self.fit = _t(self.fit)
        st = Style()
        st.box(t.color(self.bg), radius=HUD_RADIUS)

        self._top(st, t)
        self._big(st, t)
        if self.bar:
            self._bar(st, t)
        self._bottom(st, t)
        self._lamp(st, t)
        return st

    def _top(self, st: Style, t: Theme) -> None:
        y, h = ROW_TOP
        if self.top in ("", None):
            return
        w = INNER_W - (LAMP_W + LAMP_GAP if self.state not in ("", None) else 0)
        # 第一行是**次级信息**（范围、依据、第几区），v40 起用 `fg2`。
        # 这和 v26 那条"别把字调暗"不冲突：那次调暗是给**近白兑 alpha**，
        # 混合出来是脏灰；`fg2` 是一支为"说明文字"设计的 token，在本屏
        # 底色（#0e1118）上对比度约 6.5:1，比正文最低标准还高一截。
        # 层级现在有三级：`fg2` 说明 → `fg` 提示 → 大字，靠颜色和字号各说一半。
        # `bold` 不是强调，是清晰度（v26）：15px 的 medium 笔画只有 1.2px，
        # 抗锯齿把边缘摊成 50% 灰，整行看上去是"灰的"，而它的字色其实已经
        # 是主题里最亮的 `fg`。加粗让笔画占满 2px，中心回到纯色。
        st.text(self.top, color=t.color("fg2"),
                x=pct(PAD, HUD_W), y=pct(y, HUD_H),
                w=pct(w, HUD_W), h=pct(h, HUD_H),
                size=fs(SMALL_PX, _band(h), HUD_H),
                weight="bold", halign="left", valign="center",
                id="top", name="Top")

    def _big(self, st: Style, t: Theme) -> None:
        """大字。单位**和大字同一层**（`931 Mbps`），不单开一个小字层。

        v17 的做法是"数值左对齐、单位右对齐贴边"，读起来像一块表：
        `931        Mbps`。三行版试过沿用，但大字变大之后露馅了——结果只有
        一位数时（PVE 的 `5 个`、测速的 `0 Mbps`）两个东西被顶到条屏两端，
        中间空出一大片，看着像渲染掉了半行。

        也不做"按估算宽度紧跟其后"：那个宽度随内容变，估错一次就压字。
        并进同一层之后，宽度由排版自己算，字号也只有一个——少一个自由度，
        少一类错。

        v40 曾给这块大字留过一条"多层"的口子（`bigs`，同一个位置叠三层、
        每层一个固定颜色，让 K3 的三个模式各配一色）。v41 撤了：四条屏并排
        摆着，只有一条会变色，读起来是"这块坏了"而不是"它在自动档"。
        **要变的是字，不是颜色。** 叠层这套手法在这块屏上只剩右上角那颗灯
        还在用（`_lamp`，状态本来就该靠颜色说），大字回归单层。
        """
        y, h = ROW_BIG
        st.text(self.big, color=t.color(self.tone),
                x=pct(PAD, HUD_W), y=pct(y, HUD_H),
                w=pct(INNER_W, HUD_W), h=pct(h, HUD_H),
                size=fs(_fit_size(self.fit or self.big), _band(h), HUD_H),
                weight="bold", halign="left", valign="center",
                id="big", name="Value")

    def _bar(self, st: Style, t: Theme) -> None:
        """进度条：轨道一层 + 填充一层，宽度随数据连续变化。

        为什么是 box 不是字符条
        ----------------------
        `bar_text()` 是"每段一个三元拼 concat"，5 段就是 5 个方块——看着是
        点点点，而且只有 5 档。用户 2026-11-21：「不要用那种点点点的样式，
        不太好看，用颜色表示」。box 的宽度连续，是一整根实心条。

        Renderer facts (all tried; do not retry):
        1. width expressions work (the basis of this bar).
        2. color expressions do not: a ternary returning color ints renders black.
        3. enabled expressions do not: an expression layer is always treated as
           visible, so the top layer wins. Only literal booleans behave.

        所以"颜色随水位变"这条路在**当前渲染层走不通**，除非改三层叠放
        加写死 enabled（那就成静态三选一了，值一变不会跟着换）。
        退一步：**水位靠长度说，颜色只区分"这是磁盘"**。

        颜色为什么是 `acc`
        -----------------
        不用 ok/warn/err，因为它们在这块屏上的含义已经被占用了——
        `status.py` 的阈值会让**同一个格子的数字**变色，条再跟着变色
        就是两套判据打架。`acc` 是"可交互"的紫，和 K2 那颗键的定位一致。
        """
        value, hi = self.bar
        hi = float(hi) or 100.0
        # Box coordinates and sizes are 0–100 percentages, not pixels (text uses
# pct(); the W2 check relies on this). Track and fill share one coordinate
# system and both span the full control width with no padding. dsk=76 -> width
# 76 directly; do not rescale by an inner-width ratio (double-scaling made the
# bar read full). A track that stops short of the control edge makes the
# leftover background read as "already full".
        x = 0.0
        y = pct(ROW_BAR_Y, HUD_H)
        h = pct(ROW_BAR_H, HUD_H)
        radius = ROW_BAR_H / 2
        # 轨道铺满「控件可用宽度」。`PAD` 两侧各让 8px，所以宽度是
        # (176-16)/176*100 = 90.9%。**这是唯一一处要算像素→百分比的地方**，
        # 因为 PAD 是像素概念；填充直接用数据，不再换算。
        track_w = 100.0
        # Fill width = value / hi * track_w (hi is usually 100, so dsk=76 gives
        # 76%). The track uses fg3 at low opacity, not the `track` token:
        # #232838 against the #0e1118 HUD background is a lightness difference of
        # about 5, invisible on the device, so the unfilled end read as "the bar
        # is full". A bar can only be read as a ratio if the unfilled part is
        # visible.
        st.box(t.color("fg3"), x=x, y=y, w=track_w, h=h,
               radius=radius, opacity=45,
               id="bar-track", name="BarTrack")
        # Bar fill width: pass the value through untouched. Do NOT wrap it.
# Math.max / Math.min are not in the evaluator's function table; on failure
# width silently falls back to 100% and the bar is always full. Also fails:
# parseFloat(x), double(x), x / 100 * 100 (the value is already a number).
# Working form: join(jsonpath($var, "$.key")) straight into w. Out-of-range
# needs no clamp: values are 0–100 integers and Companion clips the rest.
        st.box(t.color(self.bar_tone or "acc"), x=x, y=y,
               w=value,
               h=h, radius=radius, id="bar-fill", name="BarFill")
        # No "turn red over the line" layer: Companion only honors a literal
        # `enabled` value. Tested three times: enabled=false hides the layer;
        # E.raw("false") and E.raw(<comparison>) both leave it visible. `color`
        # expressions do not evaluate either (a ternary renders black). Only
        # `width` expressions work, so the level is carried by length with a
        # fixed color. True color-per-level needs separate controls rebuilt per
        # state, which is an architecture change, not a cell change.

    def _bottom(self, st: Style, t: Theme) -> None:
        y, h = ROW_BOTTOM
        if self.bottom in ("", None):
            return
        # 这一行是**该做什么**（按一下生效 / 按一下手动），所以用最亮的 `fg`；
        # 第一行是**凭什么**（范围、依据），降一档到 `fg2`（v40）。
        # v23 给过 88% 透明度当层级、v24 抬到 88% + `fg`，用户上机后还是
        # 说"下面的发灰"。原因是 alpha 混合本身：近白 `#eef0f9` 兑进
        # `acc_bg` 的紫底，出来是 `#d6d8e4`——数值上看只差 12%，眼睛看
        # 就是"这一行比上面暗"。**透明度不是层级工具，token 才是。**
        st.text(self.bottom, color=t.color("fg"),
                x=pct(PAD, HUD_W), y=pct(y, HUD_H),
                w=pct(INNER_W, HUD_W), h=pct(h, HUD_H),
                size=fs(SMALL_PX, _band(h), HUD_H),
                weight="bold", halign="left", valign="center",
                id="bottom", name="Bottom")

    def _lamp(self, st: Style, t: Theme) -> None:
        """右上角那颗灯：五层文字叠在一起，只有一层不是空字符串。"""
        if self.state in ("", None):
            return
        x = HUD_W - PAD - LAMP_W
        y, h = ROW_TOP[0], ROW_TOP[1]
        size = fs(SMALL_PX, _band(h), HUD_H)
        for value, token, glyph in LAMP:
            st.text(E.raw("(%s) == '%s' ? '%s' : ''" % (self.state, value, glyph)),
                    color=t.color(token),
                    x=pct(x, HUD_W), y=pct(y, HUD_H),
                    w=pct(LAMP_W, HUD_W), h=pct(h, HUD_H),
                    size=size, weight="bold",
                    halign="center", valign="center", shrink=False,
                    id="lamp_" + token, name="Lamp")
        # 空状态用空心圆：它在任何主题下都读作"没亮"，而且和实心圆之间
        # 只差一个"填没填"，眼睛不需要重新学一套符号。
        # 颜色从 `fg3` 抬到 `fg2`（v26）：`○` 只有 1px 的笔画，`fg3` 在
        # 紫底上是 4.6:1，对一条线来说不够——用户说的"看不清"里也有它。
        st.text(E.raw("(%s) ? '' : '○'" % self.state),
                color=t.color("fg2"),
                x=pct(x, HUD_W), y=pct(y, HUD_H),
                w=pct(LAMP_W, HUD_W), h=pct(h, HUD_H),
                size=size, weight="bold",
                halign="center", valign="center", shrink=False,
                id="lamp_idle", name="Lamp·idle")


def adjacent(prev: str, next_: str, *, empty: str = "—") -> str:
    """邻接写法：`‹上一个　下一个›`。

    两个邻接项之间放一个全角空格（U+3000）：半角空格在 11px 下太窄，
    "PVE HA" 会被读成一个词。

    只有一边有邻居时，另一边不画箭头：原来两边都画，于是"只有一个场景"
    时屏上是 `‹CLASH　›` —— 一个指向空气的箭头，第一眼像是渲染缺了一半。

    箭头用单书名号而不是实心三角：后者在 11px 下像两个黑点，
    会和文字连读成一个符号。
    """
    left = "‹%s" % (prev or empty)
    right = "%s›" % (next_ or empty)
    if prev and next_:
        return "%s\u3000%s" % (left, right)
    if prev:
        return left
    if next_:
        return right
    return ""
