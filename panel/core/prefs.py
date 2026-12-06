"""面板的"记住上次的选择"——现在只有一件事：上次用的配色。

为什么需要一个小文件
--------------------
配色是**构建期参数**：`panel apply` 把颜色写进库，Companion 起来照着库画
（运行期改不了，见 build.py 开头）。于是"记住我上次选的配色"这件事没有
别的地方可放——库里的颜色只说明"上一次构建用了什么"，而每次重建都要重新
指定一次：手动 `apply` 会忘、`scripts/panel-repaint.sh` 定时重建更会忘
（它是无参调用，等于每次都掉回默认的霓虹）。

所以留一份**意图**：上次是哪个主题。构建时没人明确指定，就用这份。
库里的颜色是"结果"，这里存的是"选择"。

存在哪
------
`~/.cache/panel-kit/theme.json`，和 `act.py` 的连按计时器、分级的记忆同一个
目录（见 `panel/cli.py` 的 `STATE_DIR`）。没有另起一个 `~/.config`：这里
存的是可以由命令行一句话重建的偏好，丢了退化成霓虹，不值得为它单开一处。
写文件用 `tmp + os.replace`——半截的 JSON 会让下次启动直接抛异常，
而"主题文件坏了"不该让面板起不来。

两个槽位（dark / light）
------------------------
存的不只是 `current`，还有"上次用的深色"和"上次用的浅色"。原因是 HOME
那格「主题」在深/浅之间切：只记 current 的话，从「蓝图」切到「霜白」之后
再切回来，会回到出厂默认的霓虹，而不是你选的那套。两个槽位让那条按键
变成"回到我自己选的那两套之一"。
"""
from __future__ import annotations

import json
import os
from typing import Dict, Optional

from . import site as _site
STATE_DIR = _site.CACHE_DIR
FILE = os.path.join(STATE_DIR, "theme.json")

#: 没有任何记录时的答案。和 `theme.DEFAULT_THEME` / `theme.PAPER` 对齐——
#: 但这里写字符串而不是 import，免得 prefs 和 theme 互相引。
DEFAULTS: Dict[str, Optional[str]] = {"current": None, "dark": "neon", "light": "paper"}


def load() -> Dict[str, Optional[str]]:
    """读偏好。文件不在、是坏的、字段缺——一律返回默认，不抛异常。"""
    out = dict(DEFAULTS)
    try:
        with open(FILE, encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return out
    if isinstance(got, dict):
        for k in out:
            if isinstance(got.get(k), str):
                out[k] = got[k]
    return out


def save(data: Dict[str, Optional[str]]) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, FILE)


def remember(theme_id: str, dark: bool) -> Dict[str, Optional[str]]:
    """记下"这次用的是哪套"。深色进 dark 槽，浅色进 light 槽。"""
    data = load()
    data["current"] = theme_id
    data["dark" if dark else "light"] = theme_id
    save(data)
    return data


def current() -> Optional[str]:
    """上次用的主题 id；从没记过就是 None（让调用方走默认）。"""
    return load()["current"]


def other_side(dark: bool) -> Optional[str]:
    """深色 → 上次用的浅色；浅色 → 上次用的深色。"""
    data = load()
    return data["light"] if dark else data["dark"]
