"""NAS —— 群晖存储场景。一页十格 + 体检 / 校验两颗键。

这台机器是什么
--------------
DS918+（4 核 J3455 / 11.8G 内存 / DSM 7.4.1），四块 WD 紫盘做 RAID5，
两个 NVMe 做共享只读缓存，卷 /volume1 是 btrfs。上面跑 4 个容器
（vaultwarden / frpc / sun-panel / portainer_agent），同时是 PVE 的
NFS 存储和这台 Mac 的 Time Machine 目标。

一页要回答的问题
----------------
NAS 和 MAC / PVE 不一样：它不是"忙不忙"的问题，它**只有两种状态**——
盘还够用，或者不够用；阵列是完整的，或者不是。所以第一排五格全是存储，
第二排才是机器本身：

    ① 空间   ② 阵列   ③ 缓存   ④ 盘温   ⑤ 校验
    ⑥ CPU    ⑦ 内存   ⑧ 容器   ⑨ 备份   ⑩ 流量

为什么"校验"占一格（而不是 CPU 温度）
------------------------------------
btrfs 的静默损坏（bitrot）在文件系统层面**没有任何症状**：文件能打开、
大小对、`ls` 正常，只有校验的时候才知道某个块已经坏了。所以"上次校验是
多少天前"是这台机器上唯一一个**没人会主动去看、但拖着就危险**的数字。
2026-11-12 实测它停在 **90 天前**（8 月 14 日跑过 5.31 TiB / 0 错误），
正好该跑一次——格子报这个数，K2 就是"现在跑"。

CPU 温度不在这十格里：它在 K1 体检里出，因为 NAS 的 CPU 常年 45–55°C，
不进视野也不会出事，而盘温会。

为什么备份格读 Time Machine 而不是 Hyper Backup
--------------------------------------------
这台机器上真在跑的是 Time Machine（`Mac-mini.sparsebundle`，2026-11-12
凌晨还在写）。Hyper Backup 没配任务。一格只能报一个"最近一次备份"，那就
报真的在跑的那个——报一个不存在的任务等于那一格永远是 `–`。

数据从哪来
----------
`scripts/nasstat`：SSH 到 NAS 跑一段只读 shell，把结果压成一行 JSON 写进
`nas_raw`。30 秒一次（`trigger:nas-poll`）。

为什么不走 DSM WebAPI：要 WebAPI 就得在机器上建服务账号、把密码放进
`/etc/nas-panel.conf`，还得维护会过期的 session；而 WebAPI 根本给不出
`mdstat` 的成员状态、`btrfs scrub` 的上次时间、容器数这几样——它们才是
这一页的主体。SSH 这条通道本来就有（root 免密，端口 8192），零新增凭据。

为什么 30 秒：空间、阵列、温度的变化尺度是小时。1 秒一次只是让 SSH 握手
白烧 CPU。实测一次采集 1.1 秒（含 0.5 秒采样窗口）。

两颗键
------
K1 体检：只读。四块盘的 SMART 结论 + 坏道/待定扇区 + 阵列 + 缓存 + 上次
         校验，压成一句"4 盘 PASSED / 0 坏道"。盘不会突然坏，但坏道数会
         从 0 变 1——这一格就是给那个时刻准备的。
K2 校验：起一次 btrfs scrub（`-d` 后台，5.3 TiB 约 4.5 小时）。条屏读的是
         `nas_raw.scrub_run`，所以按完 30 秒内自己会变"校验中"，跑完自己
         变回天数——不需要回执变量。

         scrub 是**安全的**：只读扫块、发现坏块时用 RAID 的其余副本修复，
         不改文件内容。它也是这台机器上唯一值得做成按键的维护动作（快照
         没启用、Hyper Backup 没配、清理回收站要遍历 5.3T）。
"""
from __future__ import annotations

from panel.core import expr as E
from panel.core import feed
from panel.core.actions import Acts
from panel.core.context import REPO_ROOT
from panel.core.scene import Action, PageSpec, Scene, Slot, VarDecl
from panel.widgets import spec

ACT = "python3 scripts/nasact"

RAW_NAS = "nas_raw"
RAW_CHECK = "nas_check"


def r(path: str, default: str = "–") -> E.Expr:
    """从 `nas_raw` 里取一个字段。口径与 NET / PVE / HA / MAC 的 `r()` 一致。"""
    return E.fallback(E.join(E.jsonpath(E.var(RAW_NAS), "$." + path), ""), default)


def meter(ctx, key: str, label: str, value) -> Slot:
    """百分比格：数字 + 段条 + 过线换判词 + 整格淡染。"""
    return Slot(spec.meter(ctx, "nas", key, label, value))


def aged(ctx, key: str, label: str, value, suffix: str, sub) -> Slot:
    """一个"多久以前"的格：`90天前` 大字 + 注脚，过线时换色。

    为什么把"天前"并进主值、而不是放进单位槽：单位槽在**标签那一行的右端**
    （`空间 … %` / `盘温 … °C`），放 `天前` 会让那行读成"校验 天前"，而
    数字在下面另起一行——两个词被拆到屏幕的两头。`%` 和 `°C` 是符号，符号
    放哪都行；"天前"是话，话要跟在数字后面。

    为什么不用 `meter`：天数和小时数**没有上限**，画成条只能画到某个假想
    的天花板（"90 天占满"是随便定的），而条一满就再也看不出 200 天和 400
    天的区别。这两格要的是"过头了没有"，不是"占了多少"。
    """
    return Slot(spec.reading(label, E.cat(value, suffix), sub=sub,
                             tone=ctx.tone("nas", key),
                             tint=ctx.tint("nas", key),
                             metric="nas.%s" % key))


class Nas(Scene):
    id = "nas"
    name = "NAS"
    icon = "▥"

    def home_label(self):
        return "存储"

    def metrics(self):
        from . import metrics as _m
        return _m.METRICS

    def sources(self):
        from . import metrics as _m
        return getattr(_m, "SOURCE", {})

    def vars(self):
        return [
            VarDecl(RAW_NAS, "nasstat 输出的存储指标（一行 JSON）", "{}",
                    written_by="trigger"),
            VarDecl(RAW_CHECK, "体检回执（scripts/nasact 输出的一行 JSON）", "{}"),
        ]

    # ------------------------------------------------------------------
    # 给 HOME 的钩子
    # ------------------------------------------------------------------
    def home_value(self):
        """首页那格：**阵列有问题就报阵列，否则报还剩多少**；取不到数说"离线"。

        顺序不能反：空间满了是"该清理了"，阵列降级是"今晚就得换盘"。
        平时报的是 `剩 5.2T` 而不是 `50% 满`——"满"是个要人换算的词，
        "还剩多少"才是打开首页时真正想知道的那个数。

        离线判断排在最前（2026-11-21 交付审查补的）
        ------------------------------------------
        原来没有这一支，而且**兜底值恰好会伪装成健康**：`pool_bad` 取不到时
        兜底 `"0"`，于是条件为假、走到 `concat('剩 ', sp_a)`，屏上写 `剩 –`。
        那看起来像"空间读数暂时为空"，实际是整条数据链断了——验收第五条
        要防的就是这个。`status` 由 nasstat 给（OK / STALE / OFFLINE）。
        """
        s = r("status", "OFFLINE")
        return E.raw("(%s) == 'OFFLINE' ? '离线' : ((%s) != '0' ? '阵列降级' : concat('剩 ', %s))"
                     % (s, r("pool_bad", "0"), r("sp_a")))

    def home_sub(self):
        """副行：用量 + 盘温。这台机器上"还剩多少"和"热不热"是同一件事。"""
        return E.raw("(%s) != '0' ? concat('缺 ', %s, ' 盘') "
                     ": concat(%s, '%% 用 · ', %s, '°C')"
                     % (r("pool_bad", "0"), r("pool_bad", "0"),
                        r("sp"), r("dsk")))

    # ------------------------------------------------------------------
    # 那一页
    # ------------------------------------------------------------------
    def page(self, ctx) -> PageSpec:
        return PageSpec(
            note="群晖",
            cells=[
                # --- 第一排：存的（这台机器存在的全部理由）-------------
                # 空间是第一格：它是唯一一个"每天都会变、变到头就停机"的数。
                meter(ctx, "sp", "空间", r("sp")),
                # 阵列和缓存都用 `state`（值 + 红绿灯）而不是 bar：它们是
                # 二值判断，没有"降级了 30%"这种中间态。
                Slot(spec.state(ctx, "nas", "pool_bad", "阵列", r("pool"),
                                sub=E.raw("(%s) == '0' ? concat(%s, ' 盘在位') "
                                          ": concat('缺 ', %s, ' 盘')"
                                          % (r("pool_bad", "0"), r("pool_n"),
                                             r("pool_bad", "0"))))),
                Slot(spec.state(ctx, "nas", "cache_bad", "缓存", r("cache"),
                                sub="NVMe")),
                # 盘温取四块里最高的那块：四格分开摆会占掉半页，而"哪块热"
                # 这件事该去 DSM 看，屏上只回答"有没有哪块热到该管"。
                Slot(spec.disk_temperature(ctx, "nas", "dsk", "盘温", r("dsk"))),
                # 校验的天数 + 正在跑就写"校验中"。后者优先：跑到第 3 小时
                # 的时候屏上还写"90天前"，人会以为没按下去。
                aged(ctx, "scrub_d", "校验", r("scrub_d"), "天前",
                     E.raw("(%s) == '1' ? '校验中' : concat(%s, ' 错误')"
                           % (r("scrub_run", "0"), r("scrub_err", "0")))),
                # --- 第二排：这台机器在干什么 --------------------------
                meter(ctx, "cpu", "CPU", r("cpu")),
                meter(ctx, "mem", "内存", r("mem")),
                Slot(spec.state(ctx, "nas", "cont_bad", "容器", r("cont"),
                                sub="Docker")),
                # 备份：小时数。48 小时没备份说明 Time Machine 断了——那个
                # 故障在 Mac 那头完全看不出来（它会一直重试），只有 NAS 这
                # 边能看见"最后一个 band 是三天前的"。
                aged(ctx, "bak_h", "备份", r("bak_h"), "h前", r("bak_n")),
                # 流量只给下行 + 一截上行注脚：NAS 的读远大于写，两条并排
                # 摆会让上行那条永远是一条平线，占一格不如换成一格注释。
                Slot(spec.reading("流量", r("dn"), unit="B/s",
                                  sub=E.cat("↑ ", r("up")))),
            ],
            actions=(self._check(), self._scrub()),
        )

    # ------------------------------------------------------------------
    # 两颗键
    # ------------------------------------------------------------------
    def _check(self) -> Action:
        """K1 体检：四块盘的 SMART + 阵列 + 缓存 + 上次校验，只读。

        结果走回执变量（`nas_check`），因为 SMART 要跑四次 `smartctl`，
        最长那条能到 3 秒——不能指望 `nas_raw` 那一拍刚好拍到它。
        """
        return Action(
            label="体检",
            acts=Acts().exec_cmd("%s check" % ACT, cwd=REPO_ROOT,
                                 timeout_ms=18000, into=RAW_CHECK),
            # 大字最长的一帧是"4 盘正常"（5 字），按它定字号。
            fit="4 盘正常",
            **feed.hud(RAW_CHECK, idle_msg="SMART · 阵列 · 缓存",
                       idle_ts="按 K1 体检"),
        )

    def _scrub(self) -> Action:
        """K2 校验：起一次 btrfs scrub，后台跑。

        条屏三行**全部读 `nas_raw`**，不用回执变量：scrub 起没起、跑到
        哪儿，`nas_raw.scrub_run` 每 30 秒都在报，比一次性的回执更准。

        为什么不去按第二次读进度：5.3 TiB 要 4.5 小时，人不会守着。真正
        有用的是"它还在跑吗 / 跑完了没有"，而这两件事 `scrub_d` 和
        `scrub_run` 已经回答了。
        """
        return Action(
            label="校验",
            top=E.raw("(%s) == '1' ? '校验中 · 别断电' : concat('上次 ', %s, ' 天前')"
                      % (r("scrub_run", "0"), r("scrub_d"))),
            big=E.raw("(%s) == '1' ? '跑着' : '校验'" % r("scrub_run", "0")),
            bottom=E.raw("(%s) == '1' ? '约 4.5 小时' : '按 K2 开始'"
                         % r("scrub_run", "0")),
            # 灯：正在跑给紫（发出去了，结果不归这块屏管），上次有错给红。
            state=E.raw("(%s) == '1' ? '2' : (%s) != '0' ? '0' : ''"
                        % (r("scrub_run", "0"), r("scrub_err", "0"))),
            fit="校验",
            acts=Acts().exec_cmd("%s scrub" % ACT, cwd=REPO_ROOT,
                                 timeout_ms=18000),
        )


NAS = Nas()
