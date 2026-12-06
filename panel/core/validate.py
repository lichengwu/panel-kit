"""校验：在写进数据库之前，把会"静默出错"的东西挑出来。

为什么值得单独一层
------------------
Companion 对大部分错误的态度是**不理你**：坐标越界丢一个键、变量不存在
就显示默认值、图层 id 重号就改错图层。这些都不会报错，只会在真机上表现为
"某一格没显示"或"某个状态不变色"，然后花半小时翻截图。

所以这里检查的都是"能跑但不对"的情况：

  E1  页号有缺口        跳页会踩空
  E2  页面引用了不存在的控件   那格全黑
  E3  控件没人引用        白生成，且会让 diff 噪音
  E4  表达式里用了没声明的变量  永远显示默认值
  E5  控件图层结构不对    canvas 不在第一层 / 空图层
  E6  每页不是 18 个控件   导航断了（10 格 + 4 条屏 + 4 旋钮）
  E7  控件不是平铺的 button-layered
  E8  反馈的 op 不在白名单
  E9  控件注册键与 id 不一致
  E11 表达式括号不配对
  E12 id 里的状态指纹和当前快照不一致   颜色会停在上一代（v17 新增）
  E13 条屏读的变量没有动作写它   按下去命令在跑，屏幕上一点反应都没有（v17）
  E15 同一格既有图又有注脚   两块字会叠在 84% 处（v31）
  W1  文字放不下          会被压到 8px，看着像这格灰了
  W2  图层超出画布        会被裁掉，不报错
  W3  动作卡没有动作      画成"可以按"但按了没反应（v9 新增）
  W4  页面重名            目录上两格长得一样（v9 新增）
  W5  主值/注脚不是左对齐  一页里两套对齐，横向扫不动（v31 新增）

v13 删掉的两条
--------------
E1 里"页号缺口"的**成因**没了（连续排页），规则本身留着当兜底；
E10「跳转指向占位页」整条删除——占位页这个概念随一场景一页一起消失了。
留着它只会让人以为库里还有"待建页"。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Iterable, List, Set

from . import textfit
from .layers import LINE_BOX
from .build import Panel
from .control import OPS

VAR_REF = re.compile(r"\$\(custom:([A-Za-z0-9_\-]+)\)")

#: Variables created outside the panel (triggers, other scripts). E4 does not
#: require them in panel.vars. Since 2026-12-05 every variable a control reads
#: is declared by its scene (gate E18), so this allowlist is empty: a new
#: undeclared variable must be declared, not exempted. Local plugins with their
#: own trigger can add a prefix here in a fork, but the default is "declare it".
EXTERNAL_PREFIXES: tuple = ()

@dataclass
class Issue:
    level: str      # "error" / "warn"
    code: str
    where: str
    message: str

    def __str__(self) -> str:
        return "[%s] %s %s — %s" % (self.level.upper(), self.code, self.where, self.message)


def _writers_of(body) -> Set[str]:
    """把一份控件 JSON 里所有"写变量"的动作收出来。

    两条路都算写：

        targetVariable           exec / http 的 stdout 落点
        custom_variable_set_value 的 options.name   直接写一个值

    第二种是 v18 补的：HA 的 script 调用什么都不返回，只能按一下之后自己
    写一个时刻（`ha_home_ts`）。第一版 E13 只认 `targetVariable`，于是把
    这两条变量判成"没人写"——校验报的错比 bug 本身还难查。

    递归找而不是按路径取：动作可能挂在 `steps[*].action_sets.down/up`、
    旋钮转动、长按、甚至触发器的另一份结构里，位置不稳定，字段名稳定。
    """
    out: Set[str] = set()

    def walk(node) -> None:
        if isinstance(node, dict):
            tv = node.get("targetVariable")
            if isinstance(tv, dict) and isinstance(tv.get("value"), str):
                out.add(tv["value"])
            if node.get("definitionId") == "custom_variable_set_value":
                nm = (node.get("options") or {}).get("name")
                if isinstance(nm, dict) and isinstance(nm.get("value"), str):
                    out.add(nm["value"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(body)
    return out


def validate(panel: Panel) -> List[Issue]:
    issues: List[Issue] = []
    pages = panel.page_map()
    # control_map 给的就是控件本体（平铺的 button-layered）
    controls = dict(panel.control_map())

    # E7 控件外形：必须是**平铺**的 button-layered
    #
    # 这条来自一次真实的"部署成功但屏幕全黑"：controls 表的 value 存的是控件
    # 本体，多包一层 {id, value} 不会写失败，Companion 只是认不出 type，
    # 于是每格渲染成黑的，日志里也只有一句"没这个控件"。
    for cid, body in controls.items():
        if "value" in body and "type" not in body:
            issues.append(Issue("error", "E7", cid,
                                "控件被包成了 {id, value} 信封，应该是平铺的 button-layered"))
        elif body.get("type") != "button-layered":
            issues.append(Issue("error", "E7", cid,
                                "缺 type=button-layered（现在是 %r）" % body.get("type")))

    # E8 反馈的 op 只能用 Companion 认的那四个
    for cid, body in controls.items():
        for fb in body.get("feedbacks") or []:
            if fb.get("definitionId") != "variable_value":
                continue
            op = (fb.get("options") or {}).get("op") or {}
            val = op.get("value") if isinstance(op, dict) else op
            if val not in OPS:
                issues.append(Issue("error", "E8", cid,
                                    "op=%r 不在白名单 %s 里，这条反馈会整条失效" % (val, list(OPS))))

    # E9 控件 id 与注册键必须一致（错开一位会让翻库的人对不上号）
    for cid, c in panel.controls.items():
        if cid != c.id:
            issues.append(Issue("error", "E9", cid, "注册键与 Control.id(%s) 不一致" % c.id))

    # E1 页号连续
    expect = set(panel.book.page_range)
    missing = sorted(expect - set(pages))
    extra = sorted(set(pages) - expect)
    if missing:
        issues.append(Issue("error", "E1", "pages", "缺页：%s" % missing))
    if extra:
        issues.append(Issue("error", "E1", "pages",
                            "多出页号：%s（区间是 %d–%d）"
                            % (extra, panel.book.base,
                               panel.book.base + panel.book.total_pages - 1)))

    # E2 引用存在
    referenced: Set[str] = set()
    for page, body in pages.items():
        for row, cols in body["controls"].items():
            for col, cid in cols.items():
                referenced.add(cid)
                if cid not in controls:
                    issues.append(Issue("error", "E2", "页 %d (%s,%s)" % (page, row, col),
                                        "引用的控件 %s 不存在" % cid))

    # E3 无孤立控件
    for cid in controls:
        if cid not in referenced:
            issues.append(Issue("warn", "E3", cid, "没有任何页面引用它"))

    # E4 变量声明
    declared = {v.name for v in panel.vars}
    used: dict = {}
    raw = json.dumps(controls, ensure_ascii=False)
    for m in VAR_REF.finditer(raw):
        used.setdefault(m.group(1), 0)
        used[m.group(1)] += 1
    for name, n in sorted(used.items()):
        if name in declared or name.startswith(EXTERNAL_PREFIXES):
            continue
        issues.append(Issue("error", "E4", "变量 %s" % name,
                            "被引用 %d 次，但没有声明（会永远显示默认值）" % n))

    # E13 谁写这个变量
    #
    # v17 每条条屏都是"读一个 JSON 变量、拆四行"，于是每个动作旁边都挂了一条
    # 回执变量。`exec` 只有在动作定义里点名 `targetVariable` 才会把 stdout
    # 写进变量；忘了就是命令照跑、条屏照旧显示默认文案——按下去**屏幕上
    # 一点反应都没有**，和"键坏了"完全一样。这条规则就是替人问那一句：
    # 这条变量到底有没有人写。
    #
    # 用全局集合而不是逐页比对：HOME 会借 HA 的两颗键（同一套动作挂在两页
    # 上），逐页看会把"别的页写、这页读"误判成没人写。
    writers: Set[str] = set()
    for body in controls.values():
        writers |= _writers_of(body)

    decl_by_name = {v.name: v for v in panel.vars}
    for page, body in pages.items():
        ids = [cid for cols in body["controls"].values() for cid in cols.values()]
        raw_page = json.dumps([controls[c] for c in ids if c in controls],
                              ensure_ascii=False)
        for name in sorted({m.group(1) for m in VAR_REF.finditer(raw_page)}):
            decl = decl_by_name.get(name)
            # 没声明的变量 E4 已经报过了，这里不重复
            if decl is None or decl.written_by != "action" or name in writers:
                continue
            issues.append(Issue("error", "E13", "页 %d 变量 %s" % (page, name),
                                "条屏读了它，但面板里没有任何动作写它——"
                                "按下去命令会跑，屏幕上看不出任何变化"))

    # E5 图层结构
    for cid, body in controls.items():
        # 外形不对的（E7 已报）这里跳过：校验要一次报全，不能在第一处就抛异常
        if not isinstance(body.get("style"), dict):
            continue
        layers = body["style"].get("layers") or []
        if not layers:
            issues.append(Issue("error", "E5", cid, "没有任何图层"))
            continue
        if layers[0].get("type") != "canvas":
            issues.append(Issue("error", "E5", cid, "第一层不是 canvas"))
        ids = [l.get("id") for l in layers]
        if len(set(ids)) != len(ids):
            dup = [i for i in set(ids) if ids.count(i) > 1]
            issues.append(Issue("error", "E5", cid, "图层 id 重号：%s" % dup))

    # E6 每页 18 个控件：10 格 + 4 条屏 + 4 旋钮
    #
    # 为什么是**精确** 18 而不是 "≥18"：少一个就是那格空着，多一个就是
    # 两个控件抢同一块区域（Companion 不会报错，只会把其中一个画在另一个
    # 上面）。旧版写的是 `len(flat) < 18`，于是"18 格塞了 20 个"这种错
    # 一路通过校验，上机之后才发现某两个键互相盖住。
    for page, body in pages.items():
        flat = [cid for cols in body["controls"].values() for cid in cols.values()]
        if len(flat) != 18:
            issues.append(Issue("error", "E6", "页 %d" % page,
                                "有 %d 个控件，应该是 18（10 格 + 4 条屏 + 4 旋钮）"
                                % len(flat)))

    # E12 id 里的状态指纹必须等于当前快照
    #
    # 这是 v17 唯一一条"新机制专属"的检查，也是它最值得检查的地方：
    # 指纹错了**不会报错**，只会让那一页的颜色停在上一次 apply 的状态上，
    # 而人看到的是"明明 CPU 已经 95% 了，这格还是白的"。症状和渲染缓存
    # 冻住一模一样，排查方向却完全不同。
    #
    # 会写错的只有两种人：改了 `ctx.cid()` 的调用点，或者手工拼了一个 id。
    for page, body in pages.items():
        for row, cols in body["controls"].items():
            for col, cid in cols.items():
                scene, fp = _split_cid(cid)
                if scene is None:
                    continue
                # settings 页无数据源，指纹恒 static（v68）
                from .pagebook import SETTINGS_ID
                want = "static" if scene == SETTINGS_ID else panel.status.fingerprint(scene)
                if fp != want:
                    issues.append(Issue(
                        "error", "E12", cid,
                        "指纹段 %r 与当前快照 %r 不一致（颜色会停在上一代）"
                        % (fp, want)))

    # W3 动作卡必须真的挂了动作
    #
    # 动作卡的辨识标记是图层 `mark`（见 widgets/cell.py）。画了这条标记却
    # 没挂 down，屏幕上就是"看起来能按、按了没反应"——这比不画标记更伤，
    # 因为它教用户"这块屏不可靠"。
    for cid, body in controls.items():
        if not _has_layer(body, "mark"):
            continue
        sets = ((body.get("steps") or {}).get("0") or {}).get("action_sets") or {}
        if not sets.get("down"):
            issues.append(Issue("warn", "W3", cid, "画成了动作卡，但没有挂按下动作"))

    # W4 页面不能重名：目录页一格一个名字，重名就分不出点哪个
    seen_names = {}
    for s in panel.screens:
        if s.placeholder:
            continue
        if s.name in seen_names:
            issues.append(Issue("warn", "W4", "页 %d" % s.page,
                                "和页 %d 重名（都叫「%s」）"
                                % (seen_names[s.name], s.name)))
        else:
            seen_names[s.name] = s.page

    # E11 表达式括号/引号必须配对
    #
    # Companion 不解析表达式就直接上屏，解析失败时那一格是**空白**，
    # 日志里一句话都没有。详情页那种"8 段三元拼成一条 concat"的表达式
    # 有 2000 多个字符、几十层括号，靠眼睛看不出来少了一个。
    for cid, body in controls.items():
        for src in _expressions(body):
            if not _balanced(src):
                issues.append(Issue("error", "E11", cid,
                                    "表达式括号或引号不配对（%d 字符）：%s…"
                                    % (len(src), src[:60])))

    # E15 第三层只能有一个：图和注脚不能同格
    #
    # 这条来自"一格里能放几样东西"的标准（widgets/spec.py）：标签带、主值、
    # 第三层，第三层是**条 / 波形 / 注脚三选一**。塞两样不会报错，两串字
    # 会叠在 84% 那一带，看起来像字被压扁了。
    for cid, body in controls.items():
        ids = {l.get("id") for l in (body.get("style") or {}).get("layers") or []}
        chart = ids & {"chart", "chart_hi"}
        if chart and "sub" in ids:
            issues.append(Issue("error", "E15", cid,
                                "同时有 %s 和 sub：第三层只能放一样"
                                % "/".join(sorted(chart))))

    # W5 主值和注脚必须左对齐
    #
    # v31 之前 `read` 档居中对齐、`bar`/`spark` 档左对齐，一页里两套——
    # 用户在 MAC 页上第一眼看到的就是"负载那个是居中的，不太一样"。
    # 现在统一左对齐（标签、主值、注脚、图四条左边缘同一根线），这条检查
    # 防的是"以后有人加一格又写成默认值"：`layers.text()` 的默认是 center。
    where = _control_origin(panel)
    for cid, body in controls.items():
        zone = where.get(cid)
        if zone is None or zone.name != "key":
            continue                      # 条屏和旋钮不套格子的标准
        for layer in (body.get("style") or {}).get("layers") or []:
            if layer.get("type") != "text":
                continue
            if layer.get("id") not in ("value", "sub"):
                continue
            if _str(layer.get("halign"), "left") != "left":
                issues.append(Issue("warn", "W5", cid,
                                    "图层 %s 不是左对齐（halign=%s）"
                                    % (layer.get("id"), _str(layer.get("halign")))))

    # W1 文字放不下（按像素算，不按字符数）
    for cid, body in controls.items():
        zone = where.get(cid)          # 和 W5 共用一份"控件 → 区域"
        box_w = zone.width if zone else 112
        box_h = zone.height if zone else 112
        if not box_w or not box_h:
            # 旋钮（row 3）没有屏，画布是 0×0。按 0 宽去算字宽只会得到一堆假警告。
            continue
        for layer in (body.get("style") or {}).get("layers") or []:
            if layer.get("type") != "text":
                continue
            t = layer.get("text") or {}
            if t.get("isExpression"):
                continue
            val = str(t.get("value") or "")
            if not val.strip():
                continue
            size = _num(layer.get("fontsize"))
            if not size:
                # fontsize="auto" 时由引擎自己按框撑开，不存在被压小的问题。
                continue
            w = box_w * (_num(layer.get("width"), 100.0) / 100.0)
            h = box_h * (_num(layer.get("height"), 100.0) / 100.0)
            # fontsize 是"元素高度的百分比"，不是像素。直接拿它当字号去算，
            # 任何文字都"放得下"，这条检查等于没开——真机上却全被压成 5px。
            px_size = size / 100.0 * h / LINE_BOX
            f = textfit.fit(val, box_w=w, box_h=h, size=px_size,
                            weight=_str(layer.get("weight"), "medium"))
            if not f.overflow:
                continue
            msg = f.describe()
            tip = textfit.suggest(val, box_w=w, box_h=h, size=px_size,
                                  weight=_str(layer.get("weight"), "medium"))
            if tip:
                msg += "；" + tip
            issues.append(Issue("warn", "W1", cid, msg))

    # W2 图层超出控件边界（会被静默裁掉，不报错）
    for cid, body in controls.items():
        for layer in (body.get("style") or {}).get("layers") or []:
            if layer.get("type") == "canvas":
                continue
            x, y = _num(layer.get("x"), 0.0), _num(layer.get("y"), 0.0)
            w, h = _num(layer.get("width"), 0.0), _num(layer.get("height"), 0.0)
            if x < -0.5 or y < -0.5 or x + w > 100.5 or y + h > 100.5:
                issues.append(Issue("warn", "W2", cid,
                                    "图层 %s 超出画布：x=%.0f y=%.0f w=%.0f h=%.0f"
                                    % (layer.get("id"), x, y, w, h)))
    return issues


def _split_cid(cid: str):
    """`bank:g.<版本>.<场景>.<指纹>.<槽>` → `(场景, 指纹)`。

    共享控件是 `bank:g.<版本>.shared.<槽>`（四段，没有指纹），返回
    `(None, None)` —— 它们不随状态重建，本来就不该有指纹。
    任何别的形状也返回 `(None, None)`：E2/E9 已经管"id 长得对不对"，
    这里只管指纹，不重复报同一个错。
    """
    parts = cid.split(".")
    if len(parts) != 5 or parts[0] != "bank:g":
        return None, None
    return parts[2], parts[3]


def _has_layer(body: dict, layer_id: str) -> bool:
    """控件里有没有某层（动作卡的辨识标记是 `mark`）。"""
    return any(l.get("id") == layer_id
               for l in (body.get("style") or {}).get("layers") or [])


def _expressions(body: dict):
    """把控件里所有"是表达式"的属性值取出来（文字、数值都算）。"""
    stack = [body.get("style") or {}]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("isExpression") and isinstance(node.get("value"), str):
                yield node["value"]
                continue
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)


def _balanced(src: str) -> bool:
    """括号与单引号是否配对。转义（`\\'`）按两个字符合并处理。"""
    depth = 0
    in_str = False
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == "'":
                in_str = False
        elif c == "'":
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0 and not in_str


def _num(attr, default=None):
    """从 `{isExpression, value}` 里取数字；表达式或取不到就给 default。"""
    if not isinstance(attr, dict):
        return default
    if attr.get("isExpression"):
        return default
    v = attr.get("value")
    if isinstance(v, (int, float)):
        return float(v)
    return default


def _str(attr, default=""):
    if not isinstance(attr, dict):
        return default
    v = attr.get("value")
    return v if isinstance(v, str) else default


def _control_origin(panel: Panel) -> dict:
    """控件 id -> 它所在的区域（键 / 条屏 / 旋钮）。

    同一个控件只在同一种区域里复用，所以取第一次出现的坐标就够。
    """
    out = {}
    for body in panel.page_map().values():
        for row, cols in body["controls"].items():
            for col, cid in cols.items():
                if cid in out:
                    continue
                z = panel.device.zone_at(int(row), int(col))
                if z is not None:
                    out[cid] = z
    return out


def report(issues: Iterable[Issue]) -> str:
    items = list(issues)
    errs = [i for i in items if i.level == "error"]
    warns = [i for i in items if i.level == "warn"]
    if not items:
        return "校验通过：0 错 0 警"
    lines = ["%d 个错误，%d 个警告" % (len(errs), len(warns))]
    for i in errs + warns:
        lines.append("  " + str(i))
    return "\n".join(lines)
