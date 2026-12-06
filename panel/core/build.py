"""把若干场景装配成一整块面板。

这里是唯一做"全局"的地方：页号簿、首页、全局变量、公共控件、状态快照。
场景之间不许互相引用——要跳过去就写 `go=("别的场景", 0)`，由
`BuildContext.goto` 翻译成页号。这样两个场景的代码谁都不用 import 谁。

页结构（v17）
=============
五个场景各一页 + HOME 一页 = 5 页，页号连续无缺口。旧版是
`1 + i*9 + sub`（每个场景固定 9 页、中间若干"待建"占位页），
37 页里 13 个空槽从来没人到过，却要为它们生成页面、维护标题、
写两条校验规则去防"跳进空槽"。**连续排让这类 bug 在结构上不可能发生**，
所以 `_fill_gaps()` 一并删掉了。

主题为什么是构建期参数（2026-10-28 第三次定稿，v9 沿用）
----------------------------------------------------
试过三条路，都在这台机器上验过：

  1. 换肤反馈（每个控件挂 variable_value）—— 变量改了，已上屏的格子不重算。
     转 K2 屏幕纹丝不动；换页、翻回来、http 写、API 写，八组对照全灭。
  2. 一套主题 = 一整组页（38 页）—— 能变，但页数控件数各翻一倍，
     以后每加一个场景都要付两份成本。
  3. **主题是构建期参数**（当前方案）—— 屏上只存在一套配色，页数恒定。

换主题 = 改配置 + 让进程重新按库渲染。两条入口，同一条路：

    屏上：HOME 最后一格「主题」→ exec(`set-theme.sh X --no-restart`) + app_restart
          实测 2.0–2.5 秒，窗口不关，不用开终端（两条动作必须包成 sequential 组，
          否则并发跑，重启会先发生、命令一行没跑——见 control.py `_acts()`）
    终端：`./scripts/set-theme.sh paper`，约 10 秒（killall + open）

Companion 只在进程启动时按库里的定义渲染，所以重启是唯一可靠的"重画"；
代价是那两三秒，换来页数和控件数都不随主题数增长。

状态快照（v17 新增）
===================
`assemble(..., status=...)` 传进来的 `Status` 决定**颜色和判词**（见
`core/status.py`）。三种来源由 CLI 决定：`--live` 现场拉、`--status FILE`
读快照、都不给则全当正常（离线预览走这条）。构建本身不联网、不跑命令，
只有 CLI 那一层会。
"""
from __future__ import annotations

import importlib

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from . import status as status_mod
from .context import (BuildContext, V_BRI, V_BRI_AUTO_PCT, V_BRI_MODE,
                      V_LUX, V_NIGHT)
from .control import Control, Screen
from .geometry import Device, device as get_device
from .pagebook import HOME_ID, SETTINGS_ID, PageBook
from .scene import Scene, VarDecl
from .theme import Theme, theme as get_theme


def _tr_desc(text):
    """变量描述（Companion UI 可见）en 构建时翻。整串查不到逐词翻。"""
    if not isinstance(text, str) or not text:
        return text
    from .i18n import t as _t, lang as _lang
    if _lang() == "zh":
        return text
    whole = _t(text)
    if whole != text:
        return whole
    import re
    return re.sub(r"[\u4e00-\u9fff]+", lambda m: _t(m.group(0)), text)


@dataclass
class Panel:
    """一整块面板的可部署形态。"""

    book: PageBook
    theme: Theme
    device: Device
    status: status_mod.Status = field(default_factory=status_mod.empty)
    screens: List[Screen] = field(default_factory=list)
    controls: Dict[str, Control] = field(default_factory=dict)
    vars: List[VarDecl] = field(default_factory=list)

    def page_map(self) -> Dict[int, dict]:
        return {s.page: s.to_companion() for s in self.screens}

    def control_map(self) -> Dict[str, dict]:
        return {cid: c.to_companion() for cid, c in self.controls.items()}

    def var_map(self) -> Dict[str, dict]:
        out: Dict[str, dict] = {}
        for i, v in enumerate(self.vars):
            out[v.name] = {
                "description": _tr_desc(v.description),
                "defaultValue": v.default,
                "persistCurrentValue": v.persist,
                "sortOrder": i + 1,
                "collectionId": None,
            }
        return out

    def summary(self) -> str:
        return ("%d 页 / %d 控件 / %d 变量（%s · %s）"
                "　指纹 %s　%s" % (
                    len(self.screens), len(self.controls), len(self.vars),
                    self.device.name, self.theme.name,
                    " ".join("%s:%s" % (s, self.status.fingerprint(s))
                             for s in self.book.scenes + ["home"]),
                    self.status.summary()))


#: 全站基础变量。场景自己的变量追加在后面。
#:
#: v13 只剩亮度：高亮、对象、返回页六个变量随目录页/详情页一起删除。
#: v39 起亮度是**一套**（v13 到 v38 只有一个档位变量，那是"手动调光"时代的
#: 形状）：模式 + 手动档 + 三个自动量。删掉了 `ui_bri_auto`——它从 v13 起
#: 就标着"预留、暂未接"，二值语义也表达不了三态；留着它就会有人误以为
#: 改它有用。真正读它的地方一个都没有，所以删是安全的。
BASE_VARS = [
    VarDecl(V_BRI, "手动亮度档 1-20（每档 5%，14=70%）", "14",
            written_by="builtin"),
    VarDecl(V_BRI_MODE, "亮度模式：0=自动 1=手动 2=关屏", "0",
            written_by="builtin"),
    VarDecl(V_BRI_AUTO_PCT, "自动模式下此刻该开多少（0-100，由 scripts/bright 写）",
            "70", written_by="trigger"),
    VarDecl(V_NIGHT, "夜间标记：1=现在在 0-7 点（自动模式下屏黑）", "0",
            written_by="trigger"),
    VarDecl(V_LUX, "自动亮度用的环境光（面板所在房间的传感器，lx）", "–",
            written_by="trigger"),
]



#: Framework-level pages, in page order. They are not Scenes (no data source,
#: not in the K4 scene ring) but they are pages. Keyed by package name under
#: panel/scenes/; discovered by name so the kernel holds no page-specific import.
FRAMEWORK_PAGES = (HOME_ID, SETTINGS_ID)


def _framework_pages():
    out = []
    for name in FRAMEWORK_PAGES:
        mod = importlib.import_module("panel.scenes.%s.scene" % name)
        out.append((name, getattr(mod, "build_" + name)))
    return out


def assemble(scenes: Sequence[Scene], *, theme=None, device=None,
             page_base: int = 1,
             status: Optional[status_mod.Status] = None,
             home=None) -> Panel:
    """home: optional HOME builder `(ctx, scenes) -> (screen, controls)`.
    Default: the built-in HOME, discovered through FRAMEWORK_PAGES (the kernel
    does not import any specific framework page by name)."""
    if not scenes:
        raise ValueError("至少要有一个场景")
    ids = [s.id for s in scenes]
    if len(set(ids)) != len(ids):
        raise ValueError(f"场景 id 重复：{ids}")

    t = get_theme(theme)
    dev = get_device(device)
    book = PageBook(ids, base=page_base)
    # v65：场景先注册自己的指标/数据源，Status 再按注册表算。
    # 内核不自带任何具体指标——加场景不用动内核。
    status_mod.reset_registry()
    for sc in scenes:
        src = sc.sources()
        status_mod.register(
            sc.metrics(),
            cgi={sc.id: src["cgi"]} if "cgi" in src else None,
            local={sc.id: src["local"]} if "local" in src else None)
    st = status if status is not None else status_mod.empty()
    ctx = BuildContext(book, t, dev, list(scenes), st)

    panel = Panel(book=book, theme=t, device=dev, status=st)
    panel.controls.update(ctx.shared_controls())
    panel.vars.extend(BASE_VARS)

    for scene in scenes:
        if not scene.id or not scene.name:
            raise ValueError(f"场景 {scene!r} 缺 id 或 name")
        out = scene.build(ctx)
        panel.screens.extend(out.screens)
        for cid, c in out.controls.items():
            if cid in panel.controls:
                raise ValueError(f"控件 id 撞车：{cid}")
            panel.controls[cid] = c
        panel.vars.extend(out.vars)


    # Framework pages (HOME, then SETTINGS): appended after the scenes, in the
    # order the package exposes them. Each builder returns (screen, controls).
    for name, builder in _framework_pages():
        if name == HOME_ID and home is not None:
            builder = home
        fw_screen, fw_controls = builder(ctx, list(scenes))
        panel.screens.append(fw_screen)
        for cid, c in fw_controls.items():
            if cid in panel.controls:
                raise ValueError(f"控件 id 撞车：{cid}")
            panel.controls[cid] = c

    panel.screens.sort(key=lambda x: x.page)
    _dedupe_vars(panel)
    return panel


def _dedupe_vars(panel: Panel) -> None:
    seen: Dict[str, VarDecl] = {}
    for v in panel.vars:
        if v.name in seen:
            if seen[v.name].description != v.description:
                raise ValueError(
                    f"变量 {v.name} 被两处以不同说明声明："
                    f"{seen[v.name].description!r} / {v.description!r}"
                )
            continue
        seen[v.name] = v
    panel.vars = list(seen.values())
