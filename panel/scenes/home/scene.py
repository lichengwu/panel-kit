"""HOME —— 面板的根页面。不是场景，没有子页，只有一页。

它回答三个问题，按顺序：
    1. 现在有没有事？          → 第 1 格（哨兵）
    2. 有事在哪？              → 第 2–6 格（五个领域）
    3. 我能不能顺手做点什么？   → 第 7–9 格（三个高频动作）
    4. 换个颜色                → 第 10 格（主题）

为什么动作从四个变成三个（v37，加 NAS 那轮）
------------------------------------------
领域格是"有事在哪"，NAS 也是一家，所以它必须上首页——一条要先翻到第 5 页
才能看到的阵列告警，等于没有告警。代价是动作位从 4 个压到 3 个
（`n_act = 10 - 1 - len(order) - 1`），尾部那一颗高频动作被截掉。这是有意
的：四个动作里少一个，人最多多按一次；而少一个领域，那一家的告警就永远
上不了首页。

为什么值得单独做一页
--------------------
改版前，设备开机停在 NET 总览。那等于默认"用户此刻最关心网络"——
而真实的一天里，多数时候是睡前想关灯、出门想确认门锁、偶尔才看带宽。
更糟的是"哪儿出事了"这个信息，散落在三个场景各自的第 1 页里：
PVE 的一台节点掉线，只有在翻到 PVE 时才知道。**一个要先找才能看到的告警，
等于没有告警。**

为什么这一页也吃状态指纹（v17）
----------------------------
哨兵和四个领域格的颜色由"谁家有事"决定，而颜色只能靠换 id 重画。
所以首页的指纹是**四个源合起来**算的（`status.fingerprint(HOME_SRC)`）：
任何一家从正常变成警告，首页整页重建一次，哨兵那一格当场变色。
代价是这一页比别的页更容易重建（四个源，任何一个有动静都算），
但首页本来就是"最先要被刷新"的那一页——它答的是"现在"。

哨兵为什么不"点了直接跳过去"
--------------------------
Companion 的动作没有条件分支：一个按下只能是一串固定动作，"哪一项异常
就跳到哪一页"这件事在表达式里算不出来。所以哨兵只负责**说出来**，
跳转交给下面四个领域格。这不是省略——四个格子的状态字本身就是同一份
判断，用户看一眼就知道该点哪个。

K1/K2 从哪来
------------
`Scene.knob_actions()`：HA 把自己那两颗键的定义借给首页（回家 / 睡觉）。
首页**一行动作都不写**，写动作的人仍然只有 HA 一家。这是"首页只是摆位置"
那条边界的第二半——第一半是 `quick_actions()`。

为什么不做成"十格全填满"
------------------------
不塞采样时间、不塞统计口径、不塞"规则数 312 条"——那些数字看起来让页面
很充实，但它们不改变任何一个决定。首页的稀缺资源是注意力，不是格子。
"""
from __future__ import annotations

from typing import Dict, List

from panel.core import expr as E
from panel.core import status as status_mod
from panel.core.actions import Acts
from panel.core.context import HOME_SCENE
from panel.core.control import Control, Screen
from panel.core.scene import Scene
from panel.core.theme import counterpart
from panel.widgets import spec
from panel.widgets.cell import Cell        # 只用于类型注解，形状一律走 spec


# ----------------------------------------------------------------------
# 格子内容
# ----------------------------------------------------------------------

def _field(sys_id: str, path: str) -> E.Expr:
    """从某个系统的原始 JSON 里取一个字段。缺了给空串，不抛错。"""
    return E.fallback(
        E.join(E.jsonpath(E.var(sys_id + "_raw"), "$." + path), ""), "")


#: 场景 id → 场景对象。build_home() 装配时填——HOME 不 import 具体场景，
#: 判据从场景自己的 home_status_expr() 钩子拿（v65 去场景化）。
_SCENE_BY_ID = {}


def _sys_status(sys_id: str) -> E.Expr:
    """一个系统"现在通不通"，取**实际在刷新的那一路**。

    四个系统不是一个写法，因为上游不是一个形状 —— 这里写错不会报错，
    只会让首页永远说同一句话，所以把来源钉在注释里：

        net   `net_status` 变量，值域 OK / STALE / OFFLINE（有"陈旧"这一档）
        pve   `pve_raw.status` 字段，值域 OK / DEGRADED / OFFLINE
              —— **没有 `pve_status` 这个变量**，第一版写的就是它
        ha    `ha_raw.status` 字段，只写"离线"，在线时干脆不写
        mac   `mac_raw.ok` 字段，'1' / '0'

    第一版三行都写成 `*_status`，看着对称，实测 PVE 那一路永远读到空串：
    表达式对空串求值不报错，"空 != 'OK'" 恒真 —— 首页永远挂着一项异常，
    而 PVE 其实是好的。这就是"没验证过的对称"的代价。
    """
    hook = getattr(_SCENE_BY_ID.get(sys_id), "home_status_expr", None)
    if hook:
        got = hook()
        if got:
            return got[0]
    return _field(sys_id, "status")


def _bad_cond(sys_id: str) -> str:
    """这个系统"算不算一项异常"的布尔表达式（字符串，拼给人看的）。

    HA 的 status 只有"离线"一个值，所以判据是 `== 离线`；
    MAC 是 `ok != '1'`；NET / PVE 是 `!= OK`（STALE、DEGRADED 都算"有事要说"）。
    """
    hook = getattr(_SCENE_BY_ID.get(sys_id), "home_status_expr", None)
    if hook:
        got = hook()
        if got:
            return got[1] % got[0]
    return "((%s) != 'OK')" % _sys_status(sys_id)


def sentinel(scenes: dict[str, Scene], tint: str = "") -> Cell:
    """第 1 格：现在有没有事。

    判据只取**连通性**，不取"灯亮着""门开着"这类状态：状态是事实，
    异常是判断。把"客厅窗开着"算成异常，首页就会长期挂着一项告警，
    人一周之后就不看它了。

    这一格在真机第一轮就出过错，两处，都记在这里：
      1. PVE 的判据读了一个**不存在**的变量 `pve_status`。表达式对空串求值
         不报错，于是"空 != OK"恒真——首页永远挂着一项异常，而 PVE 其实是好的。
      2. `which` 的三元写反了（`cond ? '' : '名字'`），于是"1 项异常"下面
         列的是**正常**的那几个系统，自相矛盾。方向已改正。

    **打印机（`bambu`）故意不在这里数**：它没有 `bambu_status` 这个变量
    （判据会去读一个不存在的名字，正是上面第 1 条那个坑），而且它的"告警"
    是一条从 11-08 挂到现在没消的 AMS HMS——把它算进哨兵，首页会连着黄
    几个月，然后所有人学会无视那层黄色。打印机是"我的活儿干到哪了"，
    不是"我家出事了"。
    """
    # 遍历场景自己的钩子（v66 通用化）：谁进哨兵、叫什么，场景自己说。
    # HOME 不再认识任何具体场景 id——加/改场景不用动这里。
    parts = [(sid, sc) for sid, sc in scenes.items()
             if getattr(sc, "in_sentinel", lambda: True)()]
    if not parts:
        return spec.reading("现在", "无事")
    cnt = " + ".join("(%s ? 1 : 0)" % _bad_cond(sid) for sid, _ in parts)
    which = ", ".join("(%s) ? '%s ' : ''" % (_bad_cond(sid), sc.home_label())
                      for sid, sc in parts)
    return spec.reading(
        "现在",
        E.raw("(%s) <= 0 ? '无事' : concat(%s, ' 项异常')" % (cnt, cnt)),
        sub=E.raw("concat(%s)" % which),
        tint=tint,
        # 哨兵的口径是"五个源里最严重的那个"，不是某一条指标，
        # 所以这里显式写整源名 `home`（`status.HOME_SRC`）。
        metric="home",
    )


def domain(scenes: dict[str, Scene], sys_id: str, tint: str = "") -> Cell:
    """第 2–5 格：一个领域现在什么样。

    主值是**一句话**，不是一堆数字。首页上"42M"没意义，"正常"才有意义；
    想知道 42M 的人会点进去，那里有十格数字。

    `tint` 来自构建期的状态快照：这一家有事，整格染一层淡色。这是 v17 之后
    首页唯一能"不读字就看出哪家不对"的办法——因为颜色不能运行期改，
    只能靠换 id 重建（指纹一变，这一页的 id 全变）。
    """
    sc = scenes.get(sys_id)
    if sc is None:
        return spec.reading(sys_id.upper(), "—", sub="未注册")
    # BAMBU 没有登记任何 `Metric`（"在打 / 空闲"不是好坏），所以它那格
    # 不带染色口径——带了也永远算不出档位，只会在染色器日志里刷"跳过"。
    metric = sys_id if status_mod.has_source(sys_id) else ""
    return spec.reading(sc.home_label(), sc.home_value(), sub=sc.home_sub(),
                        tint=tint, metric=metric)


# ----------------------------------------------------------------------
# 装配
# ----------------------------------------------------------------------

def build_home(ctx, scenes: List) -> tuple:
    _SCENE_BY_ID.update({sc.id: sc for sc in scenes})
    """生成首页。返回 `(Screen, controls)`，由 build 装进面板。"""
    page = ctx.book.home_page
    screen = Screen(page=page, name="HOME")
    controls: Dict[str, Control] = {}
    by_id = {s.id: s for s in scenes}
    # 注册顺序 = 首页领域格顺序（v66：不再硬编码 id 列表）
    order = [sc.id for sc in scenes]

    def put(row, col, cid, control=None):
        if control is not None:
            controls[cid] = control
        screen.put(row, col, cid)

    # --- 第 1 格：哨兵 -------------------------------------------------
    row, col = ctx.device.keys.place(0)
    cid = ctx.cid(HOME_SCENE, "c0")
    cell = sentinel(by_id, ctx.src_tint(HOME_SCENE))
    put(row, col, cid, Control(cid, cell.render(ctx.theme), notes="哨兵",
                               reskin=cell.render))

    # --- 第 2–5 格：领域入口 -------------------------------------------
    for idx, sid in enumerate(order):
        row, col = ctx.device.keys.place(idx + 1)
        cid = ctx.cid(HOME_SCENE, "c%d" % (idx + 1))
        cell = domain(by_id, sid, ctx.src_tint(sid))
        c = Control(cid, cell.render(ctx.theme), notes="领域 %s" % sid,
                    reskin=cell.render)
        c.down(Acts().set_page(ctx.book.page(sid, 0)))
        put(row, col, cid, c)

    # --- 中间几格：高频动作 -------------------------------------------
    #
    # 动作从各场景"借"来（见 Scene.quick_actions）。首页不 import HA 的
    # 模块：写动作的人仍然只有 HA 一家，这里只是摆位置。
    # 10 格 − 1 哨兵 − 领域数 − 1 设置 = 动作位（五家时是 3 个）。
    actions = []
    for sid in order:
        actions.extend(by_id[sid].quick_actions())
    n_act = max(0, 10 - 1 - len(order) - 1)
    actions = actions[:n_act]
    for idx, (name, acts, hint) in enumerate(actions):
        row, col = ctx.device.keys.place(1 + len(order) + idx)
        cid = ctx.cid(HOME_SCENE, "a%d" % idx)
        cell = spec.action("执行", name, sub=hint)
        c = Control(cid, cell.render(ctx.theme), notes="动作 %s" % name,
                    reskin=cell.render)
        c.down(acts)
        put(row, col, cid, c)

    # --- 空格补占位（v67）---------------------------------------------
    # 场景少时（如只装 2 个），领域+动作填不满 10 格。LCD 上空格是黑的，
    # 看着像"这格坏了"。补 dim 占位格写"未启用"——诚实告诉用户这里可以
    # 加场景（SCENES 注册一行），不是故障。
    used = 1 + len(order) + len(actions)   # 哨兵+领域+动作（设置固定在最后一格）
    total = ctx.device.keys.count
    for idx in range(used, total - 1):
        row, col = ctx.device.keys.place(idx)
        cid = ctx.cid(HOME_SCENE, "e%d" % idx)
        cell = spec.reading("空位", "未启用", sub="加场景见 CONTRIBUTING")
        cell.dim = True
        put(row, col, cid, Control(cid, cell.render(ctx.theme),
                                   notes="占位（可加场景）", reskin=cell.render))

    # --- 最后一格：设置 -----------------------------------------------
    nxt = counterpart(ctx.theme)
    row, col = ctx.device.keys.place(ctx.device.keys.count - 1)
    cid = ctx.cid(HOME_SCENE, "s0")
    from panel.core.i18n import t as _t
    cell = spec.action("设置", _t("主题"), sub=_t("%s → %s") % (_t(ctx.theme.name), _t(nxt.name)))
    c = Control(cid, cell.render(ctx.theme), notes="换配色（要重启）",
                reskin=cell.render)
    c.down(ctx.theme_switch())
    put(row, col, cid, c)

    # --- 旋钮 + 条屏 ----------------------------------------------------
    # 首页的两颗键从 HA 借；借不到就由框架画成"无操作"，不静默留白。
    knob_src = next((sc for sc in scenes if getattr(sc, "home_knobs", lambda: False)()), None)
    actions = tuple(knob_src.knob_actions()) if knob_src else ()
    ctx.frame(screen, controls, HOME_SCENE, actions)
    return screen, controls
