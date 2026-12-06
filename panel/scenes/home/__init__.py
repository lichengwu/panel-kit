"""HOME —— 首页。不是场景，不进 `SCENES`，由 build 单独装配一页。

首页的控件 id 前缀（`home`）不在这里定义，而是 `core/context.py` 的
`HOME_SCENE`：`ctx.cid()` 和 K4 的换区逻辑都要用它，放在下面这一层会
形成 core → scenes 的反向依赖。
"""
from .scene import build_home

__all__ = ["build_home"]
