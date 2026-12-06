"""构建上下文：把"全站一致的公共能力"集中在一个地方。

这里放的每一条，都是"每个场景都一样、所以不该让场景重复写"的东西：

    cid()             控件 id 的命名规则（含状态指纹，改一处全站对齐）
    fp()              一个场景当前的状态指纹
    goto()            格子的点击跳转（纯导航）
    knob()            四个旋钮各干什么
    hud()             四条条屏各显示什么
    frame()           一整页的旋钮 + 条屏，场景只管十格内容

四个旋钮的契约（v13 定稿，v17 落地）
====================================

    K1  本页第一件事   旋 = 不响应      按 = 执行（测速 / 更新 / 串流…）
    K2  本页第二件事   旋 = 不响应      按 = 执行（测速 / 备份 / 清理…）
    K3  屏亮度         旋 = 5% 一格     按 = 回 70%
    K4  换区           旋 = 前后换场景   按 = 回 HOME

为什么 K1/K2 从"亮度 / 刷新"变成"本页前两件事"
--------------------------------------------
v9 的契约是 K1 亮度、K2 刷新、K3 这一层、K4 上一层，四颗键各管一种**全局**
能力。问题是：那块屏上真正想做的事（测一次速、备份一次、开一下串流）全都
只能靠手指点格子，四个旋钮一个都不参与。而"刷新"这件事，数据源自己每 5 秒
就在做，K2 按下去只是把同一件事提前 3 秒——一颗永远不必按的键。

v13 改成：**K1/K2 是这一页的前两件事**，K3/K4 是两件必须永远在位的事
（亮度、换区）。于是四个旋钮里有两颗每天在用，另两颗永远在同一个位置。

为什么亮度从 K1 挪到 K3
----------------------
"按错了会怎样"决定键位。K1 在最左边，是拇指最先碰到的一颗；它现在挂着
公网测速、PVE 升级、清理磁盘这类**会动真东西**的动作。把"亮度"这种无所谓
的键放在最左边，等于把最危险的位置给了最安全的功能。

反过来，亮度是唯一一颗"闭着眼也知道自己在干什么"的键（屏幕亮暗是即时
反馈），放在 K3 这个中间偏右的位置最不容易误触，也最容易在暗处摸到。

为什么 K1/K2 转动不响应
----------------------
旧版 K3 转到"没有下一页"时会停在原地，用户的判断是"这键坏了"。所以凡是
没有候选的旋转，一律**不接动作**并在条屏上写明，而不是给它一个空转。
K1/K2 的候选数是 0（一页只有两件事，都靠按），因此旋 = 不响应。

STAMP 与状态指纹（v17）
=======================

    id = bank:g.<STAMP>.<场景>.<指纹>.<槽>

`STAMP` 换血的理由见下面那条长注释（渲染缓存）。**指纹**是这次新加的：
颜色必须跟着数据变，而 Companion 的反馈只在渲染那一刻求值（变量后来变了
它不重算，八组对照实验全灭）。于是唯一能让"这一格从紫变红"生效的办法是
**换 id 逼它重画**：

    正常 / 警告 / 故障 各算一个指纹，状态一变 → 整页 18 个控件的 id 全变
    → Companion 的渲染缓存命中不了 → 用新颜色重画一遍

指纹按**数据源**分组（`status.fingerprint`）：HA 的一扇窗开了不该让 PVE
那页也重建。首页是个例外，它显示四个源，任何一家变了它都该重建。

代价是切换那一两秒（`panel repaint` 重新 apply + 重启 Companion）。告警不是
每秒发生的事，一天切换几次，这个代价买的是"不读数字也知道哪一格不对"。
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Dict, List, Optional  # noqa: UP035

# Layering exception, made explicit: this module turns scene hooks into
# controls, so it must know the HUD strip and the knob. It is the ONLY kernel
# module allowed to import widgets; widgets themselves depend on core
# (layers/theme/i18n), so any second importer would close a real import cycle.
# Guarded by tests/test_architecture_hygiene.py (only context.py may do this).
from ..widgets.hud import Hud, adjacent
from ..widgets.knob import Knob
from . import expr as E
from . import status as status_mod
from .actions import Acts
from .control import Control
from .geometry import Device
from .pagebook import PageBook
from .theme import Theme, counterpart

#: 仓库根。给 `exec` 当工作目录用——Companion 进程自己的工作目录是 `/`
#: （LaunchServices 拉起来的），相对路径在那里一律找不到文件。
REPO_ROOT = str(Path(__file__).resolve().parents[2])

#: 首页在控件命名里的"场景名"。它不是真场景（页号簿里没有它），
#: 但控件 id 需要一个前缀，沿用同名让日志可读。
from .pagebook import HOME_ID as HOME_SCENE  # noqa: E402
from .pagebook import SETTINGS_ID  # noqa: E402

#: 全局变量名。集中在这里，避免各处字符串拼错——这类错不会报错，
#: 只会让某个格子永远显示默认值。
#:
#: v13 只剩亮度一处状态：高亮（`ui_sel`）、对象（`ui_obj_id`）、返回页
#: （`ui_sel_ret` / `ui_obj_ret`）全部删除。目录页和详情页一起消失了，
#: 它们存在的理由是"一屏放不下"，而砍到一页之后这个理由没了。
V_BRI = "ui_bri"            # 手动亮度档 1..20
V_BRI_MODE = "ui_bri_mode"  # 0 = 自动 / 1 = 手动 / 2 = 关屏（v39）

#: 自动亮度用到的三个量，全部由 `scripts/bright` 每 60 秒写一次。
#:
#: `ui_bri_auto_pct` 是"如果现在走自动，背光该开多少"。它**不分昼夜**：
#: 夜间黑屏是 `ui_night` 单独的开关，不是"把目标亮度算成 0"。分开的理由
#: 是夜间按 K3 切手动时还要知道"天亮后大概多亮"，那个值只能来自这条曲线。
V_BRI_AUTO_PCT = "ui_bri_auto_pct"
V_NIGHT = "ui_night"
V_LUX = "ui_lux"

#: 亮度步进。K3 转一格 = 5%，20 档转一圈。
#:
#: 原来是四档（20/45/70/95），用户反馈"一次跳 20~25，太粗"。改成 20 档之后
#: 每一格的变化肉眼刚能看出来，转起来像调光而不是换挡。
#:
#: 为什么是 5% 不是 1%：1% 要 100 格才转一圈，想从暗调到亮得拧半天；而且
#: 驱动会把数值做 `pow(t/100, 0.75)` 伽马校正，1% 的差在校正后不到 0.3%，
#: 屏幕上看不出来，只会觉得"转了没反应"。
BRI_MAX = 20
BRI_STEP_PCT = 5

#: K3 按下之后顺手关灯的脚本（v56）。用相对路径 + `cwd=REPO_ROOT`：
#: exec 走 `sh -c` 但环境是 LaunchServices 给的，`~` 和 `PATH` 都不可靠，
#: 而工作目录是这条命令里唯一能钉死的锚点（和 theme_switch 同一个写法）。
SCREENOFF = "python3 scripts/screenoff.py"


#: Control id version segment. Bumping it flushes Companion's render cache.
#:
#: Companion caches the last frame per control id (including the variable values
#: used to evaluate it). The cache survives restarts and deleting cache.sqlite.
#: Once an id freezes, changing content, restarting, or editing expressions does
#: nothing — only a new id works. Full history and evidence: docs/STAMP-history.md.
#:
#: Rule: bump STAMP whenever a change alters layer structure, action sets,
#: page count/order, or constant text baked into expressions.
#: Current: v68 — SETTINGS page added (HOME+1); HOME K4 press opens it.
STAMP = "v69"  # v69: BAMBU 云模式只读富看板，速度并入首格、K1/K2 改舱灯


def ctrl_id(scene: str, fp: str, slot: str) -> str:
    """控件 id 的统一形状：`bank:g.<版本>.<场景>.<指纹>.<槽>`

    前缀 `bank:g.` 是给生成器留的命名空间：部署时只认这个前缀的控件，
    手工做的控件不会被误删。这条约定让"生成"和"手改"能共存。
    版本段和指纹段的作用见上面 `STAMP` 的说明。

    页那一段没有了（v17）：一个场景就是一页，页号不再需要出现在 id 里。
    这是"连续排页号"（`pagebook.py`）的直接结果——页号只活在 `pages` 表里，
    控件 id 里留一个永远等于 0 的页码只会让日志更难读。
    """
    return "bank:g.{}.{}.{}.{}".format(STAMP, scene, fp, slot)


def shared_id(slot: str) -> str:
    """**不要再用**（v36）。留作 K3 在自己那一页之外的兜底 id。

    v13–v35 用这个函数让 K3 亮度 + 它的条屏全站只有一份，当时的理由是
    "亮度与页无关，内容又全靠表达式每帧重算，不需要换 id 来刷新"。
    **后半句是错的**：Companion 只在"某页的控件"上推变量变化，同一个 id
    挂在五页上时，五份都以为别人在管——亮度真的变了，条屏永远停在部署
    那一刻（2026-11-12 实测，见 `frame()`）。

    所以现在 K3 走 `cid(scene, "k3")`，一页一份。这里只保留一条"万一
    有人不传 cid"的退路，别再往里挂会被变量驱动的内容。
    """
    return "bank:g.{}.shared.{}".format(STAMP, slot)


def _with_idle(big, label: str):
    """条屏大字：有结果就写结果，没结果就写动作名。

    只在这一处做这件事，而不是让每个场景自己写 `fld(var, "big", "更新")`：
    写兜底的那一天，恰好是加结果的同一天——两件事一起改，漏掉的那份会
    在**成功执行之后**显示成动作名，看起来像"这一按没生效"。放在这里，
    判据只有一条：表达式求值为空就用名字。

    括号不能省：`a ? b : c || d` 里 `||` 的优先级比三元高，会变成
    `a ? b : (c || d)`。这里恰好还想让它那样算（`c` 是空串），但一个
    靠优先级"恰好算对"的表达式，下一次改中间那段就会反过来。
    """
    if isinstance(big, E.Expr):
        return E.raw("({}) || {}".format(big, E.s(label)))
    return big or label


class BuildContext:
    """一次构建的全部上下文。不可变的部分在 `__init__` 里定死。"""

    def __init__(self, book: PageBook, theme: Theme, device: Device,
                 scenes: list, status: status_mod.Status | None = None) -> None:
        self.book = book
        self.theme = theme
        self.device = device
        self.scenes = {s.id: s for s in scenes}
        #: 场景顺序（K4 的邻接和 HOME 的入口顺序都按这个）
        self.scene_order = [s.id for s in scenes]
        #: 构建期的状态快照。所有"颜色 / 判词"都从这里取，不再由场景自己
        #: 维护一份阈值表——那样两处会漂。
        self.status = status if status is not None else status_mod.empty()
        self._shared: dict[str, Control] = {}

    # --- 命名 ---------------------------------------------------------

    def fp(self, scene_id: str) -> str:
        """这个场景当前的状态指纹。首页把所有源合起来算。"""
        return self.status.fingerprint(scene_id)

    def cid(self, scene_id: str, slot: str) -> str:
        # settings 页没有数据源，指纹恒 static（v68）
        fp = "static" if scene_id == SETTINGS_ID else self.fp(scene_id)
        return ctrl_id(scene_id, fp, slot)

    def shared_id(self, slot: str) -> str:
        return shared_id(slot)

    # --- 状态 ---------------------------------------------------------

    def tone(self, src: str, key: str) -> str:
        """主值颜色 token：正常 `fg`，过线 `warn` / `err`。"""
        return self.status.tone(src, key)

    def tint(self, src: str, key: str) -> str:
        """整格染色的 token：正常是空串（不染）。"""
        return self.status.tint(src, key)

    def dot(self, src: str, key: str) -> str:
        """状态点的 token：正常 `ok`，过线 `warn` / `err`。"""
        return self.status.dot(src, key)

    def src_tint(self, src: str) -> str:
        """按**整个数据源**染色，用于首页的领域格和哨兵。

        和 `tint(src, key)` 的区别是粒度：领域格上没有一个具体的量，
        它要回答的是"这一家现在有事吗"。`HOME_SCENE` 会把四个源合起来看。
        """
        return self.status.source_tint(src)

    def verdict(self, src: str, key: str, normal: str = "") -> str:
        """标签带右端写什么：正常写单位（`%`），过线写一句判定（`偏高`）。

        这是旧版每页一张 `LEVELS` 表的替代品。搬到这里之后，同一个 63%
        在 NET 和 PVE 两页不会出现两种判词——它们本来就是两条不同的指标，
        各自的说法写在 `status.METRICS` 里，一个地方。
        """
        return self.status.label(src, key) or normal

    # --- 导航 ---------------------------------------------------------

    def goto(self, spec: tuple) -> Acts:
        """把 `("net", 0)` 变成"写参数 + 跳页"。

        **纯导航**：不记来源页。一个场景一页之后，跳转永远是"去对方那一页"，
        返回全靠 K4 按下回 HOME，不需要记"来时的页"。

        顺序是先写变量再跳页：跳页会立刻重绘，重绘读的是变量的新值。
        反过来做，目标页会先用旧参数画一帧，肉眼能看见闪一下。
        """
        if not isinstance(spec, tuple) or len(spec) < 2:
            raise ValueError(f"goto 要 (场景, 0)，收到 {spec!r}")
        scene_id, sub = spec[0], spec[1]
        params = spec[2] if len(spec) > 2 else {}
        a = Acts()
        for k, v in params.items():
            a.set_var(k, v)
        a.set_page(self.book.page(scene_id, sub))
        return a

    def switch_scene(self, scene_id: str, delta: int) -> Acts:
        """K4 转动：换场景，落点永远是对方那一页。

        旧版是 `this:page ± 9`，在"每个场景都有 9 个内容页"的假设下才成立，
        碰到只有 4 页的场景就掉进占位页。现在每场景一页，换场景就是
        `set_page(对方的唯一那页)`，是常数，不是算式。
        """
        target = (self.book.next_scene(scene_id) if delta > 0
                  else self.book.prev_scene(scene_id))
        return Acts().set_page(self.book.page(target, 0))

    # --- 全局动作 -----------------------------------------------------

    def theme_switch(self) -> Acts:
        """换到另一套配色：**一条 exec，整条链丢到后台跑**。

        v52 之前这里是两条动作：`exec(set-theme.sh --no-restart)` +
        `app_restart`。问题在顺序：**写库必须在 Companion 死透之后**（它还活着
        时写的颜色，会被退出时那次回写盖掉），而 `app_restart` 是"停+起"
        一体的，排不出"先停、再写、后起"。写库一旦失败，两条动作那条链
        也没人再把 App 起回来——面板就停在黑屏上。

        现在只有**一条** exec：`set-theme.sh <id> --detach`。脚本自己起一个
        **新 session** 的后台进程（`nohup` 不够：Companion 退出会按进程组
        收子进程，脚本会跟着一起死，实测连日志都没留下），立刻返回（按键
        不卡），后台那份照「停 → 写 → 起」跑完；写库失败也会把 App 起回来。

        为什么不再挂 `app_restart`：重启由脚本自己做。两条动作都在的话，
        会先起一个（读旧库）、再被脚本杀掉重启，多一次黑屏。
        """
        nxt = counterpart(self.theme)
        return Acts().exec_cmd("./scripts/set-theme.sh {} --detach".format(nxt.id),
                               cwd=REPO_ROOT, timeout_ms=10000)

    # --- 旋钮 ---------------------------------------------------------

    def knob(self, scene_id: str, k: int,
             actions: Sequence = ()) -> Control:
        """第 k 个旋钮在这一页的行为（k 从 0 起）。"""
        if k == 2:
            return self._knob_bri()
        if k == 3:
            return self._knob_zone(scene_id)
        if k < len(actions):
            return self._knob_action(scene_id, k, actions[k])
        return self._knob_idle(scene_id, k)

    def _knob_action(self, scene_id: str, k: int, action) -> Control:
        """K1/K2：本页的一件事。

        默认只吃按下，转动显式不接——空动作在 Companion 里等于没挂，物理上
        转一样没反应；但写成显式的不接，翻库的人一眼能看出"这颗键在这一页
        只有按"。**v52 起，场景可以在 `Action` 上挂 `rotate_left/right`**，
        那种键才把 `rotary` 打开（打印机页：按暂停、转调档）。没挂的仍然
        是"只按不转"，行为不变。
        """
        rotary = bool(action.rotate_left or action.rotate_right)
        knob = Knob("K%d" % (k + 1), action.short)  # noqa: UP031
        c = Control(self.cid(scene_id, "k%d" % (k + 1)),  # noqa: UP031
                    knob.render(self.theme), rotary=rotary,
                    reskin=knob.render)
        if action.acts:
            c.down(action.acts)
        if action.release:
            # v57：松手时才动手（长短按）。`acts` 那边此时只记时刻。
            c.up(action.release)
        if rotary:
            c.rotate(action.rotate_left, action.rotate_right)
        if action.hud_acts is not None:
            # 条屏不跟着变哑：它比旋钮大得多，是拇指最先落的地方。
            c.hud_down = action.hud_acts
        return c

    def _knob_idle(self, scene_id: str, k: int) -> Control:
        """这一页没有第 k 件事。

        留一颗**看得见但按不动**的旋钮，而不是干脆不画：真机上四个旋钮
        都在那儿，只有三个有内容会让"第几个是哪颗"失去对应关系。
        条屏上同一行会写「无操作」，按下去没有反应就不算撒谎。
        """
        knob = Knob("K%d" % (k + 1), "—", active=False)  # noqa: UP031
        return Control(self.cid(scene_id, "k%d" % (k + 1)),  # noqa: UP031
                       knob.render(self.theme), reskin=knob.render)

    def _bri_now(self) -> E.Expr:
        """此刻该发多少背光（0..100）。所有"设背光"的地方都用这一份。

        三种归零的来源：手动关屏、夜间自动、以及关屏模式下的一切。写在
        一处，是因为它是**唯一**允许把 0 发给硬件的地方——散开写的话，
        某天改夜间规则时会漏一处，屏幕就会在半夜亮一下。
        """
        mode = E.var(V_BRI_MODE)
        return E.raw(
            "(%s) == 2 ? 0 "  # noqa: UP031
            ": ((%s) == 1 ? (%s) * %d "
            ": ((%s) == 1 ? 0 : %s))"
            % (mode, mode, E.var(V_BRI), BRI_STEP_PCT,
               E.var(V_NIGHT), E.var(V_BRI_AUTO_PCT)))

    def _knob_bri(self, cid: str = "") -> Control:
        """K3 亮度：三种模式（自动 / 手动 / 关屏），转和按分工不同。

        为什么三件事共用一颗旋钮：N4 只有四颗，K1/K2/K4 各有职责，而这三件
        其实是同一个问题（"屏幕现在多亮"）的三个答案。分开摆的话，人要在
        三颗键之间找"哪个是关屏"。

        转 = 改数值，按 = 换答案。

        **转一下总是进手动**（v39）。人伸手去转，意思就是"我想调"；此刻
        如果还让算法抢控制权，一分钟后它会把亮度拉回去，看起来像"转了没用"。
        从自动进手动时档位接着当前自动亮度走（对齐到最近的 5% 档），所以
        第一下不会跳。

        按的循环是 自动 → 手动 → 关屏 → 自动，但**夜间从关屏回来会直接进
        手动**：自动在夜间等于黑屏，按一下没反应会让人以为键坏了。

        顺序不能换：`set_brightness` 的表达式读的是变量，变量没写就等于
        调了一次旧值。改档位那条必须排在改模式之前——它要用**旧模式**判断
        "这是从自动进来还是从手动进来"。
        """
        mode = E.var(V_BRI_MODE)
        bri = E.var(V_BRI)
        auto = E.var(V_BRI_AUTO_PCT)

        # 自动 → 手动：档位对齐到当前自动亮度；已在手动：正常 ±1。
        # clamp 用三元写，因为表达式引擎只暴露了 round/floor/ceil/abs，
        # 没有 Math.min / Math.max（见 expr.py 的 round_ / floor）。
        to_hi = E.raw(
            "(%s) == 1 ? ((%s) %% %d) + 1 "  # noqa: UP031
            ": (floor((%s) / %d) + 1 > %d ? %d : floor((%s) / %d) + 1)"
            % (mode, bri, BRI_MAX, auto, BRI_STEP_PCT, BRI_MAX, BRI_MAX,
               auto, BRI_STEP_PCT))
        to_lo = E.raw(
            "(%s) == 1 ? (((%s) + %d) %% %d) + 1 "  # noqa: UP031
            ": (floor((%s) / %d) < 1 ? 1 : floor((%s) / %d))"
            % (mode, bri, BRI_MAX - 2, BRI_MAX, auto, BRI_STEP_PCT,
               auto, BRI_STEP_PCT))

        right = (Acts()
                 .set_var(V_BRI, to_hi)
                 .set_var(V_BRI_MODE, 1)
                 .set_brightness(E.raw("(%s) * %d" % (bri, BRI_STEP_PCT))))  # noqa: UP031
        left = (Acts()
                .set_var(V_BRI, to_lo)
                .set_var(V_BRI_MODE, 1)
                .set_brightness(E.raw("(%s) * %d" % (bri, BRI_STEP_PCT))))  # noqa: UP031

        next_mode = E.raw(
            "(({}) + 1) % 3 == 0 && ({}) == 1 ? 1 : (({}) + 1) % 3".format(mode, E.var(V_NIGHT), mode))
        down = (Acts()
                .set_var(V_BRI_MODE, next_mode)
                # 切进手动时把档位对齐到自动亮度；其余情况不动档位。
                .set_var(V_BRI, E.raw(
                    "(%s) == 1 ? (round((%s) / %d) < 1 ? 1 : round((%s) / %d)) : (%s)"  # noqa: UP031
                    % (mode, auto, BRI_STEP_PCT, auto, BRI_STEP_PCT, bri)))
                .set_brightness(self._bri_now())
                # 息屏顺手关灯（v56）。**排在最后**：屏先黑，灯再灭，
                # 顺序反过来的话会先看见灯灭、屏还亮着一两帧。
                #
                # 为什么不在这里直接排"关灯"的动作而要多一个脚本：
                # 这颗键按下是 自动 → 手动 → 关屏 → 自动 的循环，只有第三
                # 步该关灯，而 Companion 的动作组没有条件分支。脚本自己读
                # `ui_bri_mode` 再决定做不做（见 scripts/screenoff.py 头注）。
                #
                # 代价是每次按 K3 多 50–100ms 的 python 启动——按下 K3 本身
                # 就是低频动作，这点时间换"手动档不会误关灯"值得。
                .exec_cmd(SCREENOFF, cwd=REPO_ROOT, timeout_ms=6000))

        knob = Knob("K3", "亮度")
        c = Control(cid or self.shared_id("k3"), knob.render(self.theme),
                    notes="K3 · 亮度（自动/手动/关屏）", rotary=True,
                    reskin=knob.render)
        c.rotate(left, right).down(down)
        return c

    def _knob_zone(self, scene_id: str) -> Control:
        """K4 换区：转 = 前后换场景，按 = 回 HOME。

        首页特殊：它的"按"没有上一层可去（它自己就是最外层），所以按下
        不接动作；转动接成环路的接缝（右转进第一个场景，左转进最后一个）。
        不接空转的理由同 v9：四个旋钮里这颗唯一不好自证，转一下屏幕上
        有反应，至少能证明键是活的。
        """
        knob = Knob("K4", "换区")
        c = Control(self.cid(scene_id, "k4"), knob.render(self.theme),
                    notes="K4 · 换区", rotary=True, reskin=knob.render)
        if scene_id == HOME_SCENE:
            first, last = self.book.scenes[0], self.book.scenes[-1]
            c.rotate(Acts().set_page(self.book.page(last, 0)),
                     Acts().set_page(self.book.page(first, 0)))
            # 首页 K4 按下 = 进设置页（v68）。不直接切语言——owner:
            # "进去挑一项"，直接切是误触源。设置页里语言/主题各一格。
            c.down(Acts().set_page(self.book.settings_page))
        elif scene_id == SETTINGS_ID:
            # 设置页不在换区环路里：转回 HOME / 进第一个场景，按回 HOME。
            first = self.book.scenes[0]
            c.rotate(Acts().set_page(self.book.home_page),
                     Acts().set_page(self.book.page(first, 0)))
            c.down(Acts().set_page(self.book.home_page))
        else:
            c.rotate(self.switch_scene(scene_id, -1),
                     self.switch_scene(scene_id, +1))
            c.down(Acts().set_page(self.book.home_page))
        return c

    # --- 条屏 ---------------------------------------------------------

    def hud(self, scene_id: str, k: int, actions: Sequence = ()) -> Hud:
        """第 k 条条屏在这页显示什么。四块一套模板，位置固定：

            ① 小字（范围）  ② 大字（名字 / 结果 + 单位）  ③ 小字（时间）
            右上角一颗灯
        """
        if k == 2:
            return self._hud_bri()
        if k == 3:
            return self._hud_zone(scene_id)
        if k < len(actions):
            a = actions[k]
            return Hud(top=a.top, big=_with_idle(a.big, a.label),
                       bottom=a.bottom, state=a.state, fit=a.fit or a.label,
                       tone=a.tone,
                       # 条相关三个字段整组透传（v48）。`bar` 空时
                       # Hud 不画条，其余三条条屏的行为一字不变。
                       bar=a.bar or None, bar_tone=a.bar_tone)
        return Hud(top="本页没有要做的事", big="—", bottom="", tone="fg3")

    def _hud_bri(self) -> Hud:
        """K3 条屏：**大字是模式，小字是数值**（v40）。

        v39 是反过来的（大字 72%、第一行写模式），用户对着真机说：「把亮度
        放到上面去，中间把模式放到中间那大字儿」。照做，而且这个分工更对：
        模式是**这块屏的答案**，回答"现在我该不该碰它"；亮度是它的**读数**，
        扫一眼就够，不需要占 57px 的字框。

        三行各回答一件事：

            ① 72% · 318lx    现在多亮，以及（自动时）凭什么
            ② 自动 / 手动 / 关屏   这块屏听谁的
            ③ 按一下手动      按下去会发生什么

        **配色跟另外三条完全一样**（v41）。v40 曾让它与众不同：三个模式各配一个
        颜色（自动紫 / 手动白 / 关屏灰，靠 `bigs` 叠三层），第一行也用主色
        而不是 `fg2`。设计意图是"紫色 = 算法在管"，但一上机就被否掉了——同一排
        四条屏，只有第三条是紫的，读起来是**这块屏坏了**或**这一页不一样**，
        而不是"它在自动档"。四条屏是一个整体，差异必须由**字**说，不由颜色说；
        何况关屏档屏本来就黑着，那格灰谁都看不见。

        提示行里不再出现"K3"（v40，用户原话「不要提示 K3 了」）：这块屏就贴在
        这颗旋钮正上方，写"按一下"指的是哪颗键不需要解释，省下来的两个字
        全部让给动作本身。
        """
        mode = E.var(V_BRI_MODE)
        # 关屏时亮度是 0，不能沿用 `pct`（它在 mode=2 时会算出自动亮度那个
        # 数）——屏黑着还写 72% 是自相矛盾。
        pct = E.raw("(%s) == 2 ? 0 "  # noqa: UP031
                    ": ((%s) == 1 ? (%s) * %d : %s)"
                    % (mode, mode, E.var(V_BRI), BRI_STEP_PCT,
                       E.var(V_BRI_AUTO_PCT)))
        return Hud(
            # 自动时把依据（lux）跟在数字后面：同样是 72%，"屋里 318lx"和
            # "屋里 20lx" 是两回事，后者读的人会知道该去看看传感器。
            top=E.raw(
                "({}) == 0 && ({}) == 0 "
                "? concat({}, '% · ', {}, 'lx') "
                ": concat({}, '%')".format(mode, E.var(V_NIGHT), pct, E.var(V_LUX), pct)),
            big=E.raw(
                "({}) == 0 ? '自动' : (({}) == 1 ? '手动' : '关屏')".format(mode, mode)),
            bottom=E.raw(
                "({}) == 2 ? '按一下唤醒' "
                ": (({}) == 1 ? '按一下关屏' : '按一下手动')".format(mode, mode)),
            # 三档都是两个汉字，同一个字号，换挡时不跳。
            fit="关屏",
            tone="fg",
        )

    def _hud_zone(self, scene_id: str) -> Hud:
        """K4 条屏：大字写**当前在哪一区**，第一行是第几区，第三行是邻接。

        大字只写场景名（`NET` 三个字符）：改了名要一起改的只有这里。
        邻接放第三行而不是第一行，是因为第一行要和右上角的灯挤在一行，
        两样东西挤一行会互相压字。
        """
        ids = self.scene_order
        n = len(ids) + 1                      # 4 个场景 + HOME
        if scene_id == HOME_SCENE:
            idx, name = n, "HOME"
            prev, nxt = ids[-1], ids[0]
            from .i18n import t as _t
            top = _t("第 %d / %d 区") % (idx, n)
        elif scene_id == SETTINGS_ID:
            # 设置页不在换区环路：条屏写 SETTINGS，邻接是 HOME / 首场景
            return Hud(top="设置", big="SETTINGS", fit="SETTINGS",
                       bottom="按 K4 回 HOME", tone="fg")
        else:
            idx = ids.index(scene_id) + 1
            name = self.scenes[scene_id].name
            prev = ids[(idx - 2) % len(ids)]
            nxt = ids[idx % len(ids)]
            from .i18n import t as _t
            top = _t("第 %d / %d 区") % (idx, n)
        prev_name = self.scenes[prev].name
        next_name = self.scenes[nxt].name
        if prev_name == next_name:            # 只有两个场景时两边同名
            next_name = ""
        return Hud(top=top, big=name, fit=name,
                   bottom=adjacent(prev_name, next_name), tone="fg")

    # --- 整页骨架 -----------------------------------------------------

    def frame(self, screen, controls: dict[str, Control], scene_id: str,
              actions: Sequence = ()) -> None:
        """给一页铺 4 条条屏 + 4 个旋钮。场景和首页共用这一套。

        顺序是「先旋钮、后条屏」，且 K3 两颗都在共享区：条屏的按下动作直接
        抄它正下方那颗旋钮的（条屏 176×124，是旋钮面积的三倍，拇指最先
        落在屏上）。多一条动作入口，不引入新语义。
        """
        knobs: dict[int, Control | None] = {}
        for k in range(4):
            row, col = self.device.knobs.place(k)
            if k == 2:
                # K3 一页一份（v35）。**它原来是全站唯一的一份**（亮度与页
                # 无关），代价是它再也不会重画：Companion 只给"这一页的
                # 控件"推变量变化，一份控件被五页共用时，谁都以为别人在管。
                # 实测（2026-11-12）：同一段表达式 `$(custom:net_down)` 放在
                # 格子里每 5 秒跟着变，放在共享的条屏上永远停在部署那一刻。
                c = self._knob_bri(self.cid(scene_id, "k3"))
            else:
                c = self.knob(scene_id, k, actions)
            controls[c.id] = c
            knobs[k] = c
            screen.put(row, col, c.id)

        for k in range(4):
            row, col = self.device.huds.place(k)
            cid = self.cid(scene_id, "h%d" % (k + 1))  # noqa: UP031
            hud = self._hud_bri() if k == 2 else self.hud(scene_id, k, actions)
            c = Control(cid, hud.render(self.theme),
                        notes="HUD%d · %s" % (k + 1, hud.fit or hud.top),  # noqa: UP031
                        reskin=hud.render)
            knobs_k = knobs.get(k)
            if knobs_k is not None:
                # v57：K1 的旋钮按下去只记时刻（长短按要等松手），条屏
                # 不能跟着变哑——它在 Companion 里是另一个控件，硬件上
                # 也没有保证会给它 `up`。所以条屏按自己的 `hud_down`，
                # 没有就沿用旋钮的（其余三颗都是这种）。
                c.on_down = knobs_k.hud_down or knobs_k.on_down
            controls[cid] = c
            screen.put(row, col, cid)

    # --- 共享控件 -----------------------------------------------------

    def shared_controls(self) -> dict[str, Control]:
        """全站共用的控件：**没有**（v35）。

        v13–v34 这里返回 K3 亮度 + 它的条屏，理由是"亮度与页无关，只该有
        一份"。**这个理由在渲染上是错的**：Companion 只在"这一页"的控件
        上推变量变化，一份控件挂在五页上，就变成五份都以为别人在管——
        转 K3 亮度真的变了、`ui_bri` 真的变了，条屏却永远停在部署那一刻
        （2026-11-12 实测，见 `frame()` 里的注释）。

        现在 K3 和它的条屏一页一份。代价是控件数从 82 涨到 90（五页 ×
        两颗），换来的是它们像格子一样会跟着变量走。
        """
        return {}
