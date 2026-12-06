"""动作回执：一次 `exec` 跑完写回一个变量，条屏读它。

为什么要有这层约定
------------------
面板上四颗旋钮里有两颗是"跑一件事"。跑完之后**屏上必须变**，否则用户会
再按一次（测速跑两遍、备份起两次）。而 Companion 的反馈只在渲染那一刻
求值，颜色和布局变不了；能变的只有**文字内容**。所以回执只能走文字：

    按下 → exec 跑脚本 → 脚本打一行 JSON 到 stdout → 写进 custom 变量
         → 条屏三行文字都是 `jsonpath($(custom:x), "$.字段")` → 下一帧就变

这和 `macstat` → `mac_raw` 是同一条路，只是这里的"数据源"是**一次动作**。

约定（唯一的一份，`scripts/act.py` 负责产出）
--------------------------------------------
    ok      "3" / "1" / "0"  进行中 / 成了 / 败了 —— 条屏右上角那颗灯读它
    msg     一行状态        条屏第一行（"延迟 89 ms" / "3 项待更新"）
    big     大数值（字符串） 条屏第二行（"931 Mbps" / "5.96 GB"）
    ts      "11-09 14:32"  条屏第三行（进行中时是 `⠸ 3s`）

`ok` 三态是 v19 加的：动作一按下就写 `"3"`，后台 worker 干完改 `"1"`/`"0"`。
在这之前屏上只有"跑完"和"没跑过"两种样子，中间那 8–80 秒是一段空白，
看起来和"这键坏了"一样。

为什么格式化和判断都放在脚本里，而不是用表达式在屏上算
--------------------------------------------------
表达式沙箱只有 concat / jsonpath / join / round / toFixed，没有除法、
没有字符串查找、没有条件分支以外的控制流。"6.2e9 字节 / 6.4 秒 = 7.8 Gbps"
这种算法用表达式写不出来，写出来也没法测。放 Python 里，脚本可以单独跑、
单独测，屏上只负责显示一行字符串。

`ok` 以前没有任何地方读它，只留在库里备查（v18 之前）。现在它是灯的
唯一输入：绿 = 成了、红 = 失败了、紫 = 发出去了但结果不归这块屏管。
"""
from __future__ import annotations

from . import expr as E

#: 任务回执变量：`trigger:task-poll` 每秒 `cat` 一次
#: `~/.cache/panel-kit/tasks.json`（见 `scripts/act.py`）。
TASKS_VAR = "tasks_raw"


def fld(var: str, key: str, default="", prefix: str = "") -> E.Expr:
    """从某个回执变量里取一个字段。取不到给 `default`（不抛错）。

    `prefix` 是"这个字段在 JSON 的哪个对象下面"：任务回执是一个变量装多条
    任务（`{"wan": {...}, "lan": {...}}`），条屏只关心自己那条。
    """
    path = "$." + (prefix + "." if prefix else "") + key
    return E.fallback(E.join(E.jsonpath(E.var(var), path), ""), default)


def ok_of(var: str, prefix: str = "") -> E.Expr:
    """`ok` 字段的表达式，刻意**不带兜底**：空串本身是"还没跑过"这个状态。"""
    return fld(var, "ok", "", prefix)


def hud(var: str, *, prefix: str = "", idle_msg: str = "",
        idle_ts: str = "") -> dict:
    """一个回执变量 → 条屏三行 + 灯。直接 `Action(label=..., **feed.hud(...))`。

    `idle_msg` / `idle_ts` 是**没有数据时**的兜底，不是提示语模板：
    条屏的价值在于"现在是什么"，永远写着"按一下开始"的条屏等于没做。
    所以这两个只在变量里真没有字段时出现（开机后、第一次按之前）。

    判据是 `ok` 有没有值，不是 `big` 有没有值——失败也是一次执行，失败时
    该看见 `— 个`；而没跑过的时候大字写的是动作名（`更新`），后面跟一个
    `个` 就成了"更新 个"。
    """
    return {
        "top": fld(var, "msg", idle_msg, prefix),
        "big": fld(var, "big", "", prefix),
        "bottom": fld(var, "ts", idle_ts, prefix),
        "state": ok_of(var, prefix),
    }


def task_hud(name: str, *, idle_msg: str = "", idle_ts: str = "") -> dict:
    """一条**任务**当前长什么样（进行中 / 成 / 败），条屏直接吃。

    `name` 和 `scripts/act.py` 的 `TASK_NAMES` 一一对应。单位不在这里拼——
    进行中的瞬时值、失败时的 `—`、结果，三个数字的单位只有一个地方全都知道，
    那就是写文件的那一端（`scripts/act.py` 的 `Task._fmt`）。这里再拼一次
    就会出现"进行中有单位、结果没单位"这种半截排版。
    """
    return hud(TASKS_VAR, prefix=name, idle_msg=idle_msg, idle_ts=idle_ts)
