"""导航矩阵：把每个页面上四个旋钮的去向摊成一张表。

为什么需要它
------------
v9 重构改的就是导航（K4 从"开场景列表"变成"向上一层"、跨场景不再按页号
偏移、目录只列真页面）。这些规则在代码里是分散的：一部分在 `context.py`
的旋钮工厂，一部分在每个场景的 `focus_*`，还有一部分在页号簿的算术里。

人不可能靠读代码确认"从 HA 房间页按 K4 到底去哪"。接真机逐个按一遍
要十几分钟，而且漏掉的恰恰是最少去的那几页。所以这里把运行时会做的事
**静态**算一遍：常数页号直接解出来，表达式原样打印。

它检查不了"那页好不好看"，只回答一件事：**按下去会到哪，那页存不存在。**
后半句是这次重构的第一号 bug（跨场景偏移落进"待建"页），所以表里带一列
页名——占位页的名字一眼就能认出来。
"""
from __future__ import annotations

from typing import Dict, List, Optional  # noqa: UP035

from .build import Panel

#: 旋钮编号 → 四个动作槽。和 `Control.to_companion` 里的键名一致。
SLOTS = (("down", "按下"), ("rotate_left", "左转"), ("rotate_right", "右转"))


def _flatten(acts) -> list[dict]:
    out = []
    for a in acts or []:
        if a.get("definitionId") == "action_group":
            out.extend((a.get("children") or {}).get("default") or [])
        else:
            out.append(a)
    return out


def _describe(act: dict, names: dict[int, str]) -> str:
    """一个动作，用一句人话说清楚。"""
    d = act.get("definitionId")
    opts = act.get("options") or {}

    def pick(key):
        v = opts.get(key) or {}
        return v.get("value") if isinstance(v, dict) else v

    if d == "set_page":
        page = pick("page")
        spec = opts.get("page") or {}
        if isinstance(spec, dict) and spec.get("isExpression"):
            return "→⟨{}⟩".format(page)
        return "→ p{} {}".format(page, names.get(page, "?"))  # pyright: ignore[reportCallIssue,reportArgumentType]
    if d == "custom_variable_set_value":
        return "写 {}".format(pick("name"))
    if d == "set_brightness":
        return "背光"
    if d == "get":
        return "取 {}".format(str(pick("url"))[:28])
    if d == "delay":
        return "等 {}ms".format(pick("delay"))
    if d in ("execute_script", "set_light_on", "set_switch"):
        return "执行 {}".format(d)
    if d == "exec":
        return "跑命令"
    if d == "app_restart":
        return "重启"
    return d or "?"


def matrix(panel: Panel) -> str:
    """整块面板的导航表。一页一行，四列对应四个旋钮。"""
    names = {s.page: s.name for s in panel.screens}
    pages = {s.page: s for s in panel.screens}
    rows = []
    for page in sorted(pages):
        s = pages[page]
        cells = [(row, col, cid) for (row, col), cid in s.slots.items()]
        # 旋钮在 row 3；按列号排，col 0..3 = K1..K4
        knobs = sorted([c for c in cells if c[0] == 3], key=lambda x: x[1])
        row_out = ["p%-3d %-14s" % (page, s.name)]  # noqa: UP031
        for _, col, cid in knobs:
            body = (panel.controls[cid].to_companion()
                    if cid in panel.controls else {})
            sets = ((body.get("steps") or {}).get("0") or {}).get("action_sets") or {}
            bits = []
            for key, _ in SLOTS:
                for a in _flatten(sets.get(key)):
                    bits.append("{}{}".format("" if not bits else "/", _describe(a, names)))
            row_out.append("K%d %s" % (col + 1, "; ".join(bits) or "—"))  # noqa: UP031
        rows.append(" | ".join(row_out))

    head = ("导航矩阵（每页四个旋钮按下/左转/右转的去向）\n"
            "  「→ pN 页名」是常数跳转，「→⟨…⟩」是运行时才算得出来的页号\n")
    return head + "\n".join(rows)
