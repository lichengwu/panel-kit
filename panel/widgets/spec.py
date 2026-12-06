"""格子标准：一块 112×112 的屏上，只有五种形状、四种颜色。

为什么要有这一层
----------------
v30 之前，每个场景各写各的 `Cell(...)`。看着都差不多，实际上每页都自己
决定"要不要注脚""条的量程是多少""值用哪个颜色 token"，于是同一块屏上
长出了三套字号（v29 已合并）、两套对齐（v31 合并）、几处只有某页才有的
小装饰。用户的原话是：

    "我建议你看看所有的模块，定义好类似这样的展示方式，然后统一标准。
     只是内容、颜色或者数据不一样，但展示形式要统一。"

标准写在**代码里**而不是文档里，才有约束力：场景不再拼 `Cell(...)`，
只从这里取形状。改一处配色 / 一行对齐，全站跟着改。

三层 + 两个角标
===============
不管哪个形状，骨架都一样（百分比坐标，见 `cell.ROW_*`）：

    ┌──────────────────────────────┐
    │ 标签                     单位 │  ① 标签带    y 4–22，13px
    │                              │
    │ 值                           │  ② 主值      y 24–70，34px
    │                              │
    │ 第三层：图 或 注脚            │  ③ y 48–88（图）/ 73–93（注脚）
    └──────────────────────────────┘
      角标：左上短条 = 能按（动作卡）；右上圆点 = 通不通（状态卡）

**第三层只能有一个。** 图和注脚回答的是两个不同的问题（"怎么变的"和
"另一个数是多少"），硬塞进同一格会在 84% 的位置叠字。哪一格两个都需要，
说明那一格该拆成两格，或者那个注脚本来就不该上屏。

五种形状
========
形状按"第三层放什么"分，其余两层恒定：

    reading  第三层 = 注脚，或者什么都不放
             一次性读数：还剩多少、几台、哪个节点
    meter    第三层 = 段条（有量程）
             百分比 / 有安全线的量：CPU、内存、温度、延迟
    trend    第三层 = 波形
             趋势本身是信息：下行、上行
    state    reading + 右上圆点
             二值状态：WAN 状态、集群状态
    action   reading + 左上短条
             点一下会改变什么：全关灯、主题、四个高频动作

**"两行主值"没有第六种形状**（v31 删）。它当年只为 PVE 的"存储余量"
一格存在，而那一格其实不需要两行——卷名是注脚，不该挤进主值。少一种
形状，就少一句"哪个例外"。

文案预算
========
数字是像素算出来的，不是凭感觉定的。112px 宽、扣除左右各 2%：

    标签    ≤ 4 汉字   （13px × 4 = 52px，右边还要留给单位）
    单位    ≤ 4 半角   （10.5px，和标签同一行；判词也是这个槽）
    主值    ≤ 6 半角   （34px × 6 = 122px —— 超过会被 shrink 压小，
                          所以 6 是"还能保持 34px"的上限，不是"放得下"）
    注脚    ≤ 12 半角  （12px，一格 96px 宽）

**单位槽只写不带量级的单位**（`%`、`°C`、`B/s`、`台`、`条`、`处`、`盏`、`ms`）。
量级前缀（K / M / G）留在值里，因为前缀要跟着数一起缩放（`15M` 掉到
`240K`），拆到两个槽必然不同步。

颜色只有四个角色
================
    fg      量：数字、判定词（正常 / 全关 / 开着）
    rx/tx   方向：进（冷）、出（暖）—— 只给速率类
    acc     不是"量"的东西：名字（出口节点）、动词（全关灯）
    warn/err 过线

外加两条"不占颜色"的：
    注脚 / 单位 / 轨道   fg2 / fg3，永远是辅助信息，不参与语义
    整格淡染（13%）      只有过线才有，是**唯一的"整格"信号**

`ok`（绿）留给状态点——它是红绿灯，不参与上面的分工。
"""
from __future__ import annotations

from ..core.i18n import t as _t
from .cell import (ActionCell, Cell, StatusCell, bar_text)

#: 温度条的量程。**不是 0–100**：M4 空闲就 45–55°C，0 起点会让"什么都没干"
#: 也亮四成条。30 是这台机器的冷端，100 是降频点。挪到这里之后
#: `scripts/macstat` 不再折算 `ctp`/`gtp`——量程只有一个出处。
TEMP_RANGE = (30.0, 100.0)

#: 硬盘温度的量程：25–60°C。
#:
#: 和 `TEMP_RANGE` 分开，是因为**硬盘和 CPU 的温度尺度完全不同**：一块 WD
#: 紫盘待机 33°C、满载 42°C、到 55°C 已经该查风道了；而 CPU 45°C 才算刚
#: 睡醒。用 CPU 那套 30–100 量，硬盘的条永远只有 5% 高——看起来像"这格坏
#: 了"。这和第二套量程存在的理由（见 `temperature()` 的注释）是同一条，
#: 只是对象换成盘。
DISK_TEMP_RANGE = (25.0, 60.0)

#: 延迟条的量程（毫秒）。60 是"偏慢"线、120 是"很慢"，所以满格定在 120：
#: 120 以上再涨也还是"满"，反正判词已经换了词。
LAT_RANGE = (0.0, 120.0)

# ----------------------------------------------------------------------
# 五种形状
# ----------------------------------------------------------------------

def reading(label: object, value: object, *, unit: object = "", sub: object = "",
            tone: str = "fg", tint: str = "", metric: str = ""):
    label = _t(label) if isinstance(label, str) else label; unit = _t(unit) if isinstance(unit, str) else unit; sub = _t(sub) if isinstance(sub, str) else sub
    """三层里的第一、二、三层各放一样：标签 + 值 +（可选）注脚。

    `metric` 只有整格染色的格子才需要（首页哨兵和领域格）——它们的颜色
    跟着"整个源"走，而这个口径在 cell 里看不出来。单条指标的格子走
    `meter()` / `state()`，指标名由那两个函数自己带上。

    **这里没有 `switch`**（v55 试过又拿掉了）：读数的"开着"已经由主值和
    单位槽说出来（`开着` / `62% 开`），底色再亮一遍是第三遍。更要紧的是
    亮底上灰注脚只有 2.6:1，而注脚放的是真信息（`湿度 18% / 28%`）——
    要么把注脚也一起提亮，那一格就成了一块白字的亮砖，和旁边九格不像
    同一套东西。开关的底色留给"能按的东西开没开"，见 `action()`。
    """
    if isinstance(value, str):
        value = _t(value)
    return Cell(label=label, value=value, unit=unit, sub=sub,
                tone=tone, tint=tint, metric=metric)


def meter(ctx, src, key, label, value, *, unit="%", pct=None,
          lo=0.0, hi=100.0):
    label = _t(label) if isinstance(label, str) else label; unit = _t(unit) if isinstance(unit, str) else unit
    """有量程的量：值 + 段条，过线时换判词、换色、加淡染。

    `pct` 是条的刻度值，默认跟 `value` 一样。**两者分开是因为它们常常
    不是同一个数**：温度主值写 °C、条的量程是 30–100；连接数主值写"条"、
    条画的是占上限的百分比。
    """
    return Cell(label=label, value=value,
                unit=ctx.verdict(src, key, unit),
                mode="bar", bar=bar_text(value if pct is None else pct, lo, hi),
                tone=ctx.tone(src, key), tint=ctx.tint(src, key),
                metric="%s.%s" % (src, key))


def trend(label, value, *, unit, spark, spark_hi, tone):
    label = _t(label) if isinstance(label, str) else label; unit = _t(unit) if isinstance(unit, str) else unit
    """趋势是信息本身：值 + 两排块字符波形（16 档，见 `core/spark.py`）。

    波形没有"过线"这回事——它回答的是"刚才有没有冲高"，不是"现在好不好"，
    所以这里不收 `src`/`key`，也就不可能被染色。
    """
    return Cell(label=label, value=value, unit=unit, mode="spark",
                spark=spark, spark_hi=spark_hi, tone=tone)


def state(ctx, src, key, label, value, *, sub="", unit=""):
    label = _t(label) if isinstance(label, str) else label; sub = _t(sub) if isinstance(sub, str) else sub; unit = _t(unit) if isinstance(unit, str) else unit
    """二值状态：值 + 右上角一颗红绿灯。"""
    return StatusCell(label=label, value=value, sub=sub,
                      unit=ctx.verdict(src, key, unit),
                      tone=ctx.tone(src, key), tint=ctx.tint(src, key),
                      dot_tone=ctx.dot(src, key),
                      metric="%s.%s" % (src, key))


def gauge(label, value, *, pct=None, lo=0.0, hi=100.0, unit="", tone="fg"):
    label = _t(label) if isinstance(label, str) else label; unit = _t(unit) if isinstance(unit, str) else unit
    """只有量程、没有安全线：画条，但不判档、不染色。

    和 `meter()` 的差别只有一条——**颜色归谁定**。meter 要一份 `Metric`
    登记（过线换判词、换色、整格淡染），gauge 什么都不要。因为有些量
    压根没有"过头"这回事：

        打印进度  100% 是好事，染红就是报假警
        AMS 湿度  它的好坏由"能不能直接打"决定，不由百分比大小决定，
                  而那个判断在 `scripts/bambu` 里（判词随数据一起下来）

    形状和 meter 完全一致（同一套 `Cell`、同一个 `bar_text` 段条），
    一页里并排放不会看出是两套东西。
    """
    return Cell(label=label, value=value, unit=unit, mode="bar",
                bar=bar_text(value if pct is None else pct, lo, hi), tone=tone)


def temperature(ctx, src, key, label, value):
    label = _t(label) if isinstance(label, str) else label
    """温度：主值是 °C，条的量程是 30–100（见 `TEMP_RANGE`）。

    单独一个入口，是因为"温度条"是全站唯一一个**量程不是 0–100** 的
    百分比条。写成一个名字，量程就只有一处；写成 `meter(..., lo=30)`，
    下一个加温度格的人会写 `lo=0`，然后那条永远满格。
    """
    return meter(ctx, src, key, label, value, unit="°C",
                 lo=TEMP_RANGE[0], hi=TEMP_RANGE[1])


def disk_temperature(ctx, src, key, label, value):
    """硬盘温度：量程 25–60（见 `DISK_TEMP_RANGE`），和 CPU 温度不是一套尺子。"""
    return meter(ctx, src, key, label, value, unit="°C",
                 lo=DISK_TEMP_RANGE[0], hi=DISK_TEMP_RANGE[1])


def action(label, value, *, sub="", tone="acc", switch=None):
    label = _t(label) if isinstance(label, str) else label; sub = _t(sub) if isinstance(sub, str) else sub
    """能按的格子：左上短条 + 一个动词。

    `switch` 给"有持久状态"的按键用（舱灯）：探针说清它现在开着还是关着，
    运行期染色器据此把整块底色换成"开着"那一档。不传就是一次性动作
    （全关灯、主题、回家），点亮与否没有意义——它们永远停在关态。

    带了 `switch` 的格子**主值和标签都用 `fg`（白）**，不再用 `acc`：
    底色一亮，浅蓝的 acc 在它上面只有 2.6:1，那个大字就读不清了（实测
    截图对比过）。状态本来也不靠字色说——它靠底色。白字在亮底上 5.8:1。
    """
    if switch:
        tone, label_tone = "fg", "fg"
    else:
        label_tone = "fg2"
    if isinstance(value, str):
        value = _t(value)
    return ActionCell(label=label, value=value, sub=sub, tone=tone,
                      label_tone=label_tone, switch=switch)


def switch(var, path, on=("开",)):
    """一个开关探针：`(哪个变量, 哪个字段, 什么值算开着)`。

    三个参数都故意用最笨的写法，因为读它的是 `scripts/tint.py`——
    那个脚本**不 import panel 包**（屏上 exec 的 python 是系统 3.9，
    仓库里任何一个新语法都会让它整条链断掉）。所以表达式引擎那套
    `$(custom:...)` / jsonpath 在这里用不上，只能用"变量名 + 点号路径 + 字符串"。
    """
    if isinstance(path, str):
        path = path.split(".")
    return {"var": var, "path": list(path), "on": [str(x) for x in on]}
