"""MAC —— 本机场景。一页十格 + 桌面灯 / 清理两颗键。

数据从哪来
----------
别的场景都是"路由器上的某个 CGI 先算好，面板只取字段"，因为面板的表达式
沙箱只会 concat / jsonpath / join，连百分比都算不了。这台 Mac 也一样，
只是那个"CGI"换成了本机的一个脚本：

    trigger:host-poll  每 1 秒 → exec `macstat` → host_raw（系统指标）

（2026-11-29 只留下这一条。原来还有一条 `trigger:tv-poll` 每 30 秒跑
`mac-tv status --json` 喂 `tv_raw`，串流那一套随 K1 一起删掉了——见下面
「K1 为什么不再是串流」。）

为什么用 exec 而不是本地起一个 HTTP 服务
--------------------------------------
先试过 HTTP：写个 Python 服务 + launchd 常驻。**launchd 在这台机器上装不了**
（`launchctl bootstrap` 报 `Input/output error`，非沙箱环境也一样），
没有守护进程就没有常驻服务，这条路上限就是"面板按下时才起一次"。

而 Companion 的 `exec` 动作有个 `targetVariable` 选项——把 stdout 直接写进
变量。实测可行。于是整个数据通路变成：**触发器定时跑一个脚本，脚本打一行
JSON，变量里就有了**。比 HTTP 少一个进程、少一个端口、少一个会挂掉的东西。

一页装十格（v29：一格一档字号）
------------------------------
旧版三页：本机 / 串流 / 容量。合并时按"这台机器身上值得占一屏的只有
三个问题"来排：累不累、盘还剩多少、热不热。v29 定成**两排**，一排问
"它自己怎么样"，一排问"它在跟外面换什么"：

    ① CPU    ② CPU温   ③ GPU    ④ GPU温   ⑤ 内存
    ⑥ 交换   ⑦ 负载    ⑧ 磁盘   ⑨ 下行    ⑩ 上行

v29 这一轮（2026-11-11 晚，用户逐条提的五件事）：

  * **字号统一**。原来同一页上 29 / 34 / 40 三种字号（带图的、带注脚的、
    不带注脚的各一档），横着比数字会以为"大的那个更重要"。现在全部走
    `ROW_VALUE` 的 34px，图和注脚往下让，详见 `widgets/cell.py`。
  * **温度有条了**。条的量程不是 0–100°C 而是 30–100（`spec.TEMP_RANGE`），
    空闲四分之一、跑满九成——否则常年在 50–90°C 的 CPU 上，条永远是满的。
  * **负载给两个值**：1 分是"现在"、5 分是"这一阵"。
  * **上下行拆成两格**，各带 12 列波形（5 秒一条 = 一分钟窗口）。
  * **链路格删掉**。它原来回答"串流卡不卡"，而这件事 K1 条屏的"播放中"
    更直接；把整屏最贵的一格让给每秒都在变的下行。

交换留在第二排第一个而不是塞进内存副行：这台机器 16G 内存配 12G 交换，
交换长期在 85% 以上，是可预见的故障点，不是一个注脚。

关于"温度"（v28 推翻了 v13 的结论）
----------------------------------
v13 这里写的是"没有。Apple Silicon 读温度要么 `powermetrics`（要 root），
要么自己开 IOKit 连 SMC，后者是另一个项目的工作量"。

**2026-11-11 实测：用户态就能读，不需要 root。** 关键是 `IOServiceOpen`
的 task port 必须传 `mach_task_self_` 的真实值；传 0xFFFFFFFF 会拿到
`kIOReturnExclusiveAccess`，看起来像"权限不足"，其实只是参数错——这个
假象让这条结论错了三周。读法在 `~/.local/bin/macstat` 的 `_thermal()`：
一个 80 字节的 `SMCKeyData` 结构，两次 `IOConnectCallStructMethod`
（先 KEYINFO 拿长度和类型，再 READ 拿字节）。

M4 Mac mini 上能读到的 key：`Tp01/05/09/0D`（4 个性能核，取平均）、
`Te05/Te0S`（能效核）、`Tg0D`（GPU）、`F0Ac`（风扇转速）。读不到返回 132
（kSMCKeyNotFound），按 `–` 处理——不同机型 key 集合不一样，这不是错误。

GPU 利用率同理不吃 root：`IOAccelerator` 的 `PerformanceStatistics` 字典里
就有 `Device Utilization %`，IOKit 直读约 10ms（比 `ioreg` 子进程快 9 倍，
后者每次吐 49KB）。

K1 为什么不再是串流（v56，2026-11-29）
------------------------------------
用户原话：「电视投屏功能先不要了，把它相关的整体逻辑和代码都删除掉，
换成桌面灯的控制」。所以 `mac-tv`、`tv_raw`、`trigger:tv-poll`、条屏上的
「播放中 / 已停止」全部删了——**不是关掉，是删掉**：留一个空壳触发器
只会让下一个人以为它还在用，而串流那套真正的成本是每 30 秒一个探测
进程（`mac-tv` 头注里记着那次 86,400 次 SSH/天 的事故）。

K1 = Skydimo 桌面灯。三条路里选了第三条：

    ① 自己写 WS 客户端连 skydimo-core    → 能做，但要自己解析帧，而且
       Core 的 WS 端口每次启动都变，得先去控制口 38967 问一次端口号
    ② HA 的 light 实体（a template light that polls the Companion module）
       → HA 侧是模板灯，转一格要过 HA 一趟；而且 K1 是"这台机器身上的
         灯"，绕到 HA 再回来没有道理
    ③ **Companion 已经装了 skydimo 模块**（`conn-skydimo`），它对核心
       暴露了一个本机 HTTP 口 `/instance/conn-skydimo/...`
       → 就是这条。零新增依赖、零新增密钥、零新增常驻进程

为什么按和转都走 HTTP 而不是模块自带动作
--------------------------------------
模块有现成的 `brightness_up` / `brightness_down` / `power_toggle`，但它们的
基数来自**模块变量**，而变量是 5 秒轮询一次刷的。旋钮快转时连着五格都拿
同一个旧基数算 `cur + step`，结果只加了一格——屏幕上看是"转了没反应"，
实测过一次就不敢用了。

所以 K1 自己维护一份基数：亮度、配色下标、档位都记在
`~/.cache/panel-kit/lamp-state.json`（v57 从 Companion 变量搬到了脚本里，
理由见 `_lamp()` 的「为什么这些不在表达式里」）。规矩没变：

    转动   信自己刚写下去的数        快转不丢步（每格都能 +25）
    短按   信设备的真值              在手机上改过亮度之后第一下转动不跳

按下往哪个方向翻，也从 `_POWER`（设备实时状态）现算，不依赖轮询的时差
——**连按两下就是 开→关→开**。

颜色（v57 加，v58 换手势）
--------------------------
加了配色档：8 个预设色（暖黄 → 暖白 → 中性 → 冷白 → 天蓝 → 青绿 → 紫 →
粉），切到这一档之后，转动就是换下一个色。条屏上的色名**从设备读**
（`$(Skydimo:effect_color)` 比对预设表），不是从面板记的下标读——
在手机上改过颜色，屏上立刻跟上。

切档的手势是**双击**，不是长按。N4 的固件在手指按下那一刻就把 `down`
和 `up` 一起发出来（实测 held=8–16ms，按住三秒也一样），"按了多久"这个
信息在协议层根本不存在。这一步绕了一圈才确认（v57 做完长按，上机不生效）。

为什么不是"左转调亮度、右转调颜色"：逆时针变暗是肌肉记忆，交出去之后
"想再暗一点"会变成"颜色在跑"。详见 `_lamp()`。

两颗键
------
K1 桌面灯：单击 = 开关，双击 = 切「亮度档 / 配色档」，转 = 调当前档
（转到哪一格都会顺手把灯点亮——灯是关的还转，屏幕上一片黑会让人以为
键坏了）。条屏按下仍然**立即**开关，不参与双击。
K2 清理：按一下 = **真清一次**，跑的是 `~/.local/bin/mac-clean --docker
--caches --traces --logs --backups --purge-trash -y --permanent --json`（v4，
白名单模型）。它删什么由脚本自己声明——只碰 `~/Library/Caches`、
`~/Library/Logs`、某些 Electron 宿主的 traces/logs/备份、`~/.Trash/mac-clean-*`、
docker 构建缓存；镜像、`node_modules`、`__pycache__` 这些"删了要重下/重编"
的档位要人在终端点名，这一组参数不含。

**故意不用 `--all`**：多出来的 `--mole-clean` 依赖 mole 的候选清单，而 mole
的项目缓存扫描会走到 `~/Library/CloudStorage` 和 NFS/SMB 挂载上。2026-11-29
实测：`--all` 171 秒清 136 KB，显式六档 2.3 秒清 2.1 GB。理由详见
`scripts/act.py` 的清理段注释。

面板这边**不再维护第二份白/黑名单**（v59 之前它自己读 mole 清单删文件）。
整轮常见 2–3 秒，慢只慢在 docker 啃大缓存，所以仍然丢后台跑（exec 20 秒就
被 Companion 掐断），进度和结果走 `tasks_raw`（见 `scripts/act.py` 的
`clean_run`）。
"""
from __future__ import annotations

import os

from panel.core import expr as E
from panel.core import feed
from panel.core.actions import Acts
from panel.core.context import REPO_ROOT
from panel.core.scene import Action, PageSpec, Scene, Slot, VarDecl
from panel.widgets import spec
from panel.widgets.cell import bar_text

#: 脚本的绝对路径。Companion 的 exec 走 `sh -c`，`~` 展开不可靠
#: （它不经过登录 shell），所以这里在**构建时**就展开成绝对路径写进动作。
BIN = os.path.expanduser("~/.local/bin")

ACT = "python3 scripts/act.py"
RAW_CLEAN = "clean_raw"

#: K1 的全部按键逻辑在一个脚本里（`scripts/lamp.py`）。为什么不再用表达式：
#: 单击/双击要**挂一个 320ms 的待定**再决定（Companion 的动作组没有条件
#: 分支、也起不了定时器）；配色也不是一个连续量，"下一格是第几个色"得先
#: 知道现在第几个。这两件事放进表达式会变成一坨嵌套三元，放进脚本是
#: 二十行 if 加一个后台进程。
LAMP_CMD = "python3 scripts/lamp.py"

#: 当前档位：`bri` 亮度 / `col` 配色。**由脚本写**——它改完档顺手
#: `POST /api/custom-variable/lamp_mode/value` 一次，条屏读它决定三行写
#: 什么。声明里写 `written_by="action"` 只是因为这套框架只有这三种来路
#: （trigger / action / 手动），它确实由"一次按键"引起，只是中间隔了个脚本。
LAMP_MODE = "lamp_mode"

#: 配色表。**不在这里定义**——它长在 `scripts/lamp.py` 里，因为真正写色值的
#: 是那个脚本。这里只是借来生成条屏上的色名（八选一），两边不同步的话
#: 屏上会写着一个颜色、灯上亮着另一个，而且谁都不会报错。
def _palette():
    import importlib.util  # 局部导入：只有这里用
    path = os.path.join(REPO_ROOT, "scripts", "lamp.py")
    spec = importlib.util.spec_from_file_location("n4_lamp_script", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.PALETTE


PALETTE = _palette()


def r(path: str, default: str = "–") -> E.Expr:
    """从 `host_raw` 里取一个字段。口径与 NET / PVE / HA 的 `r()` 一致。"""
    return E.fallback(E.join(E.jsonpath(E.var("host_raw"), "$." + path), ""), default)


#: Module variable references. Use inside expressions only.
#: The prefix is the CONNECTION LABEL (the `label` in /api/connections), not the
#: module id or directory name. Guessed as $(skydimo:power) at first: the
#: variable was always empty, the press always meant "on" and the HUD always
#: showed "-", with no error anywhere. The real name is printed verbatim on
#: Companion's variables page ($(Skydimo:power) = on). The label was renamed
#: from Skydimo____ (typo hazard) to Skydimo; renaming the label changes this.
_POWER = "$(Skydimo:power)"
_PCT = "$(Skydimo:brightness_pct)"
_COLOR = "$(Skydimo:effect_color)"
_EFFECT = "$(Skydimo:effect)"


def _mode() -> E.Expr:
    """当前档位变量（`bri` / `col`），由 `scripts/lamp.py` 写。"""
    return E.var(LAMP_MODE)


def _name() -> E.Expr:
    """条屏上那两个字的色名。

    颜色**从设备读**，不读脚本存的下标：在手机上改过颜色、或者别人动过
    那盏灯，屏上会立刻跟上，不会停在"面板以为的颜色"上。

    比不中任何一个预设色就写「自定义」；灯效不是 SingleColor（彩虹、
    呼吸、频谱那些）时颜色不归我们管，写「动态」。两个词都是"我不装作
    知道"，而不是猜一个最近的色名。
    """
    expr = "'自定义'"
    for name, hexv in reversed(PALETTE):
        expr = "(({}) == '#{}' ? '{}' : {})".format(_COLOR, hexv, name, expr)
    return E.raw("(({}) == 'SingleColor' ? {} : '动态')".format(_EFFECT, expr))


def meter(ctx, key: str, label: str, value, unit: str = "%") -> Slot:
    """百分比格：数字 + 段条 + 过线换判词 + 整格淡染。

    形状在 `widgets/spec.py`，这里只是把它包成 `Slot`——同一种形状在全站
    只有一份定义，MAC 页不自己拼 `Cell(...)`。

    注意 `mode="bar"` 的格子**不画注脚**（`Cell.render` 在 bar 分支里
    直接返回，条已经占掉了下半格）。所以这里不给 `sub`：给了也是死参数，
    半年后会有人以为屏上少了一行是渲染 bug。
    """
    return Slot(spec.meter(ctx, "host", key, label, value, unit=unit))


def thermal(ctx, key: str, label: str, value) -> Slot:
    """温度格：数字是 °C，条是"离降频还有多远"。

    条的量程是 30–100°C，不是 0–100：0 起点会让 71°C 的条六段全亮——
    那根条永远满格，等于没有条。量程在 `spec.TEMP_RANGE`，**不在数据侧
    折算**（v30 及以前是 macstat 先算一个 `ctp` 再上屏，于是"多少度算满"
    这件事同时写在脚本、场景和注释里）。

    于是"空闲四分之一、日常一半、跑满九成"是两个数一起读出来的：
    71°C 配一根六成高的条，和 91°C 配满条，一眼就分得出轻重。
    """
    return Slot(spec.temperature(ctx, "host", key, label, value))


class Host(Scene):
    id = "host"
    name = "HOST"
    icon = "▤"

    def home_status_expr(self):
        from panel.core import expr as E
        st = E.join(E.jsonpath(E.var("host_raw"), "$.ok"), "")
        return st, "((%s) != '1')"

    def home_label(self):
        return "本机"

    def metrics(self):
        from . import metrics as _m
        return _m.METRICS

    def sources(self):
        from . import metrics as _m
        return getattr(_m, "SOURCE", {})

    def vars(self):
        # 变量都在这里认领。不声明的话 exec 每次执行会刷一条
        # `$(custom:host_raw): Unknown name`——而触发器每 1 秒跑一次，
        # 日志会被灌满。
        return [
            VarDecl("host_raw", "macstat 输出的系统指标（一行 JSON）", "{}",
                    written_by="trigger"),
            # K1 的档位。亮度的基数、配色下标都存在脚本自己的状态文件里
            # （`~/.cache/panel-kit/lamp-state.json`）——它们是"这一串转动
            # 内部"的东西，没有第二个人要读。只有档位要上屏，所以只有它
            # 一个变量。
            VarDecl(LAMP_MODE, "桌面灯当前档位：bri 亮度 / col 配色", "",
                    written_by="script"),
            VarDecl(RAW_CLEAN, "清理回执（scripts/act.py 输出的一行 JSON）", "{}"),
        ]

    # ------------------------------------------------------------------
    # 给 HOME 的钩子
    # ------------------------------------------------------------------
    def home_value(self):
        """首页那格：回答"这台机器忙不忙"；取不到数就直说"离线"。

        v56 之前这里有一支"串流中"：那台机器的日常用途曾经是"把画面送到
        客厅"。串流删掉之后，这格只剩 CPU 一件事——它也是这台机器上唯一
        每秒都在变的数字。

        为什么要先判离线（2026-11-21 交付审查补的）
        ------------------------------------------
        原来没有这一支：`macstat` 跑不起来时 `r("cpu", "–")` 兜底成 `–`，
        屏上写 `–% CPU`。那看起来像"读数暂时为空"，而实际是**整条数据链断了**。
        验收第五条要求"数据源离线时显示离线/陈旧，不伪装成正常"——
        PVE 那格的注释把同一个道理说得更直白：占位数字和真实读数在屏上长得
        一模一样，但一个是灾难、一个只是网断了一下。

        `status` 由 `macstat` 自己给（OK / STALE / OFFLINE），这里只读。
        """
        s = r("status", "OFFLINE")
        return E.raw("({}) == 'OFFLINE' ? '离线' : concat({}, '% CPU')".format(s, r("cpu", "–")))

    def home_sub(self):
        """副行：内存 + 交换（这台机器内存一直紧，交换长期 85% 以上）。"""
        return E.cat("内存 ", r("mem", "–"), "% · 交换 ", r("swp", "–"), "%")

    # ------------------------------------------------------------------
    # 那一页
    # ------------------------------------------------------------------
    def page(self, ctx) -> PageSpec:
        return PageSpec(
            note="本机",
            cells=[
                # --- 第一排：这台机器自己（累不累、热不热）-----------------
                # 占用和它的温度**左右成对**：CPU 紧挨 CPU 温、GPU 紧挨 GPU 温。
                # 温度和占用分开看只是一堆数，并排看才是"它在以 63% 跑，83°C"。
                # 两格同宽同形（都是 bar），条的长短才可比。
                meter(ctx, "cpu", "CPU", r("cpu")),
                thermal(ctx, "ct", "CPU温", r("ct")),
                meter(ctx, "gm", "GPU", r("gm")),
                thermal(ctx, "gt", "GPU温", r("gt")),
                meter(ctx, "mem", "内存", r("mem")),
                # --- 第二排：它跟外面在换什么 ------------------------------
                meter(ctx, "swp", "交换", r("swp")),
                # 负载给两个值：1 分钟是"现在"，5 分钟是"这一阵"。只有一个值
                # 的时候读不出"刚起来"和"一直这么忙"的区别，而这台机器上
                # 那正好是"编译"和"有东西卡住了"的区别。
                Slot(spec.reading("负载", r("l1"), sub=E.cat("5分 ", r("l5")))),
                # 第二排第三格：**v47 是「风扇」，副行给进程数**（用户指定）。
                #
                # History of this cell: v46 "mem free" (rejected: a restatement
                # of the Mem cell above), v47 "uptime" (rejected: changes once a
                # day), v47 "fan" (owner's pick). Measurements argue against the
                # pick: CPU going 30 -> 44 left the fan at 999–1000 rpm, so on an
                # idle-to-moderate M4 mini this value barely moves. The sub row
                # carries the process count (observed 629–634), which is livelier,
                # so at least one of the two values changes. If the main value
                # feels dead: switch to meter() over 0–4000, or bring back mem
                # free and make the top cell "mem peak". Measure before doing
                # either.
                Slot(spec.reading("风扇", r("fan"), unit="转",
                                  sub=E.cat("进程 ", r("prc")))),
                # 磁盘**不在这里**了（v46）：它并进了 K2 条屏，见 _clean()。
                # 上下行**各占一格**（v29）：v28 挤在一格里，下行 27K、上行 1.5M
                # 那种量级差十倍的情况，副行那 12px 根本读不出；而"进"和"出"
                # 本来就是两条独立的曲线，NET 页也是一格一条。
                # 箭头不要了——标签已经写了"下行"，再画个 ↓ 是同一句话说两遍。
                # `spark` 用的是 macstat 的 `spark.COLS` 条历史（5 秒一条 =
                # 20 列 = 100 秒窗口）。列数、分档、平线判定全在
                # `panel/core/spark.py`，和 NET 页同一份；这里只管取字段。
                # 两排拼成 16 档：`_hi` 在上、`spark` 在下。
                Slot(spec.trend("下行", r("dn"), unit="B/s", spark=r("spark_dn"),
                                spark_hi=r("spark_dn_hi"), tone="rx")),
                Slot(spec.trend("上行", r("up"), unit="B/s", spark=r("spark_up"),
                                spark_hi=r("spark_up_hi"), tone="tx")),
            ],
            actions=(self._lamp(), self._clean()),
        )

    # ------------------------------------------------------------------
    # 两颗键
    # ------------------------------------------------------------------
    def _lamp(self) -> Action:
        """K1 桌面灯：单击 = 开关，双击 = 换档，转 = 调**当前档**。

        一颗旋钮三个事件，要塞三个自由度
        --------------------------------
        旋钮只有 `down`（按下）、`up`（松手）、左转、右转四个事件，而灯的
        自由度有三个：亮不亮、多亮、什么颜色。塞法（v58）：

            单击（两下间隔 > 320ms）  开 / 关
            双击（两下间隔 ≤ 320ms）  切「亮度档 ↔ 配色档」
            转                       当前这一档：亮度 ±10% / 换一个配色

        **v57 试过长按，硬件上不成立**：N4 固件在手指按下那一刻就把 `down`
        和 `up` 一起发出来，按住三秒和点一下在协议层是同一个东西（实测
        held = 8 / 10 / 16ms 三次）。所以能用来区分动作的只剩"按了几下"。

        为什么不是「左转调亮度、右转调颜色」
        -----------------------------------
        这是用户最初的想法，否掉的理由只有一条但很硬：**逆时针变暗是肌肉
        记忆**。把它交出去之后，"我想再暗一点"会变成"颜色变了而灯还那么亮"。
        一个方向只能是一个轴；第二个轴只能靠"换档"这种显式动作借位。

        为什么单击要等 320ms
        --------------------
        按下那一刻还不知道"这是不是双击的第一下"。所以 `up`（在硬件上
        紧跟 `down`，隔 10ms）不直接动作，先写一个 `pending`，再由一个
        后台进程等满 320ms 回来查看：还是自己的 → 敲开关；已经被第二下
        改成双击了 → 什么都不做。代价是开灯慢 0.32 秒；换来的是颜色这个
        低频动作没有占用最高频的那一下。

        条屏为什么不跟着变哑
        --------------------
        `frame()` 一直把条屏的按下接成旋钮的按下（那块屏 176×124，是旋钮
        面积的三倍，拇指先落在屏上）。现在旋钮的 `down` 只记时刻，条屏
        如果照抄就变成"按了没反应"。所以给它单独一条 `hud_acts` = 立即
        开关，**不参与双击**：点一下屏就是开关，没有 320ms 的等待。

        转动为什么顺手点亮
        ------------------
        灯关着还转，屏上一片黑、条屏写着「关」，读起来就是"这颗键坏了"。
        点亮排在写值**之后**（脚本里），否则会先以旧值亮一帧再跳到新值，
        暗处看得见那一下闪。

        为什么这些不在表达式里
        ----------------------
        v56 的按/转全是表达式（set_var + curl）。v57 多了两件表达式做不了
        的事：单击/双击要**挂一个 320ms 的待定**再决定、以及"下一格是第
        几个颜色"。Companion 的动作组没有条件分支（`action_group` 只有
        sequential / parallel），也没有定时器，这两件事写进表达式就是一坨
        嵌套三元。所以整颗键交给
        `scripts/lamp.py`，表达式这边只剩"把状态写成三行字"。
        """
        def run(*args: str, timeout: int = 4000) -> Acts:
            """一条 exec。`timeout` 给足：脚本里最多两次本机 HTTP。"""
            return Acts().exec_cmd("{} {}".format(LAMP_CMD, " ".join(args)),
                                   cwd=REPO_ROOT, timeout_ms=timeout)

        return Action(
            label="桌灯",
            # ① 档位。这是"我现在转旋钮会改什么"的答案，必须常驻——
            #    否则人转到颜色上还以为在调亮度。
            top=E.raw("({}) == 'col' ? '桌面灯·配色' : '桌面灯·亮度'".format(_mode())),
            # ② 开着给当前档的值：亮度档是百分比，配色档是色名（从设备读，
            #    见 `_name()`）。关着就直说「关」，模块还没读到（unknown /
            #    "-"）时说「–」——**不猜**。
            big=E.raw(
                "({}) == 'on' ? (({}) == 'col' ? {} : concat({}, '%')) "
                ": (({}) == 'off' ? '关' : '–')".format(_POWER, _mode(), _name(), _PCT, _POWER)),
            # ③ 双击是这块屏上唯一一个"没有物理提示"的手势，只能靠这行
            #    教。所以它写的是双击，不是转（转由②自己证明）。
            #    为什么不是"长按"：N4 固件把 down/up 一起发（实测 held≈10ms），
            #    长按在协议层不存在，见 scripts/lamp.py 头注。
            bottom=E.raw("({}) == 'col' ? '双击回亮度' : '双击换配色'".format(_mode())),
            state=E.raw("({}) == 'on' ? '1' : ''".format(_POWER)),
            fit="100%",
            # 按下只记时刻；松手判断单击/双击；条屏直接开关。
            acts=run("down"),
            release=run("up"),
            hud_acts=run("tap", timeout=6000),
            rotate_left=run("rot", "L"),
            rotate_right=run("rot", "R"),
        )

    def _clean(self) -> Action:
        """K2 = 「磁盘 + 清理」。**这块屏上唯一一处"读数 + 动作"合体**。

        v46 之前磁盘是十格里的第二排第三格（`75%` + 段条），清理是下面
        一排的 K2。两者分开的毛病是：看到占用高之后唯一能做的事就是清理，
        而清理的按钮在屏幕另一端。**同一个疑问拆成两处**，眼睛要走一趟。

        v47（用户上机反馈："54G 到底是剩余还是已用？看不出来"）重排三行，
        v48 又把③整行让给了进度条，现在是：

            ① 小字   **量级 / 进度 / 结果**：`余54G·总228G`   （平时）
                                            `清理中 · 12s`     （跑着）
                                            `删8项·省5.03G`    （清完）
            ② 大字   **占用率**：`76%`
            ③ 整行   **进度条**：宽度 = 占用率，颜色跟水位

        v59：这颗键换成了 `mac-clean`（见类头「两颗键」那段）
        ------------------------------------------------------
        ①的两种"动"的形态都来自 `tasks_raw` 的同一帧：`ok=="3"` 时读 `msg`
        （那是 act.py 写的阶段 + 秒数），`ok=="1"` 且带 `items` 时读
        `items`/`freed`。**不看 `msg` 里的数字**——`msg` 的措辞会变，
        `items`/`freed` 是结构化字段。
        一个语义上的小事：`items` 里 docker 构建缓存算 1 项（prune 是一次
        动作，不是一个目录），所以"删 N 项"不等于"N 个文件夹"。

        为什么大字从"剩余"换成"占用率"
        ------------------------------
        v46 的大字是 `54G`，赌的是"剩余空间本身已经是最直接的量级"。
        上机证明这个赌输了：**一个不带方向的绝对量，读的人得先猜它是
        剩余还是已用**——猜错方向，"要不要清理"的判断就整个反了。
        百分比没有这个歧义：76% 在任何一台机器上都是"用了四分之三"，
        而且它直接对着 status.py 的 85/93 门槛——离"偏高"还有多远，
        一眼还读得出。剩余和总量挪进①，用「余」「总」两个词把方向
        钉死，不再让人猜。

        条为什么现在能画了
        ------------------
        v46 说"条屏画不了段条"——那指的是 **图形条**（Cell 的 bar 模式
        是渲染层画矩形，Hud 只有文本层）。但 `bar_text()` 从来都是
        **字符条**：`█` 和 `　` 拼成的字符串，走的就是文本层。v46 把
        "图形条画不了"误推成"任何条都画不了"，漏了这条现成的路。

        为什么是 5 段、为什么日期只到日
        ------------------------------
        块字符是全角（textfit 的几何图形区 1.00em），不是半角——
        `_width()` 把它估成 0.62em 是错的，拿那个数排版会上机被压字。
        按 textfit 实测：5 段条 + 空格 + `11-21` = 142.5px，17px 满字号
        放得下（可用 144px）；6 段就要压到 15.3px，隔一米读着费劲。
        5 段的门槛是 1/40/60/80/100（bar_text 的首段规则把 1% 就点亮，
        低位压扁保"非零看得出来"），磁盘常年 60–95%，正好落在 3→4→5
        段这三档上：60% 三段、80% 四段、满盘五段——和②的百分比互为
        印证，"要不要清"的判读粒度够用。
        日期只留月-日：`11-21 11:32` 带时分就要压到 11.3px。清理不是
        一天多次的事，"哪天前清的"比"几点清的"有用；要精确时刻去终端看
        `~/.local/state/mac-clean/last-run.log`（mac-clean 自己写的运行日志，
        v59 起取代了 act.py 那份 clean-history.json）。

        清理中的动画沿用 `Task._frame`：每秒换一个 `SPIN` 字符 + 已跑秒数。
        不用进度条是因为 mac-clean 中途不打任何东西（报告在最后一次性打印），
        唯一的中间信息是"走到哪一步"，而那条信息在 `msg` 里。
        """
        tasks = E.var(feed.TASKS_VAR)

        def t(key):
            """任务帧里的一个字段，取不到给空串。"""
            return E.fallback(
                E.join(E.jsonpath(tasks, "$.clean." + key), ""), "")

        # 任务在跑（ok == '3'）就显示进度，否则显示磁盘状态。
        # 判据用 `ok` 而不是 `state`：`ok` 是 act.py 唯一保证的字段，
        # 三种取值（1/0/3）本身就是"成/败/进行中"的完整状态机。
        running = E.raw("({}) == '3'".format(t("ok")))
        # 清完那次的结果，只在 ok==1 且带 items 时出现。
        # **文案要卡在 142px（小字可用宽度）以内**：这个模板的实测值
        # `已删66项·省133MB` 是 143.4px，超一格就换行；去掉「已」到 127.4px
        # 刚好。「已」可以省——`ok==1` 的绿灯本身就是"成了"，不需要再说一遍。
        # v59 起 `freed` 由 act.py 给紧凑写法（`5.03G` 而不是 `5.03 GB`），
        # 最坏情况 `删100项·省9.99G` ≈ 128px，仍在 142px 内。
        done_line = E.cat("删", t("items"), "项·省", t("freed"))

        top = E.raw(
            "({}) ? {} : (({}) ? {} : {})".format(running,                                      # 在跑？
               t("msg"),                                     #   是 → 进度
               E.raw("({}) == '1' && length({}) > 0".format(t("ok"), t("items"))),               # 刚清完？
               done_line,                                    #   是 → 结果
               # 平时：`余54G·总228G`。两个方向词把歧义钉死：
               # 「余」=还能往里存多少，「总」=盘一共多大。
               # textfit 实测 120.1px ≤ 125.1px（灯位让出后），17px 满字号。
               # 带小数的最坏情况 `余56.3G·总228G` 压到 15.5px，仍可读。
               E.cat("余", r("dsk_f"), "·总", r("dsk_t")))
        )

        # Row 3 is the progress bar only (v48): width is continuous and color
        # carries the level, so no font shrink. v47 used 5 block-char segments
        # plus a date, which needed the font pressed below 17px to fit 160px.
        # Empty segments are U+2591, not a full-width space: the HUD has no
        # rendered dark track behind text, and invisible empty space made a
        # 3/5 bar read as "a white bar of unknown length".
        # "Last cleaned" is intentionally gone: this key answers "how much disk
        # is left" 99% of the time. History lives in
        # ~/.local/state/mac-clean/last-run.log. In-progress text moved to row 1.
        #
        return Action(
            label="清理",
            # 大字：**占用率常驻**。`dsk` 取不到时宏 `E.fallback` 给 `–`，
            # 而空值还会被 `_with_idle` 兜成动作名「清理」——`macstat` 挂了
            # 的时候屏上写"清理"而不是假数字，这是对的（不伪装成正常）。
            big=E.cat(r("dsk"), "%"),
            top=top,
            # ③ 交给条，不给文字（见上面那段注释）
            bottom="",
            # **宽度表达式不能带 `|| '–'` 兜底**：`r("dsk")` 是
            # `join(jsonpath(...)) || '–'`，那个 `||` 会让 `width` 在求值时
            # 拿到字符串，于是**静默回落到 100%** —— 表现就是"条永远满"，
            # 正是用户 2026-11-21 报的"百分之百都是紫色"。
            #
            # 这里手写一份纯取值（无 `||`、无函数包裹）。实测这个写法能
            # 算出 77% → 103px（条全长 134px），比例正确。
            # 代价：macstat 挂掉时 `dsk` 取不到，宽度会是 NaN → 条消失，
            # 而不是显示一条假的满格。**宁可消失，不给错信息。**
            bar=(E.raw('join(jsonpath($(custom:host_raw), "$.dsk"), \'\')'), 100),
            state=t("ok"),
            fit="100%",
            # 一下 = 一次真清（`mac-clean` 的六个 SAFE 档，参数写死在 act.py
            # 里，屏上不暴露）。这里只给脚本名：改档位、改超时都在 act.py，
            # **屏上不留第二份参数**——两份迟早对不上。
            acts=Acts().exec_cmd("{} clean run".format(ACT), cwd=REPO_ROOT,
                                 timeout_ms=20000, into=RAW_CLEAN),
        )


HOST = Host()
