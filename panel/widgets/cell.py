"""格子：一块 112×112 的屏。

一副骨架，几种中段
==================
顶部那条 **标签带**（标签左 / 单位右）和底部 **注脚** 是全站固定的：十个格子
的标题落在同一高度、同一字号，扫一眼才认得出"这是同一类数据"。中段可以换：

    read    大数字                    一次性读数（IP、采样时刻、运行时长）
    bar     数字 + 段式字符条          百分比 / 有阈值的量（CPU、延迟、丢包）
    spark   数字 + 块字符波形          趋势本身是信息（下行、上行）

（`value` 档在 v29 删掉了：它只是"和 bar 同基线、但不画图"，而 v29 之后
所有主值都同基线，它和 `big` 已经没有区别。留着只会让人以为它还管什么。
`name`（两行值）在 v31 删掉了：全站只剩一格用它，为它多留一档 25px 字号，
等于给"统一字号"开了一道后门——见下面 v31 一节。）

**"几种中段"不等于"几种自由"**：形状、文案预算、颜色角色都写在
`widgets/spec.py` 里，场景只从那儿取，不直接拼 `Cell(...)`。这个文件管
"一个格子怎么画出来"，spec 管"一个格子该长什么样"。

为什么图和环都是"字符"，不是画出来的
------------------------------------
Companion 的图层只有 canvas / box / text / image 四种，**没有线、没有弧**；
而数值属性（x / y / width / fontSize / color）在编辑器 schema 里是纯 number，
不吃表达式（实测 270 个在网控件里，表达式只出现在 text 的取值上）。
所以"随数据变宽"的条和"随数据变高"的折线都画不出来。

能变的是**文字内容**。于是：

    条    `█████　　　　　`  六段，每段一个三元表达式（`p >= 33 ? '█' : '　'`）
    波形  `▁▂▄▆█▆`           六个块字符，由上游按窗口归一化后直接给字符串

环（v8.1 里的 M3）因此没有实现：画弧需要 path，靠叠 box 只能叠出同心圆，
叠不出"走到 18%"那段弧。百分比一律用 bar —— 两者回答的是同一个问题。

一次实测，改写了上面两行的做法（2026-10-30）
--------------------------------------------
在 Companion 自己的模拟器里量字宽（`█` 10 个 / 100px 字号）：**块字符是 1.0em，
全角宽**，而 `░` 是 0.865em。两件事同时错：

  * 12 个块字符在 112px 里要 216px → 被 shrink 压到 **9px**。屏上看到的是
    一排小点，不是折线。这就是"小点儿的图看不清"的全部原因。
  * `█` 和 `░` 宽度不等（0.885 : 1.0），一段亮一段暗，条本身左右在抖。

所以：**列数按 1em 的宽度反算**（112 ÷ 18px ≈ 6 列），空段改用 U+3000
（全角空格，正正好 1em，和 `█` 同宽）。条底那条"轨道"是同一串 `█` 再画
一遍、压到 45% 不透明度 —— 同字同宽，对齐是结构保证的，不是算出来的。

v19 又把波形改回 12 列（故意的，不是回退漏了）
--------------------------------------------
上面那次实测的结论是"12 列会被压到 9px，看着像一排小点"，于是波形定成 6 列。
用了三周之后用户的反馈是反过来的一句：**六根柱子太粗，看不出变化**。
两句话不矛盾——说的是同一件事的两头：列多 → 每列细但矮；列少 → 高但粗。
112px 是硬上限，只能选一头。

选细的那头，因为这条线回答的是"刚才有没有冲高"，不是"现在大概多少"
（现在多少有大字）。6 列时每列要吞 5–10 秒的数据，冲高会被抹成一根粗桩；
12 列 × 1 秒的窗口，起伏能一根一根看出来。矮是代价：1–9px 的柱高在
LCD 上要靠相邻比高矮来读，单看一根读不出绝对值——正好也是这条线的定位。

v30 把"细"推到极限，然后撞上了 1em 见方
----------------------------------------
12 列用了三周，用户的第三句话是「柱子有点宽，再细一点，线会更柔和」。
再细就得 20 列，而块字符是**1em 见方**的：缩字号同时缩高，单排 20 列
只剩 4.3px 高，一条贴底的虚线。所以把高度拆成两排（见 `ROW_CHART_HI`），
每排 8 档、合起来 16 档——宽度 5.4px、高度 10.8px，两头都赢。

这也解释了为什么"列多就细但矮"不是绝对规律：**高度可以不跟着宽度走，
只要肯多花一层图层**。三条历史合起来是一条曲线：6 列（粗而高）→
12 列（细一半）→ 20 列两排（更细更高）。每次都不是推翻上一次，是把
上一次被迫放弃的那一半拿回来。

v31：形状只说"这是什么"，颜色只说"现在怎么样"
--------------------------------------------
上机后用户指着"交换"那一格问："颜色变了之后左边会有一个竖道，这个是
表示什么呢？有些格子又没有。"那一竖道是**过线标记**（整格淡染的同伙），
但它在屏上读起来完全是另一回事：

  * 它和数据同色、紧贴条图的起点，看着像**图的一部分**——形状在撒谎，
    它不是任何一个量；
  * 同一件事已经有三个通道在说（值变色、判词换词、整格淡染），第四个
    通道不增加信息，只制造疑问；
  * 它**只在过线时出现**。结构随状态变，读的人必须先知道规则才读得懂；
    而淡染是"同一块底换了颜色"，不需要规则。

于是定了一条贯穿全站的分工，写进 `spec.py` 的开头：

    形状  负责"这是什么"      永不变（动作卡的左上短条、状态卡的右上点）
    颜色  负责"现在怎么样"    随数据变（值色、判词、淡染）

所以竖道删了（它是"状态"却长成"形状"），淡染留着（它是"同一块底的颜色"）。
同一次还改了两处对齐：主值和注脚全部左对齐（原来 `bar`/`spark` 左对齐、
`read` 居中，一页里两套），因为**标签、主值、图、注脚四条左边缘落在同
一条线上**，一格才立得住；居中的数字像按钮，不像读数。

段数为什么从 10 降到 6
----------------------
10 段 × 1em 只能给 11px 字号，条形只有 11px 高，还不如一行小字醒目。
6 段 × 18px 能把条撑到 108×18px，一格高度的三分之一。百分比读数就在条上方，
条只需要回答"大概几成"—— 6 段（17% 一档）够用，10 段（10% 一档）是拿
一半的视觉面积换一档精度，不划算。

颜色不再全是紫
--------------
条和波形的颜色 = 数据的意思：下行青、上行红（见 theme.py 的配色语言），
CPU / 内存 / 连接表这些有安全线的量，过线就换 warn / err。原来是五块图全用
acc 紫，读的时候得先看标签才知道哪块是下行。

两行主值
--------
主机名会超长（`Redmi-Note-12-Turbo` 21 个字符）。一行放不下只能把字压到 8px，
那不是"显示出来"，是"勉强有个印子"。长名字折成两行（上游按分隔符折好，
表达式没有字符串查找函数），每个字反而更大。

为什么没有进度条（2026-10-29）
------------------------------
上一版在主值下面画过一排 10 段小 box。三个问题：和副行的百分比说同一件事；
10 段全亮时连成一根横线，看着像分隔线；占掉 12% 高度。已删。

v55：底色分两档，"亮"从此只说一件事——开着
--------------------------------------------
开关类格子（舱灯、净化器、空调）以前和别的格子一样：底色是主题底色，
状态只写在主值那两个字里（`开` / `关`）。于是一屏十格里，唯一能让眼睛
"余光就知道"的通道（整块底色）在开关上是浪费的。

现在每格都有一层**状态层**（`wash`，就是过线淡染那一层），只是不透明度
按格子分：

    普通格      13%    过线才看得见，正常时和底色同色（看不出来）
    开关格     100%    整块换色。关 = 该主题的动作格底色，开 = 往 acc 走 35%

为什么开关要 100% 而不是把 13% 的染色调亮：13% 是"淡染"，它的语义是
"这格有点不对劲"。开关的"开着"不是不对劲，是另一件事。同一层上用两种
浓度，读的人分不清"亮"是哪种意思。

**构建期只画"关"**：apply 时不知道打印机现在开着还是关着（bambu_raw 不在
构建期的四个源里），所以先按关画，运行期由 `scripts/tint.py` 在 5 秒内
推上来。这和告警染色是同一条通路、同一份表。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..core import expr as E
from ..core.layers import Style, fs
from ..core.spark import COLS as SPARK_COLS
from ..core.theme import Theme

#: 112×112 下的行框（**百分比**，y / 高 / 字号）。字号是像素，其余是百分比。
#: 标签带 4–22：十格的标题必须落在同一高度，这是唯一不许动的一段。
ROW_LABEL = (4, 20, fs(13, 20))
#: 主值。**全站唯一的一档**（v29），见下面「为什么只能有一档字号」。
ROW_VALUE = (24, 46, fs(34, 46))
ROW_SUB = (73, 20, fs(12, 20))
#: Chart row. Bars and sparklines share this box with different font sizes:
#:   bar      6 segments x 18px = 108px (largest block char that fits 112px)
#:   spark   20 columns x 5.4px = 108px (columns from core.spark.COLS, size derived)
#: 20 columns (v30, was 12): 12 gave 9px bars, too coarse; more columns cost
#: height because the cell is only 112px wide (see SPARK_SIZE).
#: Row starts at y=48 (v29, was 56): with the value in ROW_VALUE the gap between
#: value and chart was 25px and the cell read as hollow. The bar's bottom edge
#: now shares the 98px line with the sub row, so cells with a bar align with
#: cells that have a sub.
ROW_CHART = (48, 40, fs(18, 40))

#: 图左右各留 2%：块字符没有侧边距，贴边会顶到圆角上（真机上表现为
#: 第一根和最后一根被"啃"掉一个角）。107.52px 宽度刚好是 6 段 × 18px 的条
#: 和 20 列 × 5.376px 的波形共同的分母。
CHART_X = 2.0
CHART_W = 96.0


def _spark_size(cols: int) -> int:
    """按"`cols` 列正好铺满 `CHART_W`"反算字号。

    **不能直接用 `fs()`。** 那个函数的 `px` 参数是**视觉字高**，内部乘
    `LINE_BOX`（1.25）补偿行盒留白；而块字符的宽度是 1em = **fontsize 本身**。
    拿视觉字高去算宽度会多出 25%，然后被 `fontsizeAllowShrink` 默默压回来
    ——12 列那三年一直是这么跑的（名义 9px、实际 8.96px），只是没人察觉，
    因为结果碰巧接近。这里直接算 em，把那个巧合变成算式。

    向下取整，宁窄勿挤：字号是整数百分比，向上取整会让二十列的总宽超出
    几个像素，然后又是静默 shrink。
    """
    band_px = 112 * ROW_CHART[1] / 100.0        # 44.8
    em_px = 112 * CHART_W / 100.0 / cols        # 107.52 / 20 = 5.376
    return max(3, min(200, int(em_px / band_px * 100)))


#: 波形字号。数据侧 `core.spark.COLS` 一改，这里自动跟着走——两处写死的
#: 12 曾经靠人记得同步，现在写歪一个就是"二十列挤进按十二列算的字号"，
#: 被悄悄压扁，正是 v26 那次"字看着发灰"的真因。
SPARK_SIZE = _spark_size(SPARK_COLS)
#: 一列波形的边长（像素）。块字符是 1em 见方，所以这既是宽也是高。
SPARK_PX = 112 * CHART_W / 100.0 / SPARK_COLS        # 107.52 / 20 = 5.376
#: 块字符的**墨迹**高度 ≈ 0.8em。实测：字号 12%（5.376px）画出来的柱只有
#: 4.3px 高，不是 5.4px——字形在字框里还有上下留白。
#:
#: 两排之间的步进必须按墨迹算，不能按字号算。按字号算（5.376px）会在两排
#: 之间留下一道 **1px 的横向缝隙**，而且因为块字符是纯色方块，那道缝在真机
#: 上是一条贯穿整格的黑线，比"柱子断了"还显眼（v30 第一版就是这样）。
SPARK_STEP = SPARK_PX * 0.8

#: 两排波形的**上排**。下排复用 `ROW_CHART`，上排紧贴它头顶。
#:
#: 为什么要两排：块字符 1em 见方，想细就得缩字号，缩字号连高度一起缩。
#: 单排 20 列试过——柱子细到 5.4px，但整条线也从 9px 高塌成 4.3px，真机上
#: 成了一条贴底的虚线。拆成两排之后每排 8 档、合起来 16 档：柱子 5.4px 宽
#: × 10.8px 高，比原来 12 列时的 9×9 更细、更高，落差还小一半。
#:
#: 两个框都 `valign="bottom"`，所以上排的底（44.16+40 = 84.16%）正好落在下排
#: 墨迹的顶（48+40−3.84 = 84.16%）上——柱子接缝靠算术对齐，不是靠肉眼调。
ROW_CHART_HI = (ROW_CHART[0] - SPARK_STEP * 100.0 / 112, ROW_CHART[1], SPARK_SIZE)

#: One font size for every main value (v29/v31). Earlier sizes followed the
#: mid-row content (29px with a chart, 34px with a sub, 40px bare), so one page
#: showed three sizes and a 29px value read as "less important". All main values
#: use ROW_VALUE; charts live in ROW_CHART below. The value never yields space
#: to the chart: comparability across a row wins.

#: 段数。112px ÷ 18px 的字号 = 6.2 列，取 6。
BAR_SEGMENTS = 6
#: 填充用实心块，空档用**全角空格**：两者都是 1.0em，所以每一段的宽度相等，
#: 条不会随着档位变化左右抖。（`░` 只有 0.865em，上一版条抖就是它。）
BAR_FULL, BAR_BLANK = "█", "\u3000"


def bar_text(value, lo: float = 0.0, hi: float = 100.0,
             segments: int = BAR_SEGMENTS,
             full: str = BAR_FULL, blank: str = BAR_BLANK) -> E.Expr:
    """把 `lo`–`hi` 量程上的一个值画成段式字符条。

    每段一个三元：`($(custom:net_cpu)) >= 33 ? '█' : '　'`，用 concat 串起来。
    这是唯一能在"只有文字吃表达式"的前提下，让宽度随数据变形的办法。

    **量程必须显式给**（v31）。以前这里写死 0–100，于是每个"不是百分比"
    的量都得在数据侧先折算成百分比（温度曾因此在 `macstat` 里多算一个
    `ctp` 字段），折算率散在脚本里、注释里、场景里三处。现在量程跟着
    调用点走：温度 `lo=30, hi=100`，延迟 `lo=0, hi=120`，百分比不用写。
    表达式沙箱没有减法，而"减 lo 再除"在这里等价于"门槛整体平移"——
    门槛是构建期常量，平移在 Python 里算完再写进三元，比让 JS 算更省。

    第一段的门槛是**量程的 1%**，不是 1/6：一格 17% 宽时，一个 10% 的值
    会画成一根空条，看着像"没有数据"。宁可在低位压扁一点，也不要把
    "有事"画成"没事"—— 一根条最该保证的是"非零看得出来"。

    值不是数字时（`–`、空）JS 的比较恒为 false → 全空，读作"没有数据"，
    正好是想要的降级。
    """
    lo, hi = float(lo), float(hi)
    span = hi - lo
    if span <= 0:
        raise ValueError("量程要 hi > lo，收到 %r–%r" % (lo, hi))
    parts = []
    for i in range(segments):
        edge = lo + span / 100.0 if i == 0 else lo + span * (i + 1) / segments
        parts.append("(%s) >= %s ? '%s' : '%s'" % (value, "%g" % edge, full, blank))
    return E.Expr("concat(%s)" % ", ".join(parts))


@dataclass
class Cell:
    """一个格子的内容。`tone` 指主值的颜色 token。

    `mode` 决定中段画什么；`bar` / `spark` 只在对应档里用。

    阈值不做换色（2026-10-30 上机后推翻）：原来靠 `variable_value` 反馈把
    数字和条改成 warn / err，反馈本身是生效的（同一套机制在子页列表的高亮
    上能看到效果），但它**只在渲染那一刻求值**——变量后来变了，反馈不重算。
    实测：把 `net_cpu` 的初始值写成 92 启动，屏幕上是红色的；随后数据源把
    它刷成 11，数字跟着变成 11，红色留着不走。那不是"阈值"，那是开机时的
    快照，比不换色更糟（一个 11% 的 CPU 显示成红的）。
    所以阈值改成**说出来**：过线时把标签带右端的单位换成一句判定
    （`%` → `偏高` / `过载`），文字表达式每帧都重算，这才是能跟着数据走的
    那唯一一条通路。
    """

    value: object = ""
    label: object = ""
    sub: object = ""
    #: 主值颜色。只有四个来源，**没有第五种**：`fg` 量、`rx`/`tx` 方向、
    #: `acc` 名字或动词、`warn`/`err` 过线（v31，见 spec.py）。
    tone: str = "fg"
    bg: str = "bg"            # 底色 token
    sub_tone: str = "fg2"     # 注脚颜色
    label_tone: str = "fg2"   # 标签颜色
    unit: object = ""         # 标签带右端：b/s / % / °C / 台（可以是表达式）
    mode: str = "read"        # read / bar / spark
    bar: object = None        # 段条表达式，mode=="bar"
    spark: object = ""        # 块字符表达式，mode=="spark"：**下排**
    #: 波形的**上排**。两排合起来 16 档，见 `ROW_CHART_HI`——块字符 1em 见方，
    #: 只细不矮是做不到的，所以把高度拆成两排。
    #:
    #: 上排整排都是全角空格时（整段低于半高）它什么都不画，但图层仍在：
    #: 少一层就要动控件结构，那要换 STAMP，为一个"现在用不上"的形状付一次
    #: 全站换血不划算。
    spark_hi: object = ""
    dim: bool = False         # 整格压暗（禁用态、空态）
    track_opacity: float = 35  # 段条的底槽不透明度。十格里有九格是 0 的时候
                               # （灯页）要压到 16，否则满屏灰条看起来"都亮着"
    #: 整格染色用的 token。空串 = 不染。
    #:
    #: **只有异常格才染**（warn / err）。正常格留空底：一屏十格全染，
    #: 等于一格都没染——人在满屏颜色里分不出哪个要紧。
    #: 染法是**一层 13% 的淡底**，别的不加（v31 删掉了左边缘那道 3px 实条，
    #: 理由见模块头"形状只说类别"）。
    tint: str = ""
    #: 这一格的颜色跟着哪条指标走：`"net.cpu"` 是单条，`"net"` 是整个源，
    #: `"home"` 是首页哨兵（所有源里最严重的那档）。空串 = 不参与运行期染色。
    #:
    #: 唯一用途是让 `apply` 导出一份坐标↔指标的表，给 `scripts/tint.py` 用。
    #: 它**不影响渲染**——构建期那一版颜色照样按 `tone`/`tint` 画，染色器只是
    #: 在运行期按同一套档位重新推一次颜色。
    metric: str = ""
    radius: float = 12
    #: 状态层（`wash`）的不透明度。普通格 13（过线淡染），开关格 100（整块换色）。
    #: 两者共用一个图层：Companion 的改色端点只认**第一层** `usage=color`
    #: 的 box，多画一层也改不到，反而多一份"哪层才是真的"的疑问。
    wash_opacity: float = 13.0
    #: 运行期开关探针：`{"var": "bambu_raw", "path": ["p1s", "lid"], "on": ["开"]}`。
    #: 只被 `panel apply` 抄进染色表，渲染时**不用**——构建期拿不到那台打印机
    #: 的开关状态（它不是 `status.live()` 的四个源之一），所以一律先画"关"。
    switch: Optional[dict] = None
    #: 标签带右端的可用宽度（百分比）。带角标的格子要收窄。
    #:
    #: 单位和标签挤在同一行，单位是右对齐到 100% 的；`StatusCell` 的绿点
    #: 画在 90% 处，两者会叠在一起——实测"WAN 断开"四个字被点压掉半个。
    #: 所以留一个字段让子类把右边界缩回来。
    label_w: float = 100.0

    def face(self, t: Theme) -> int:
        """状态层（`wash`）在**构建期**该是什么颜色——也就是"关着 / 正常"。

        普通格返回 `tint or bg`：正常时同色叠同色，看不出来；过线时是 13%
        的淡染。动作格覆盖它（见 `ActionCell.face`）：关态是按键本色。
        """
        return t.color(self.tint or self.bg)

    def render(self, t: Theme) -> Style:
        st = Style()
        st.metric = self.metric
        st.switch = self.switch
        bg_color = t.color(self.bg)
        if self.dim:
            st.box(bg_color, radius=self.radius, opacity=55, id="bg")
        else:
            st.box(bg_color, radius=self.radius, id="bg")

        # Wash layer: always present. In the normal state it paints the background
# color over itself (invisible). Runtime tinting (v54) recolors existing layers
# via POST /api/location/P/R/C/style bgcolor and cannot add layers, so a cell
# without this layer could never leave the normal color.
# 13% opacity: below 10% is invisible on LCD backlight, above 20% tints white
# values. Switch cells are the exception (v55): wash_opacity=100 plus face()
# color, so one layer expresses both "over threshold" (light) and "on" (solid).
# No 3px side bar (removed v31): same color as the chart, so it read as part of
# the chart, and structure changing with state needs a rule to be read; a
# recolored background does not. usage="color" lets Companion find this box
# when recoloring instead of hitting the theme background.
        st.box(self.face(t), radius=self.radius, opacity=self.wash_opacity,
               id="wash", name="Wash", usage="color")

        if self.label:
            y, h, size = ROW_LABEL
            st.text(self.label, color=t.color(self.label_tone),
                    y=y, h=h, w=100, size=size, weight="medium",
                    halign="left", id="label")
            if self.unit:
                # 单位和标签同一行、贴着右边缘：合起来读是一句话「下行 b/s」。
                st.text(self.unit, color=t.color("fg3"),
                        y=y, h=h, w=self.label_w, size=fs(10.5, 20), weight="medium",
                        halign="right", id="unit")

        if self.mode in ("bar", "spark"):
            # v29：值和 `read` 走同一个行框、同一个字号、同一种垂直对齐
            # （居中）。v28 这里用的是 `ROW_VALUE_CHART`（29px）+ 底对齐，
            # 于是带图的格子和不带图的格子差 5px 字号、差 9px 基线——并排
            # 一眼就是"这俩不是一回事"。
            vy, vh, vsize = ROW_VALUE
            st.text(self.value, color=t.color(self.tone),
                    y=vy, h=vh, w=100, size=vsize, weight="bold",
                    halign="left", id="value")
            cy, ch, csize = ROW_CHART
            if self.mode == "bar":
                # 轨道先画、填充后画。两层用同一个字符、同一个字号、同一个
                # 位置，只有颜色不同 —— 对齐靠"是同一串字"保证。
                # 轨道 35% 不喧宾夺主：它是量程的底，不是数据。
                st.text(BAR_FULL * BAR_SEGMENTS, color=t.color("fg3"),
                        x=CHART_X, y=cy, h=ch, w=CHART_W, size=csize,
                        weight="bold", halign="left", valign="bottom",
                        opacity=self.track_opacity, id="track", name="Track")
                st.text(self.bar if self.bar is not None else bar_text(0),
                        color=t.color(self.tone), x=CHART_X, y=cy, h=ch,
                        w=CHART_W, size=csize, weight="bold", halign="left",
                        valign="bottom", id="chart", name="Chart")
            else:
                # 两排。上排可能整排都是全角空格（整段低于半高），那时它
                # 不画也不影响什么——但**不能省掉这个图层**：省了以后
                # 上排一旦有值就要改控件结构，而那要换 STAMP。
                hy, hh, _ = ROW_CHART_HI
                st.text(self.spark_hi, color=t.color(self.tone),
                        x=CHART_X, y=hy, h=hh, w=CHART_W, size=SPARK_SIZE,
                        weight="bold", halign="left", valign="bottom",
                        id="chart_hi", name="Chart hi")
                st.text(self.spark, color=t.color(self.tone),
                        x=CHART_X, y=cy, h=ch, w=CHART_W, size=SPARK_SIZE,
                        weight="bold", halign="left", valign="bottom",
                        id="chart", name="Chart")
            return st

        # v29：没有注脚也走 `ROW_VALUE`。以前这里有一档 40px 的
        # `ROW_VALUE_NOSUB`（"一格只放一个数就撑满"），结果是同一页里
        # 有注脚的 34px、没注脚的 40px——两个数并排，大的那个并不更重要。
        y, h, size = ROW_VALUE

        # 左对齐（v31，原先是居中）：标签、主值、注脚、图四条的左边缘落在
        # 同一条线上，一格才立得住。居中的数字像按钮，不像读数——而且
        # `bar`/`spark` 那两档本来就是左对齐的，一页里并存两套对齐方式，
        # 用户在 MAC 页上第一眼就指出了"负载那个是居中的，不太一样"。
        st.text(self.value, color=t.color(self.tone),
                y=y, h=h, w=100, size=size, weight="bold",
                halign="left", id="value")

        if self.sub:
            y, h, size = ROW_SUB
            st.text(self.sub, color=t.color(self.sub_tone),
                    y=y, h=h, w=100, size=size, weight="medium",
                    halign="left", id="sub")
        return st


@dataclass
class StatusCell(Cell):
    """主值旁边带一个状态点的格子。用于"在线/离线"这种二值判断。

    点用 box 画（半径半格的方块 + 大圆角），比画一个圆层省事，
    在这个尺寸上肉眼分不出差别。

    点是**红绿灯**：形状永远在（这类格子就有这颗点），变的是颜色。
    和动作卡左上那道短条一样，属于"形状说类别、颜色说状态"里的后者。
    """

    dot_tone: str = "ok"
    dot_on: bool = True
    dot_size: float = 9
    # 点画在 x=90% 处、直径 9%，所以单位文字的右边界要退到 84%（实测 85 仍会
    # 压到点的左沿一格像素，而这一格像素正好是"开"字的最后一笔）。
    label_w: float = 84.0

    def render(self, t: Theme) -> Style:
        st = super().render(t)
        st.box(
            t.color(self.dot_tone) if self.dot_on else t.color("fg3"),
            x=90 - self.dot_size / 2, y=4,
            w=self.dot_size, h=self.dot_size,
            radius=self.dot_size / 2, id="dot", name="Dot",
        )
        return st


@dataclass
class ActionCell(Cell):
    """动作卡：**点一下会改变什么**。和数据卡在形状上必须分得开。

    为什么需要这个类（v9）
    --------------------
    改版前很多格子长得一模一样，但有的点了只是下钻（看详情），有的点了
    立刻关灯、跑脚本、切网络出口。结果是两个极端：要么不知道能按，
    要么不敢按——而"不敢按"比"不知道"更伤，它会让整块屏退化成一张图。

    所以动作卡有一处和数字卡不同的**结构**，不靠文案暗示：

        数字卡   平平一块底，中段是一个读数
        动作卡   左上角一道短色条，中段是一个动词

    （原文这里还写着"底色抬一档（bg2）"，代码里从来没有——底色一直是
    `bg`。v31 把这句话删了：文档里写着一件没做的事，比没写更坏。）

    为什么是短色条而不是描边：描边要同时改 borderWidth 和 borderColor，
    浅色主题下 1px 边框几乎看不见（compass.py 里为高亮踩过同一个坑）；
    一道 28×3 的实心条在四套主题下都是同一件事，且占不到任何文字位置。

    这条短条是**类别标记**，不是状态标记：有它 = 这格能按，颜色永远是
    `acc`，不随数据变。v31 定的分工就是"形状只说类别"——所以它和那道
    已删的告警竖道不是同类东西：那道竖道只在过线时出现，是拿形状表达
    状态，读的人没有规则就读不懂。

    为什么不做"执行中 / 成功 / 失败"三种外观：Companion 的反馈只在渲染
    那一刻求值（见 Cell 的说明），变量后来变了它不重算——那样做出来的
    "执行中"会永远停在"执行中"。回执只能靠**状态本身变化**来表达：
    灯关了，条就空了；出口切了，节点名就变了。
    """

    marker_w: float = 28
    marker_h: float = 3
    #: 动作格的状态层是**实心**的（v55）：关着时铺"按键本色"，开着时换更亮的
    #: 混色。100% 而不是 13%——13% 的语义是"过线淡染"，而"开着"不是异常。
    wash_opacity: float = 100.0

    def face(self, t: Theme) -> int:
        """关着时的按键本色。

        `lit_actions` 的主题用 `acc_bg`（按键区整体浮起来），其余主题用底色。
        原来这件事是 `replace(self, bg="acc_bg")` 做的——把底色层整个换掉；
        现在底下那层永远是主题真底色，浮起来的是**状态层**。区别不只是好看：
        底色层从此在每套主题里说的是同一件事（"这是面板的底"），
        而"这块能按"归状态层，运行期改色改的也是它。
        """
        return t.face_off()

    def render(self, t: Theme) -> Style:
        st = super().render(t)
        st.box(t.color("acc"), x=0, y=0, w=self.marker_w, h=self.marker_h,
               radius=self.marker_h / 2, id="mark", name="Mark")
        return st

