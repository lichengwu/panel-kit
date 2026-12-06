"""PVE —— 虚拟化场景。一页十格 + 更新 / 备份两颗键。

数据从哪来
----------
路由器上的 `pvepanel.cgi` 拉一次 `/cluster/resources`（节点 + VM/CT + 存储
都在同一个数组里），把整个集群压成一份扁平 JSON，`trigger:pve-poll` 每 15 秒
把它读进 `pve_raw`。场景这边一条 `r("字段")` 取一个值，不做二次加工。

为什么不是 Companion 直接打 8006：PVE 要 API token 头，而"CPU 最高的 9 台"
这种排序面板的表达式语言算不出来（没有数组、没有排序）。和 NET 一样的边界：
**场景不碰网络，只碰排版**。

15 秒而不是 5 秒：节点 CPU 是瞬时值，5 秒一跳会让同一台在 3% 和 40% 之间跳，
看着像在抽风；15 秒刚好滤掉一点毛刺，又不至于让"刚起的 VM"半分钟才出现。

一页装十格（v13）
-----------------
旧版四页：总览 / 虚拟机 / 节点 / 存储与 IO。合并后一屏回答**三个层级**的问题：

    这一排：平台健康吗（集群状态、跑着几台、CPU、内存、存储水位）
    这一排：还剩多少（内存余量、存储余量）——"还能不能再起一台"最常问
    这一排：谁在动（最忙节点、磁盘读写）

丢掉的是"Top 9 虚拟机清单"和"两台节点各五格"：前者每 15 秒重排一次，
位置记忆永远建立不起来；后者在 10 格里只放得下两台机器的三项，不如把
集群总量和一格"最忙节点"放在一起——真要知道是哪台，点开 PVE 网页比
这块屏快。

两颗键是这套里唯一"会动生产环境"的
---------------------------------
K1 升级、K2 备份，两个都是**连按两次**才真执行（判据在
`scripts/act.py` 的 `_consume_arm`：第一次按下写时间戳，60 秒内再按才跑）。

为什么不用"第一次按下 -> 条屏变红框 -> 3 秒内再按"那套动画：Companion 的
样式变化没法在运行时触发（反馈只在渲染那刻求值），要做成那样得靠
`panel repaint` 重建整块屏——为了一个确认框重启 Companion 不值得。
所以确认状态走**文字**：第一下之后条屏第三行变成"5"、第二行变成
"pve1 4 · pve2 1 项待更新 · 60 秒内再按一次"，看得见、且不需要重建。

为什么升级不在前台跑
------------------
`apt-get dist-upgrade` 可能几分钟，而 exec 的超时上限是 20 秒（写死
`min:500,max:20000`）。掐在 dpkg 中间会让节点停在半装状态——那比不升级糟。
所以前台只负责**起**它（`nohup ... &`），真实进度在节点的
`/var/log/n4panel-upgrade.log` 里。
"""
from __future__ import annotations

from panel.core import expr as E
from panel.core import feed
from panel.core.actions import Acts
from panel.core.context import REPO_ROOT
from panel.core.scene import Action, PageSpec, Scene, Slot, VarDecl
from panel.widgets import spec
from panel.widgets.cell import Cell

ACT = "python3 scripts/act.py"

#: 两个回执变量：升级和备份各自一份，互不覆盖。
RAW = "pve_raw"          # data source, written by trigger:pve-poll
RAW_UP = "pve_up_raw"
RAW_BK = "pve_bk_raw"


def r(path: str, default: str = "–") -> E.Expr:
    """从 `pve_raw` 里取一个字段。取值口径和 NET 的 `r()` 完全一致。"""
    return E.fallback(E.join(E.jsonpath(E.var("pve_raw"), "$." + path), ""), default)


def meter(ctx, key: str, label: str, value, unit: str = "%") -> Cell:
    """百分比格：数字 + 段条 + 过线换判词 + 整格淡染。形状见 `widgets/spec.py`。"""
    return spec.meter(ctx, "pve", key, label, value, unit=unit)


class Pve(Scene):
    id = "pve"
    name = "PVE"
    icon = "▦"

    def home_label(self):
        return "服务器"

    def metrics(self):
        from . import metrics as _m
        return _m.METRICS

    def sources(self):
        from . import metrics as _m
        return getattr(_m, "SOURCE", {})

    def vars(self):
        return [
            # Data source variable, written by trigger:pve-poll (E18).
            VarDecl(RAW, "PVE 数据源（trigger:pve-poll 写入的一行 JSON）", "{}",
                    written_by="trigger"),
            VarDecl(RAW_UP, "PVE 升级回执（scripts/act.py 输出的一行 JSON）", "{}"),
            VarDecl(RAW_BK, "PVE 备份回执（scripts/act.py 输出的一行 JSON）", "{}"),
        ]

    # ------------------------------------------------------------------
    # 给 HOME 的钩子
    # ------------------------------------------------------------------
    def home_value(self):
        """首页那格：几台在跑；端点不通就直说"离线"。

        不能说"0 台运行"：offline 兜底对象里 `vm_run` 就是 0，而那是个
        **占位数字**，不是"所有 VM 都停了"。这两种意思在屏上长得一模一样，
        但一个是灾难、一个只是网络断了一下。
        """
        s = r("status", "OFFLINE")
        return E.raw("(%s) == 'OFFLINE' ? '离线' : concat(%s, ' 台运行')" % (s, r("vm_run")))

    def home_sub(self):
        return E.cat("存储 ", r("disk_worst"), "% · ", r("busy_node"), " 最忙")

    # ------------------------------------------------------------------
    # 那一页
    # ------------------------------------------------------------------
    def page(self, ctx) -> PageSpec:
        return PageSpec(
            note="虚拟化",
            cells=[
                Slot(spec.state(ctx, "pve", "status", "集群", r("status"),
                                sub=E.cat(r("nodes_on"), "/", r("nodes_total"), " 在线"))),
                # "运行中 6" 是个**数**，所以走 fg；v30 及以前是 acc 紫，
                # 那是把界面色当数据色用——紫在这块屏上只表示"这格能按"。
                Slot(spec.reading("运行中", r("vm_run"), unit="台",
                                  sub=E.cat("共 ", r("vm_total"), " · 停 ", r("vm_stop")))),
                Slot(meter(ctx, "cpu", "集群 CPU", r("cpu"))),
                Slot(meter(ctx, "mem", "集群内存", r("mem"))),
                Slot(meter(ctx, "disk_worst", "存储水位", r("disk_worst"))),
                # 余量用绝对值不用百分比：61G 和 61% 是两回事，而"还能不能再
                # 起一台"这个问题的答案是前者。
                Slot(spec.reading("内存余量", r("mem_free"), sub="可分配")),
                # 卷名是注脚，不是第二条主值（v31）。v30 这里用了
                # `mode="name"` 两行主值，为它单独留了一档 25px 字号——
                # 全站只剩这一格用，代价是"统一字号"要带一句例外。
                Slot(spec.reading("存储余量", r("disk_free"), sub=r("disk_worst_name"))),
                Slot(spec.reading("最忙节点", r("busy_node"),
                                  sub=E.cat(r("busy_cpu"), "% CPU"))),
                # 磁盘读写用 reading 不用条：IO 从 0 到 2G/s 都可能，固定量程
                # 要么把日常的 200K 画成空条，要么把 1G 撑爆。
                Slot(spec.reading("磁盘读", r("io_read"), unit="B/s", sub="两台相加",
                                  tone="rx")),
                Slot(spec.reading("磁盘写", r("io_write"), unit="B/s", sub="两台相加",
                                  tone="tx")),
            ],
            actions=(
                Action(
                    label="更新",
                    acts=Acts().exec_cmd("%s pve upgrade" % ACT, cwd=REPO_ROOT,
                                         timeout_ms=20000, into=RAW_UP),
                    # 三态（v19）：按下先亮黄灯转圈（"更新 in progress"），
                    # 两个节点提交完变绿。原来是等 ssh 回来才写回执，
                    # 中间十几秒屏上一动不动。
                    **feed.task_hud("pve-up", idle_msg="两台 · apt 更新",
                                    idle_ts="连按两次才动手"),
                ),
                Action(
                    label="备份",
                    acts=Acts().exec_cmd("%s pve backup" % ACT, cwd=REPO_ROOT,
                                         timeout_ms=20000, into=RAW_BK),
                    **feed.task_hud("pve-bk", idle_msg="vzdump · 全部",
                                    idle_ts="连按两次才动手"),
                ),
            ),
        )


PVE = Pve()
