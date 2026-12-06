"""BAMBU —— 两台拓竹打印机。一页十格 + 两颗旋钮，一台一颗。

数据从哪来
----------
    trigger:bambu-poll  每 10 秒 → exec `scripts/bambu stat` → bambu_raw

和 MAC / NAS 同一条路子：面板的表达式沙箱只会 concat / jsonpath / join，
不会算分钟、不会把 `gcode_state` 翻成中文，所以"打印到哪了"必须先由
`scripts/bambu` 算好、压成一份扁平 JSON。

**每条写命令也回整份状态**（`scripts/bambu` 的 light / pause / speed）。
面板一次变量写入就能同时翻格子和写回执——这是 v52 修"点一下反应特别慢"
的做法，理由见下面第三节。

为什么是 10 秒而不是 5 秒
-------------------------
打印是个慢过程，进度一分钟才动 1–2 个百分点。5 秒刷新只会让剩余时间在
`1:23` / `1:24` 之间来回跳，看着像在抽风。按键当场的反馈不再依赖这条轮询
（写命令自己带回状态），所以 10 秒只影响"没人按键时的自动刷新"。

一行一台（v64：状态+进度合并，空位给速度档）
------------------------------------------
    ① 状态+进度   ② 速度档   ③ 剩余   ④ 温湿度   ⑤ 舱灯     ← P1S
    ① 状态+进度   ② 速度档   ③ 剩余   ④ 温湿度   ⑤ 舱灯     ← P2S

v64（2026-12-05，用户）：①② 原来是状态、进度两格，合并成一格——
有进度 = 打印中（百分比 + 条），无进度 = 未打印；空出来的位置给
速度档，**按一下升一档**（静音→标准→运动→狂暴→循环），按完主值
立刻换档名。剩余/温湿度/舱灯不动，信息零丢失。设计稿见
`docs/shots/bambu-v64-design.png`。

按维度分列（左列全状态、右列全进度）看着更像报表，但横向对比时眼睛要
跨过 5 格；而两台机器多数时候只有一台在跑，空着的那台占满整行反而浪费。
一行一台，扫一眼就知道哪台在动。

五格的来历（v50 → v52，用户逐条定的）
====================================

**一、喷嘴和热床合并成一格。** 两个温度本来是一对（同一炉、同一个时刻），
拆成两格是让"喷嘴·热床"这五个字占两遍标签带。

目标温度**不上屏**：升温阶段 `gcode_state` 是 `PREPARE`，状态格已经说了
"预热"，而 220 显示成 219 是常态——写「目标 220」只会让人以为一直没到位。

也不给温度配条：条的满格是构建期常量，而目标是随材料变的（PLA 220 /
PETG 250 / ABS 270），固定量程的条会撒谎。

**二、湿度和温度同一行大字（v52）。** v51 是主值喷嘴、副行 `床60° 湿30%`，
用户的反馈是"度数跟湿度能不能在一行大字"，于是主值变成 `22° 23%`——
喷嘴和 AMS 湿度靠 `°` / `%` 两个单位自解释，不需要标签。

代价是热床降成副行 `床 19°`。这不是随便挑的：三个数里热床是唯一
**"看一眼知道没出事就行"**的那个——它不预测任何事情，而喷嘴温度告诉你
有没有堵、湿度告诉你耗材还能不能直接用。

判词（干燥 / 该烘）仍然不上屏：它要占标签带右端那一槽，而整格已经塞了
两个带单位的数字。数字在，60% 这条线不用屏来提醒（真越线了去 App 烘料）。

**三、舱灯在格子里，但不再是"发完等下一次轮询"（v52）。**
v51 上机后用户说"点一下反应特别慢"。查下来是两件事叠在一起：

  * 按键那条动作链是 `light` + `stat` 两条 exec，串起来 2.2 秒；
  * 更糟的是 P1S 的 `lights_report` 要 2–4 秒才跟上，紧跟的 `stat` 常常
    读到**旧值**——屏上不翻，要等下一轮 10 秒轮询才翻。

现在的做法：`light` 读缓存（上一轮 stat 写的，最多 10 秒旧）判断方向，
直接连上发一包、**不等报表**，然后自己吐出整份状态（灯已翻转）。一次
写入就把格子翻过来，实测 0.89 秒。剩下那 0.7 秒是打印机自己的 TLS 握手
（TCP 5ms / TLS 700ms，连三次都一样），除非养一个常驻进程握着连接，
否则换不掉——不值得为一个灯做这件事。

乐观更新的风险用 `scripts/bambu` 的 `_PENDING` 挡：下一轮 stat 如果读到
打印机还没认的旧值，屏上保持我按下的那个，8 秒后或打印机认了才放手。
没有这一步，屏会"翻过去又翻回来"，比慢更像坏了。

**舱灯的底色 = 开关状态（v55）。** 用户的原话是"开的时候背景有点亮，
关的时候能不能跟其他的一样"。现在这一格挂了一个开关探针
（`spec.switch(RAW, "p1s.lid", on=("开", "闪"))`），运行期染色器按它把
整块底色换成"开着"那一档——不用等下一次 apply、更不用重启。`闪` 必须
算开着：P1S 的灯会闪，只认 `开` 会让闪烁的灯显示成关。

**四、K1 / K2 一台一颗（v52）。** v51 是 `pause both` / `speed both`，
用户的原话是"相当于把两台的东西硬放到一起了"。现在：

    K1 = P1S：按 = 暂停/继续，转 = 速度档（顺时针变快）
    K2 = P2S：同上

**按**留给暂停，因为它会改变现实（12 小时的打印停在半空、热床还烧着），
所以要两道确认（`_arm_ok`，60 秒窗口，和 `act.py` 同一套文件 mtime 计时器）。
**转**给速度档：随时可逆，转一格就是一格，不需要确认。这也是这一页第一次
用上旋钮的旋转——K1/K2 以前是"只按不转"（见 `Action.rotate_left`）。

两台都在打时要按两下，这是有意的：**按之前你得知道自己在停哪台**。
"两台一起停"听起来省事，代价是停错了没有后悔药。

被否掉的（都写下来，免得第五次又绕回来）
--------------------------------------
  * **`pause both` / `speed both`**：v51 的做法，被"两台硬合并"这条否掉。
  * **停止打印**：不可恢复、进度全丢。面板上误触的代价太大，回 App 做。
  * **AMS 烘干**：要选单元 + 温度 + 时长，一格条屏表达不了。
  * **AMS 四槽耗材**：112×112 放不下 4 个槽的"类型 + 颜色 + 余量"。
    真要看就单独做 AMS 页，P2S 上有两个单元（AMS 2 Pro + AMS HT）。
  * **风扇转速**：见 MAC 页的教训，只有噪声没有决策。
  * **舱温**：P2S 的报文里根本没有 `chamber_temper`；P1S 有，但报 5°C
    （房间 20 度）——那个数从出厂起就是摆设。有实证，不是猜的。
  * **WiFi 信号**：只有出问题才看，那时候去看 App 更快。
  * **层数 + 进度条同格**：条和注脚抢同一层（校验项 E15）。
"""
from __future__ import annotations

from panel.core import expr as E
from panel.core.actions import Acts
from panel.core.context import REPO_ROOT
from panel.core.scene import Action, PageSpec, Scene, Slot, VarDecl
from panel.widgets import spec

#: 采集/操作脚本。路径相对仓库根（`cwd` 由 exec 给），和 `act.py` 一个规矩：
#: 不给 `cwd` 就是 Companion 进程自己的工作目录，而它是从 `/` 拉起来的。
CMD = "python3 scripts/bambu"

ACT_TIMEOUT = 12000

RAW = "bambu_raw"


def _f(side: str, key: str, default: str = "—", empty_ok: bool = False) -> E.Expr:
    """从 `bambu_raw` 里取一台的一个字段。口径与 NET / MAC 的 `r()` 一致。

    `empty_ok` 是给"**空字符串是合法值**"的字段用的（`eta_t` 没有预计完成
    时间、`hms_t` 没有告警），否则 `E.fallback` 会把空串兜成 `—`：屏上就
    会在状态格右上角挂一个孤零零的短横，看着像缺字。
    """
    v = E.join(E.jsonpath(E.var(RAW), "$.%s.%s" % (side, key)), "")
    return v if empty_ok else E.fallback(v, default)


def p(key: str, default: str = "—", empty_ok: bool = False) -> E.Expr:
    return _f("p1s", key, default, empty_ok)


def q(key: str, default: str = "—", empty_ok: bool = False) -> E.Expr:
    return _f("p2s", key, default, empty_ok)


def _act(command: str) -> Acts:
    """一条写命令，**一次 exec**：它的输出是整份状态，直接写回 `bambu_raw`。

    v51 这里是"命令 + 紧跟一条 stat"，两条 exec 串起来 2.2 秒，而 stat 又
    常常读到打印机还没认的旧值。v52 起写命令自己带回状态（见
    `scripts/bambu` 的 `cmd_light`），一条 exec 同时管翻格子和写回执。
    """
    return Acts().exec_cmd(command, cwd=REPO_ROOT, timeout_ms=ACT_TIMEOUT,
                           into=RAW)


def _ack(side: str, hint) -> E.Expr:
    """条屏第三行：这台刚按过就写脚本回的那句话，没按过写该做什么。

    回执读的是 `$.<side>.msg`——**每台一份**，按 K1 不会改 K2 的条屏。
    `stat` 不写 msg，所以一句话在屏上只活到下一轮轮询（最长 10 秒）；
    挂着十分钟的回执，下次看到会以为刚刚发生。

    **`hint` 一定要加括号**。`||` 的优先级比三元运算符高，
    `msg || (t == '空闲' ? '没在打' : '按一下暂停')` 少这一对括号就会被读成
    `(msg || t == '空闲') ? … : …`——**只要回执非空，屏上就永远显示"没在打"**。
    v51 第一次上机就踩了：按完 K1 条屏纹丝不动，看着像 exec 没写变量。
    """
    hint = hint if isinstance(hint, E.Expr) else E.s(hint)
    return E.raw("%s || (%s)" % (
        E.join(E.jsonpath(E.var(RAW), "$.%s.msg" % side), ""), hint))


def _row(f, side: str, name: str):
    """一行五格（v64）：**合并 / 速度 / 剩余 / 温湿度 / 舱灯**。

    v64 之前是 状态/进度/剩余/温湿度/舱灯。用户 2026-12-05：状态和进度
    合并成一格（有进度 = 打印中 + 百分比，无进度 = 未打印），空出来的
    位置给速度档——**按一下升一档**，按完主值立刻换档名（写命令回整份
    状态，和舱灯同一条路）。剩余/温湿度/舱灯不动，信息零丢失。

    合并格的三件套（sv/big/pv）由脚本拼好：状态词收进标签带
    （`P1S·打印中`），主值 `85%` + 条；未打印时主值是词、条空着。
    **条恒在**（E15：条和注脚不能同格，所以这一格没有注脚——任务名
    只在"未打印"时才有地方放，而那时条是空的……也不行，E15 看的是
    图层存在不是值。所以任务名不上这一格，要看去 App）。

    速度格挂 `down`（升档循环 静音→标准→运动→狂暴→静音）。空闲时
    机器不收 print_speed（2026-11-21 实测），脚本侧挡掉并回执状态词，
    注脚换成「打印中可调」——格子不装作能按。

    舱灯不变：`down` 挂自己身上，误触可逆所以不需要两道确认。
    """
    lid = _f(side, "lid")
    return [
        Slot(spec.gauge(E.cat(E.s(name + "·"), f("sv")), f("big"),
                        pct=f("pv"), unit=f("hms_t", empty_ok=True)),
             notes="%s · 状态+进度合并（标签带状态词，主值百分比或状态）" % name),
        Slot(spec.action(E.t("速度·%s") % name, f("spd_t"), sub=f("sp_sub")),
             down=_act("%s speed %s up" % (CMD, side)),
             notes="%s · 速度档（按一下升一档，循环）" % name),
        Slot(spec.reading("剩余", f("rem"), sub=f("eta_t", empty_ok=True)),
             notes="%s · 剩余 + 完成时刻" % name),
        # 温湿度同一行：`22° 23%`（脚本拼好，带条件的分隔符沙箱写不出来）。
        # 热床降为注脚——三个数里它唯一"看一眼知道没出事就行"。
        Slot(spec.reading("温湿度", f("tv"), sub=f("ts")),
             notes="%s · 喷嘴 + AMS 湿度 / 热床在注脚" % name),
        Slot(spec.action("舱灯", lid,
                         sub=E.raw("(%s) == '开' ? '按一下关' : '按一下开'" % lid),
                         switch=spec.switch(RAW, "%s.lid" % side,
                                            on=("开", "闪"))),
             down=_act("%s light %s" % (CMD, side)),
             notes="%s · 舱灯开关（按一下翻转）" % name),
    ]


class Bambu(Scene):
    id = "bambu"
    name = "BAMBU"
    icon = "▥"

    def vars(self):
        # 只剩一条：所有写命令都吐出同一份形状，回执塞在各自的 `msg` 里。
        # v51 那两条 `bambu_*_ack` 因此不再需要（部署时会被 prune 掉）。
        return [
            VarDecl(RAW, "scripts/bambu stat / light / pause / speed 输出的两台状态",
                    "{}", written_by="trigger"),
        ]

    # ------------------------------------------------------------------
    # 给 HOME 的钩子
    # ------------------------------------------------------------------
    def home_label(self):
        return "打印"

    def in_sentinel(self):
        return False   # 在打/空闲不是异常，不进首页哨兵

    def home_value(self):
        """首页那格：两台各报一个状态。

        **离线分支必须排在最前**（`docs/交互契约-v9.md` §七第五条）：
        `bambu stat` 跑不起来时 `st` 兜底成 `—`，屏上会写「— · —」，
        那看起来像"读数暂时为空"，而实际是整条数据链断了。

        两台同状态时只写一次（「完成 · 完成」是把同一个词说了两遍，
        而这一格要回答的是"有没有在打"）。
        """
        ok = E.fallback(E.join(E.jsonpath(E.var(RAW), "$.ok"), ""), "0")
        a, b = p("st"), q("st")
        same = E.raw("(%s) == (%s) ? %s : concat(%s, ' · ', %s)" % (a, b, a, a, b))
        return E.raw("(%s) == '0' ? '离线' : %s" % (ok, same))

    def home_sub(self):
        """副行：两个 AMS 的湿度。这是这块屏上唯一"看不到就得开 App"的数。"""
        ok = E.fallback(E.join(E.jsonpath(E.var(RAW), "$.ok"), ""), "0")
        return E.raw("(%s) == '0' ? '—' : concat('湿度 ', %s, '%% / ', %s, '%%')"
                     % (ok, p("hum"), q("hum")))

    # ------------------------------------------------------------------
    # 那一页
    # ------------------------------------------------------------------
    def page(self, ctx) -> PageSpec:
        return PageSpec(
            cells=(_row(p, "p1s", "P1S") + _row(q, "p2s", "P2S")),
            actions=(self._knob("p1s", "P1S"), self._knob("p2s", "P2S")),
            note="拓竹",
        )

    # ------------------------------------------------------------------
    # 两颗键：一台一颗
    # ------------------------------------------------------------------
    def _knob(self, side: str, name: str) -> Action:
        """K1 = P1S，K2 = P2S。**按一下暂停/继续，转一格调速度档。**

        为什么不再 `both`：v51 的条屏第一行写「两台 · 在打就停」，用户说
        "相当于把两台的东西硬放到一起了"。合起来省的是按键次数，费掉的是
        "我现在动的是哪台"——而那正好是按下之前唯一要想清楚的事。

        大字是这台**按下去会变成什么**（`pt`：暂停 / 继续 / 空闲），不是
        "这台现在是什么"。空闲时写"空闲"、第三行写"没在打"，一颗按下去
        什么都不发生的键必须自己说出来。

        转动两档接 `speed <side> up|down`：顺时针变快。转完的回执写在第三行
        （`已调 P1S运动`），下一轮轮询就清掉——那时大字已经靠 stat 更新了。
        """
        pt = _f(side, "pt")
        return Action(
            label="暂停",
            top="%s · 转调档" % name,
            big=pt,
            bottom=_ack(side, E.raw(
                "(%s) == '空闲' ? '没在打' : ((%s) == '继续' "
                "? '按一下继续' : '按一下暂停')" % (pt, pt))),
            fit="暂停",
            acts=_act("%s pause %s" % (CMD, side)),
            rotate_left=_act("%s speed %s down" % (CMD, side)),
            rotate_right=_act("%s speed %s up" % (CMD, side)),
        )


BAMBU = Bambu()
