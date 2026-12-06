"""NET —— 网络场景。一页十格 + 两颗测速旋钮。

数据从哪来
----------
不在这层产生数据。`trigger:net-poll` 每 1 秒拉一次路由的
`/cgi-bin/netpanel.cgi`，整个 JSON 进 `net_raw`，再由一批
`custom_variable_set_value` 把常用字段摊成独立变量（见
companion/scripts/add-net-poller.py）。

**新字段不再单独建变量**，直接用 `r("lat_lan")` 从 `net_raw` 里取：
多 60 个变量只是多 60 次每 1 秒的写入，还会多出一处"变量和原始 JSON 失步"
的可能。`net_raw` 已经是那份 JSON 的唯一副本。

这条边界要守住：场景不碰网络，只碰排版。数据源坏了应该是触发器的问题，
不该在一堆排版代码里找。

一页装十格（v13；v42 重排）
---------------------------
旧版四页（总览 / 主机 / 出口 / 路由），靠 K3 转页 + 目录页跳。问题不是
"装不下"，是**"网卡了"这件事要在三页之间来回翻**：链路看拨号、出口看代理、
路由页看 CPU 温度。合成一页之后，这一屏回答一个问题：**现在通不通、
不通的话是哪一段**。顺序就是排查顺序：

    公网跑多快 → 内网跑多快 → 两边顺不顺 → 机器累不累 → 通不通 → 多少连接

v42 把"一根合起来的上下行"拆成公网和内网（用户原话：「一个是公网的上下行，
一个是内网的上下行。内网的延迟，公网到 github 的延迟」）。v45 定版：

    WAN     CPU    公网↓   公网↑   GitHub      ← 通不通 → 累不累 → 出网 → 出国
    连接    温度    内网    内网延迟  主机         ← 连接表 → 热量 → 家里

**纵向成对**是骨架：第 1 列管网络层状态、第 2 列管路由负载、第 3-5 列上排
看外面、下排看家里。横着读是四句话，竖着读是两个主题。

**内网为什么只有一个数**（v44 曾是一对）：`Σrx` 和 `Σtx` 在所有 LAN 口求和
的口径下必然相等——同一个帧过桥，在入口口记 rx、在出口口记 tx，两个方向都
数到了它。实测单向 600MB（Mac eth5 → NAS eth1）：`eth5 rx +665.2MB /
eth1 tx +659.3MB`，Σrx=672.9、Σtx=665.0。**不是测量错误，是"过桥总字节"的
两个视角。** 真方向只能按主机配对，而 nlbwmon 看不到内网互传（实测 300MB
内网传输，它总量零变化）——所以合并成一格，标签不带箭头。

为什么"公网"和"内网"必须分开（v42 的核心）
-----------------------------------------
v41 及以前这一页只有一对上下行，来源是 nlbwmon 按主机加总。那个数有两个
结构性偏差，导致它和路由器后台**永远对不上**（用户的原话：「感觉跟路由器
匹配不上」）：

  1. **漏掉路由器自己。** nlbwmon 只看转发的流量。Docker、NTP、DNS、
     Tailscale、opkg 全在它视野外。2026-11-15 实测：在路由器上 wget 一个
     15MB 的文件，`pppoe-wan` 计数 +14,976,920 字节，nlbwmon 只 +81KB。
  2. **混进内网互传。** 它按"这台机器发了多少"记账，不区分发给内网还是
     外网。iSCSI / NFS / Time Machine 全都算进"上行"。

现在两对都从**网口计数器**差分出来（`netstat.uc` 的 `rate`）：公网直接读
`pppoe-wan`，内网是 `br-lan` 减去公网那一份。后者不能直接报 br-lan——
同一批字节过桥要一进一出各记一次，报出来永远是公网的两倍。

两颗旋钮留给真正要动手的两件事：**测一次公网、测一次内网**。
它们和十格里的"当前速率"不是同一件事——那个是网口每秒算的瞬时值，
而测速是"现在这条线到底能跑多快"，一天问一次，正好一颗键。

为什么测速要写回执变量
--------------------
`scripts/act.py` 打一行 JSON 进 `speed_wan_raw` / `speed_lan_raw`，
条屏三行都从那里读（细节见 `core/feed.py`）。不这么做的话，按下之后
屏上什么都不会变——而"按了没反应"和"这键坏了"在人眼里是同一件事。
"""
from __future__ import annotations

from panel.core import expr as E
from panel.core import feed
from panel.core.actions import Acts
from panel.core.context import REPO_ROOT
from panel.core.scene import Action, PageSpec, Scene, Slot, VarDecl
from panel.widgets import spec
from panel.widgets.cell import Cell

#: 动作执行器的调用前缀。`cwd` 必须是仓库根（Companion 的 cwd 是 `/`）。
ACT = "python3 scripts/act.py"

#: 测速回执变量。脚本写，只读不写别处。
#: 面板表达式直接读取的单字段变量（trigger:net-poll 用 jsonpath 从 net_raw
#: 拆出来）。列表 = 零配置 assemble 后控件真正引用的 net_* 名单，缺一个
#: 就是一格空白。
NET_FIELDS = (
    ("net_cpu", "Router CPU load percent", "0"),
    ("net_temp", "Router hottest sensor, degC", "0"),
    ("net_conns", "conntrack entries in use", "0"),
    ("net_conns_pct", "conntrack usage percent", "0"),
    ("net_down", "Total download rate (human)", "–"),
    ("net_wan_ip", "WAN IPv4 address", "–"),
    ("net_wan_state", "WAN link state: UP / DOWN", "–"),
)
RAW_NET = "net_raw"
RAW_WAN = "speed_wan_raw"
RAW_LAN = "speed_lan_raw"

def v(name: str) -> E.Expr:
    """引用一个 net_* 变量。写短一点，一页里有十几处要用。"""
    return E.var("net_" + name)


def r(path: str, default: str = "–") -> E.Expr:
    """从 net_raw 里取一个字段。

    `jsonpath` 拿到的是 JSON 值，`join(x, '')` 把它收敛成纯字符串——
    少了这一步，数字上屏会带引号，字符串会带转义。
    """
    return E.fallback(E.join(E.jsonpath(E.var("net_raw"), "$." + path), ""), default)


def meter(ctx, src: str, key: str, label: str, value, unit: str = "%",
          pct=None, lo: float = 0.0, hi: float = 100.0) -> Cell:
    """一个"有安全线"的量：数字 + 段条 + 过线换判词 + 整格淡染。

    四件事全从 `status` 一份表里取（门槛、判词、颜色），场景不再自己维护
    `LEVELS`——旧版每页一张表，同一个 63% 在两页可能是两种说法。
    形状本身在 `widgets/spec.py`。
    """
    return spec.meter(ctx, src, key, label, value, unit=unit, pct=pct,
                      lo=lo, hi=hi)


class Net(Scene):
    id = "net"
    name = "NET"
    icon = "⇄"

    def home_status_expr(self):
        from panel.core import expr as E
        st = E.var("net_status")
        return st, "((%s) != 'OK')"

    def home_label(self):
        return "网络"

    def metrics(self):
        from . import metrics as _m
        return _m.METRICS

    def sources(self):
        from . import metrics as _m
        return getattr(_m, "SOURCE", {})

    def vars(self):
        # 两个回执变量必须在这里认领（和 mac_raw 同一条理由）：exec 的
        # `targetVariable` 指向不存在的变量时，Companion 每次执行都会写一条
        # warn —— `$(custom:speed_wan_raw): Unknown name`，而两个 trigger
        # 每 5 秒跑一次，日志会被灌满。
        #
        # `tasks_raw` 是任务的三态回执（`trigger:task-poll` 每秒写一次）。
        # 它不归属任何一个场景——测速、PVE 升级、清理三条条屏都读它。
        # 声明放在 NET 是因为这是第一页；重复声明同一个变量会让 apply 写
        # 两遍并改掉描述，所以别处只读不声明。
        # `net_raw` 和下面的单字段变量由 `trigger:net-poll` 写（HTTP GET 的
        # JSON 落进 net_raw，再按 jsonpath 拆到各字段）。必须在这里声明：
        # `apply` 只创建框架声明过的变量，不声明的话一台新机器上它们不存在，
        # 表达式静默求值成空串——整页 NET 是 `–`，没有任何报错。
        decls = [
            VarDecl(RAW_NET, "NET 数据源（trigger:net-poll 写入的一行 JSON）", "{}",
                    written_by="trigger"),
            VarDecl("net_status", "NET bridge state: OK / STALE / OFFLINE", "–",
                    written_by="trigger"),
        ]
        for key, desc, default in NET_FIELDS:
            decls.append(VarDecl(key, desc, default, written_by="trigger"))
        decls += [
            VarDecl(RAW_WAN, "公网测速回执（scripts/act.py 输出的一行 JSON）", "{}"),
            VarDecl(RAW_LAN, "内网测速回执（scripts/act.py 输出的一行 JSON）", "{}"),
            VarDecl(feed.TASKS_VAR,
                    "任务三态回执：tasks.json，每秒刷新（trigger:task-poll）",
                    "{}", written_by="trigger"),
        ]
        return decls

    # ------------------------------------------------------------------
    # 给 HOME 的钩子
    # ------------------------------------------------------------------
    def home_value(self):
        s = v("status")
        return E.raw("(%s) == 'OK' ? '正常' : ((%s) == 'STALE' ? '陈旧' : '离线')"
                     % (s, s))

    def home_sub(self):
        """首页那格的副行：公网下行 + 内网总量。

        两个数放在一起是有意的：**"出口在跑多少"和"家里在跑多少"**。
        有人抱怨网慢的时候，这两个数一起看就知道是外面堵还是家里堵。
        """
        return E.cat("↓ ", v("down"), " · 内网 ", r("lan_down"))

    # ------------------------------------------------------------------
    # 那一页
    # ------------------------------------------------------------------
    def page(self, ctx) -> PageSpec:
        """十格。纵向分四组，横向分「看外面 / 看家里」（v45）：

            WAN     CPU    公网↓   公网↑   GitHub      ← 上排：通不通 → 累不累 → 出网 → 出国
            连接    温度    内网    内网延迟  主机         ← 下排：连接表 → 热量 → 家里

        **纵向成对**是这一版的骨架：

            第 1 列  WAN / 连接      网络层：通没通、连接表满没满
            第 2 列  CPU / 温度      负载：算力、散热（同一件事的两面）
            第 3-5 列                 上排看外面（公网一对 + GitHub），
                                      下排看家里（内网 + 内网延迟 + 主机）

        为什么温度和连接换了位置（v44 是温度左、连接右）：v44 竖着读是
        `WAN/温度`、`CPU/连接`，两列都在交叉两件事；换过来之后每一列都
        只有一个主题。这个错很小，但读的时候要多想一步才知道"这一列在
        说什么"。

        **内网为什么只有一个数**（v45，v44 是一对）：所有 LAN 物理口求和
        这个算法下，`Σrx` 和 `Σtx` 必然相等 —— 同一个帧过桥，在入口口记
        rx、在出口口记 tx，两个方向都数到了它。实测单向 600MB（Mac eth5 →
        NAS eth1）：`eth5 rx +665.2MB / eth1 tx +659.3MB`，Σrx=672.9、
        Σtx=665.0。这不是测量错误，是"过桥总字节"的两个视角。

        真正的方向只能按主机配对（谁发给谁），而 nlbwmon 看不到内网互传
        （实测 300MB 内网传输，nlbwmon 总量零变化 —— 它只看转发到外网的
        连接）。所以合并成一格，标签**不带箭头**：没有 ↓/↑ 本身就是信息，
        旁边两格的箭头说明它们是方向量，它不是。
        """
        return PageSpec(
            note="网络",
            cells=[
                # ============ 第一排：通不通 → 累不累 → 出网 → 出国 =========
                #
                # 第 1 列 WAN：主值 `UP` / `DOWN` 原文不翻译——这两个词在
                # 路由器后台、在光猫上、在运营商工单里都是同一个词。副行给
                # 公网 IP（拨上了但没有地址，等于没通）。全屏唯一带红绿灯的格。
                Slot(spec.state(ctx, "net", "wan_state", "WAN", v("wan_state"),
                                sub=v("wan_ip"))),
                # 第 2 列 CPU。第 1 列问"线通不通"，第 2 列问"路由扛不扛得住"
                # —— conntrack 打满、规则写错、Docker 起了一堆东西，表征
                # 都是这一个数。
                Slot(meter(ctx, "net", "cpu", "CPU", v("cpu"))),
                # 第 3-4 列公网一对。形状（trend）一致、只有颜色不同
                # （rx 青 = 进、tx 橙 = 出），"这两个是同一个方向对"就不需要
                # 文字解释。
                Slot(spec.trend("公网 ↓", r("down"), unit="b/s",
                                spark=r("spark_dn"), spark_hi=r("spark_dn_hi"),
                                tone="rx")),
                Slot(spec.trend("公网 ↑", r("up"), unit="b/s",
                                spark=r("spark_up"), spark_hi=r("spark_up_hi"),
                                tone="tx")),
                # 第 5 列上排 GitHub：测的是"出国这条线顺不顺"，和上面两根
                # 公网速率是同一个问题（看外面）。
                #
                # **副行必须带丢包率**——只说 `104ms` 会被读成"网络没问题"，
                # 而那个数是丢了一半包之后剩下来的平均值。
                Slot(spec.reading("GitHub", r("lat_gh"), unit="ms",
                                  sub=E.cat(r("loss_gh"), "% 丢包"),
                                  tone=ctx.tone("net", "lat_gh"),
                                  tint=ctx.tint("net", "lat_gh"),
                                  metric="net.lat_gh")),
                # ============ 第二排：连接表 → 热量 → 家里 =================
                #
                # 第 1 列 连接：拖垮路由最常见的原因。主值写"多少条"，条画的
                # 是"占上限几成"——两个数两个刻度。v30 及以前把绝对条数喂给
                # 0–100 的条，128 条就满格，那根条只会说"有不少"。
                Slot(meter(ctx, "net", "conns_pct", "连接", v("conns"), "条",
                           pct=v("conns_pct"))),
                # 第 2 列 温度：和 MAC 页、NAS 页同一个形状、同一套量程
                # （`spec.TEMP_RANGE` 是 CPU 的尺子），两页的温度长得一样就
                # 不用每次重新认一遍。
                Slot(spec.temperature(ctx, "net", "temp", "温度", v("temp"))),
                # 第 3 列 内网总量。**只有一个数，标签不带箭头**——没有 ↓/↑
                # 本身就是信息：旁边两格有箭头说明它们是方向量，它没有。
                #
                # One number, no arrow in the label (the neighbors have
                # arrows, so its absence says "not directional"). Summed over
                # all LAN ports, rx equals tx by construction: one bridged frame
                # is counted as rx on the entry port and tx on the exit port.
                # Measured on a 600MB one-way transfer (eth5 rx +665.2MB, eth1 tx
                # +659.3MB). Per-host pairing would give true direction, but
                # nlbwmon does not see LAN-to-LAN traffic. Value is lan_down;
                # either side is the same.
                Slot(spec.trend("内网", r("lan_down"), unit="b/s",
                                spark=r("lan_dn"), spark_hi=r("lan_dn_hi"),
                                tone="rx")),
                # 第 4 列 内网延迟：回答"这几个设备是不是真的本地直连"。
                # 该是 0.2–0.5ms；跳到几十毫秒说明有设备漫游到无线、或者
                # 绕了旁路由一圈。和左边那格同一个"看家里"的问题。
                Slot(spec.reading("内网延迟", r("lat_lan"), unit="ms",
                                  sub=E.cat(r("loss_lan"), "% 丢包"),
                                  tone=ctx.tone("net", "lat_lan"),
                                  tint=ctx.tint("net", "lat_lan"),
                                  metric="net.lat_lan")),
                # 第 5 列 主机：v45 内网合并后腾出来的那一格。选它是因为它是
                # 唯一能进"看家里"这一组的候选——回答"是不是有人在下东西"。
                #
                # 副行给 DHCP 租约数：`hosts` 是"最近有流量的"，`leases` 是
                # "登记在册的"；两个数差得多，说明有一批设备在网但静默
                # （电视、音箱、摄像头）。
                #
                # 排除掉的候选：路由内存（属于第 2 列"负载"）、公网延迟
                # （和 GitHub 重复）、链路抖动（常年 0，没有信息量）。
                Slot(spec.reading("主机", r("hosts"), unit="台",
                                  sub=E.cat("租约 ", r("leases")))),
            ],
            actions=(
                self._speed(RAW_WAN, "公网测速", "speed wan", "K1",
                            idle="公网下行 · 12 秒", task="wan", fit="1234 Mbps"),
                self._speed(RAW_LAN, "内网测速", "speed lan", "K2",
                            idle="内网 4 路 · 10 秒", task="lan", fit="8.8 Gbps"),
            ),
        )

    # ------------------------------------------------------------------
    # 两颗测速键
    # ------------------------------------------------------------------
    def _speed(self, raw: str, label: str, sub: str, key: str,
               idle: str, task: str, fit: str):
        """一颗测速键 + 它上面那条条屏。

        **没测过时大字写动作名**（`公网测速`），测完换成实测速度——条屏
        只有三行，第一行留给"这次用的什么口径"，第二行回答"多少"。

        第一行写的是**这次测的是什么口径**（`公网下行 · 12 秒` /
        `内网 4 路 · 10 秒`），不是"还没测过"也不是"现在到哪一步"：口径是
        常量，而状态由第三行的时间戳、第二行的实时数字和右上角那颗灯说。

        三态（v19）：按下 → `act.py` 立刻写一条 running（黄灯 + 转圈 +
        边测边变的瞬时速率）→ worker 跑完写结果（绿/红 + 最终值）。
        `tasks_raw` 由 `trigger:task-poll` 每秒刷新，所以这段中间状态
        看得见；原来是按下之后屏上 8 秒不动，和人以为的"键坏了"没区别。

        两个口径为什么变（v23）：内网从"ssh 读 NAS 的 dd"改成"iperf3 打到
        主路由"（1.5 → 9.4 Gbps，原来量的是 ssh 加密开销）；公网从"清华
        单路 6 秒"改成"中科大 12 秒、丢前 3 秒"（181 → 1059 Mbps，原来量的是
        清华对移动的限速加上慢启动）。

        **谁在拉也变过（v61）**：公网这一格原来由本机发起。那是"这台 Mac
        能跑多快"，中间夹着 macOS 的代理设置、防火墙、网卡协商——开着代理
        的时候量到的甚至不是宽带的数。现在改成 ssh 到主路由、由路由器自己
        curl：量的是宽带出口。**两者不是同一件事**，数值不必相等。

        路由器自带的 Ookla `speedtest`（iStoreOS 的 speedtestcli 1.2.0）试过，
        **不能用**：国内节点全部 `Cannot open socket`，能连的只有境外节点，
        测出 5 Mbps / ping 1047ms —— 那是国际出口，不是宽带。

        **源可配（v62）**：主源默认取 ISP 自己的测速节点（地址放在
        site.json 的 `speed.mobile_node`，不写进仓库——它同时说明了你家
        用哪家宽带），没配就只用公共镜像站。两个源差三成，所以那一格的
        第一行会写清是谁给的数（`移动下行` / `中科下行` / `本机下行`）。
        """
        return Action(
            label=label,
            acts=Acts().exec_cmd("%s %s" % (ACT, sub), cwd=REPO_ROOT,
                                 timeout_ms=20000, into=raw),
            # `into` 不能省：exec 的 stdout 只有在此项里点名才会进变量。
            # 现在条屏读的是 `tasks_raw`，这里留着是为了按下那一帧立刻有个
            # 回执可查（`panel doctor` 与手工排障都靠它）。
            # `fit` 必须写**最长的那个结果**（`888 Mbps`），不是动作名：
            # 字号是构建期定死的，按 `公网测速`（4 个汉字）选会得到 34px，
            # 而 8 个半角的 `931 Mbps` 在 34px 下要 157px，越过 155 的上限。
            # 注意：**虚拟面板不能用来判这件事**——它把每条条屏都画成
            # 288×288 正方形，字随高放大、框随宽放大，字总是相对更大，
            # 任何字号都会在那里换行。详见 widgets/hud.py 的模块头。
            fit=fit,
            **feed.task_hud(task, idle_msg=idle, idle_ts="按 %s 开始" % key),
        )


NET = Net()
