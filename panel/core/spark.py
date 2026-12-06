"""波形：一串字节/秒 → **两排**块字符。全仓库唯一的一份算法。

为什么单独一个模块
------------------
这条线原来有两份实现，写在两个地方、长得像但不是一回事：

    router/netpanel.uc   有平方律压缩、平线判定、最低画 ▃    （NET 页）
    scripts/macstat      朴素线性 round 到 8 档               （MAC 页）

同一块屏上的两根线，读法一样、形状不一样——NET 的波形"掉一半看得见"，
MAC 的波形"5M 掉到 3.5M 只差一格"。用户的原话是「NET 那边也有一个上下行，
可以按这种方式去做，看看能不能变成一个引用，或者在设计上做一个复用」。

所以算法搬到这儿，两边都从这里取。**但只有一半是真的共用**：macstat 是
Python，能直接加载这个文件；netpanel.uc 跑在路由器的 ucode 里，import 不了
Python。那边是一份**逐行镜像**，常量对照表写在 `router/netpanel.uc` 的
`SPARK_*` 段里，两份必须同时改。

真正的收益不在"省了几行"，在于**列数只有一个真相**：`COLS` 被 `cell.py`
拿去除以格子宽度算字号。以前数据侧写 12、画的那侧也写 12，靠人记得同步；
现在写歪一个，字就会被挤到放不下——错得看得见。

为什么是两排（v30）
-------------------
用户说「柱子有点宽，能不能再细一点，这样那个线会更柔和」。块字符是
**1em 见方**的：想让它窄，就得缩字号，而缩字号会**同时**把它压矮。
单排 20 列试过——柱子从 9px 细到 5.4px，但整条线也从 9px 高塌成 4.3px，
真机上就是一条贴在底边的虚线，"柔和"变成了"没有"。

所以把高度拆成两排：每排 8 档，合起来 **16 档**，柱子 5.4px 宽 × 10.8px 高。
比原来 12 列时的 9×9 更细、更高、档位多一倍——这才是"更柔和"的完整解。
单排 8 档换 16 档不是为了精度，是为了**相邻两柱的落差变小**：落差小了，
一串柱子看起来才像一条线。

谁能加载它（重要）
------------------
本模块**只 import 标准库**，不许反过来 import `panel` 里的任何东西。
`scripts/macstat` 是按**文件路径**直接加载它的，不经过 `panel/__init__.py`
（那个 `__init__` 会拉起 build / geometry / 六个场景，一个 5 秒跑一次的
采集脚本不该背那个）。哪天这里加了一行 `from .theme import ...`，macstat
就会在凌晨三点崩在一次采集里。

算法本身的三条取舍
------------------
1. **归一化按窗口自己的最大值**，不跨方向、不跨时间。下行 30M 配上行 2M
   时两格各自撑满，形状都看得见。代价是"条有多高"不能横向比——绝对值
   永远由上面的数字回答，波形只回答"刚才有没有冲高"。
2. **纵轴线性**（v30 从平方律改回来）。平方律是 8 档时代的补偿：8 档里
   顶部 30% 的变化占不到 2 格，所以拿 p² 把顶部拉开。16 档之后一档是
   6.25%，"400M 浮动 50M"（12.5%）本身就是两档，不需要再拉。而平方律
   在 16 档下会把**低段压死**：30% 的值平方后只剩 9%，落进最低档，于是
   一段从 0 爬起来的下坡被画成一排等高的小桩，形状没了。线性还有个好处
   是"半高 = 峰值的一半"，读起来不需要换算。
3. **最低画 3/16**，不画 1/16。5.4px 的柱子里 1/16 只有 0.34px，和相邻的
   高柱之间是一道缝，"低"看起来像"断了"。3/16 约 1.6px，看得见，又和
   真正的零流量（贴底的 ▁）分得开。
"""
from __future__ import annotations

#: Column count. One number drives three things: how many columns the data
#: side accumulates, the width of a column, and the windows that must divide
#: evenly (NET 60 samples / 3 = 20 columns; MAC 20 samples x 5s).
#: 20 (v30, was 12) because 112px x 96% = 107.52px / 20 = 5.376px, which the
#: integer-percent fontsize field reproduces exactly: at size 12, 1em = 5.376px
#: and twenty columns fill the width with nothing left over. 18 columns gives
#: 5.973px, rounds to 5.824px and leaves 2.7px on the right, which reads as
#: "the line stopped short". The count follows the cell width, not feel.
COLS = 20

#: 八档高度。宽度全是 1.0em（实测：块字符是全角，`░` 是 0.865em 所以弃用）。
BLOCKS = "▁▂▃▄▅▆▇█"

#: 填充两侧都用全角空格：它也是 1.0em，所以"补了几格"不会让整条线左右漂。
PAD = "\u3000"

#: End guards are a bug fix, not decoration. Companion runs text.trim()
#: before drawing and U+3000 padding is JS whitespace: a low-traffic frame loses
#: its left padding and the sparkline shifts left over the previous frame; an
#: all-low row trims to "" and draws nothing, leaving stale bars. Guard char is
#: U+200B ZERO WIDTH SPACE: not in the trim set, zero advance, so columns,
#: width and font-size are untouched. Never U+FEFF (in trim set) or U+2800
#: (0.7em wide, squeezes 20 columns).
GUARD = "\u200B"

#: 两排拼起来的总档数 = 8 × 2。
LEVELS = len(BLOCKS) * 2

#: 归一化的地板，字节/秒。低于这个一律按最低档画。
#:
#: 没有它的时候（netpanel 原来的实现）深夜只有 3KB/s 的心跳，窗口最大值
#: 就是 3K，于是整条线画成满格 ████——数字写着 `3K`，图写着"顶到上限"。
#: 128KB/s 约等于一条 1Mbps 的流，是个"确实有人在用"的门槛。
FLOOR_BPS = 128 * 1024

#: 判"平"的门槛：窗口内极差小于峰值的 4% 就画一条平线，不按峰值归一化。
#:
#: 恒定的流（上行一直 2.4M）归一化后每格都等于最大值 → 全 █，一整面墙，
#: 读起来像"顶到上限了"。平线画在半高：贴底会和"真的没流量"混掉。
#: 4%（不是 15%）只挡真正的恒定流，日常 400M 上下浮 50M 要能看出起伏。
FLAT_RATIO = 0.04

#: 最低画到第 3 档（16 档里的 18.75%，约 1.6px）。见模块头第 3 条。
MIN_LEVEL = 3

#: 平线画在第 8 档（正好半高 = 下排满格）。
FLAT_LEVEL = len(BLOCKS)


def _levels(samples, cols, per_col, floor):
    """一串字节/秒 → 定长 `cols` 个 0–16 的档位。特殊态（零流量 / 平线）
    也在这一步定死，画的那侧只负责查表。"""
    buckets = []
    step = max(1, int(per_col))
    for i in range(0, len(samples), step):
        group = samples[i:i + step]
        buckets.append(max(int(v) for v in group))
    buckets = buckets[-cols:]
    pad = [None] * (cols - len(buckets))      # None = "这段没数据"，补全角空格

    peak = max(buckets) if buckets else 0
    if peak <= 0:
        # 真的一点流量都没有：贴底一条，占位但不假装有起伏。
        return pad + [0] * len(buckets)

    span = max(peak, int(floor))
    if span - min(buckets) < span * FLAT_RATIO:
        return pad + [FLAT_LEVEL] * len(buckets)

    out = []
    for v in buckets:
        # 千分比 → 档位。16 档下一档是 6.25%，p=1000 时正好是 LEVELS。
        # 用整数千分比而不是浮点：路由器的 ucode 侧要算出**一模一样**的字符，
        # 两边都必须走整数。
        p = int(v * 1000 / span)
        lv = int(p * LEVELS / 1000)
        out.append(max(MIN_LEVEL, min(LEVELS, lv)))
    return pad + out


def render(samples, cols: int = COLS, per_col: int = 1,
           floor: int = FLOOR_BPS):
    """一串字节/秒 → `(上排, 下排)` 两个定长 `cols` 的字符串。

    `per_col` 每几个采样压成一列，取这一组的**最大**值。取平均会把尖峰
    抹平，而"刚才有没有冲上去"正是这条线要回答的。NET 页是 1 秒一采、
    3 个一列（60 秒窗口）；MAC 页是 5 秒一采、1 个一列（100 秒窗口）。
    两个窗口长度不同，但"一列一段时间、右端是现在"的读法一样。

    样本不够 `cols` 列时**左边补全角空格**（不是补最低档）：补 ▁ 等于说
    "那段时间是零流量"，而我们并不知道那段时间是多少。

    两排怎么拼：档位 0–8 全画在下排（0 → ▁，8 → █）；9–16 下排固定满格，
    上排画 1–8（9 → 上排 ▁）。因为块字符从底部生长、两排字框紧贴，上下
    两段接起来就是一根连续的柱子。

    返回值两端**各带一个 `GUARD`**（零宽），防 Companion 的 `trim()` 把补位
    空格吃掉——见 `GUARD` 的注释，那一条是 v32 修的"残留"。
    """
    if not samples:
        # 一点历史都没有：一整排补位（不是空串）。空串会被 trim 成空串、
        # 被 `if(!I) return` 跳过，旧柱子就留在屏上了。
        blank = PAD * cols
        return GUARD + blank + GUARD, GUARD + blank + GUARD

    lo, hi = [], []
    for lv in _levels(samples, cols, per_col, floor):
        if lv is None:
            lo.append(PAD)
            hi.append(PAD)
        elif lv <= len(BLOCKS):
            lo.append(BLOCKS[max(0, lv - 1)])
            hi.append(PAD)
        else:
            lo.append(BLOCKS[-1])
            hi.append(BLOCKS[lv - len(BLOCKS) - 1])
    return GUARD + "".join(hi) + GUARD, GUARD + "".join(lo) + GUARD
