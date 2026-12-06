"""SETTINGS —— K4 在首页按下进来的设置页（v68）。

为什么单独一页
--------------
Owner 2026-12-05：K4 按下不该直接切语言（误触源），应该"进去挑一项"。
设置页摆语言/主题等全局选项，每格一个动作，按完回 HOME 看效果。

它不是 Scene（不进 SCENES、不参与换区环路、没有数据源）——和 HOME
一样是框架级页面，由 build.py 单独装配。页号 = HOME + 1。

格子布局（10 格）
-----------------
    c0  语言      按一下 zh↔en（后台重建，约 10 秒）
    c1  主题      按一下换配色（和 HOME 设置格同动作）
    c2  返回      按一下回 HOME
    c3–c9 占位    以后加选项（亮度模式/刷新间隔…）
"""
from __future__ import annotations

from panel.core import expr as E
from panel.core import i18n
from panel.core.actions import Acts
from panel.core.context import REPO_ROOT
from panel.core.control import Control, Screen
from panel.core.theme import counterpart
from panel.widgets import spec


def build_settings(ctx, _scenes=None) -> tuple:
    page = ctx.book.settings_page
    screen = Screen(page=page, name="SETTINGS")
    controls = {}

    def put(idx, cell, acts=None, notes=""):
        row, col = ctx.device.keys.place(idx)
        from panel.core.context import ctrl_id
        cid = ctrl_id("settings", "static", "c%d" % idx)
        c = Control(cid, cell.render(ctx.theme), notes=notes, reskin=cell.render)
        if acts is not None:
            c.down(acts)
        controls[cid] = c
        screen.put(row, col, cid)

    # c0 语言：zh↔en。当前语言写在主值，按完后台重建。
    cur = i18n.lang()
    nxt = "en" if cur == "zh" else "zh"
    put(0, spec.action("语言", cur.upper(), sub="按一下切 %s" % nxt.upper()),
        Acts().exec_cmd("./scripts/set-lang.sh %s --detach" % nxt,
                        cwd=REPO_ROOT, timeout_ms=10000),
        notes="语言切换（后台重建）")

    # c1 主题：和 HOME 设置格同动作
    nxt_theme = counterpart(ctx.theme)
    put(1, spec.action(i18n.t("主题"), i18n.t(ctx.theme.name), sub=i18n.t("→ %s") % i18n.t(nxt_theme.name)),
        ctx.theme_switch(), notes="换配色（要重启）")

    # c2 返回
    put(2, spec.action("返回", "HOME", sub="按一下回去"),
        Acts().set_page(ctx.book.home_page), notes="回首页")

    # c3–c9 占位
    for idx in range(3, ctx.device.keys.count):
        cell = spec.reading("空位", "待扩展", sub="")
        cell.dim = True
        put(idx, cell, notes="设置占位")

    # 旋钮/条屏：K4 按 = 回 HOME（和场景页一致），转 = 回 HOME/进首场景
    ctx.frame(screen, controls, "settings", ())
    return screen, controls
