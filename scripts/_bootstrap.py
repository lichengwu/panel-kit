"""运行期脚本的模块加载器——**全仓库只有这一份**。

为什么需要它
------------
`scripts/` 下的采集与动作脚本是 Companion 每秒/每键触发的，它们**故意不**
`import panel.core.X`：那会先执行 `panel/__init__.py`，把 build / geometry /
全部场景拉起来。一个 5 秒跑一次的采集脚本不该背整个框架，也不该因为某个
场景的语法错误连采集一起挂掉。所以它们按**文件路径**加载 `site.py` /
`i18n.py` / `n4http.py`——这条设计意图不变，本模块只是把它收拢。

2026-12 架构 review 之前，9 个脚本各写了一份 `_load_site` / `_load_i18n` /
`_load_http`（共 20 处 `spec_from_*`）。改一次加载逻辑要同步 9 处，漏一处
就是运行期 NameError——安全加固那轮真踩过。现在脚本只写：

    _site = _bootstrap.load_site()
    _t    = _bootstrap.load_i18n().t

三条约束
--------
1. 只 import 标准库；任何面板脚本都能安全加载本文件。
2. 加载结果按模块名缓存进 `sys.modules`，同一进程里多次调用拿到同一个对象
   （测试替换 opener 时才盖得住所有调用方）。
3. 用具体的 `SourceFileLoader` 而不是 `spec.loader`：后者在类型上是基类
   `Loader`，没有 `exec_module`；运行期没差别，但静态检查会报。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from importlib.machinery import SourceFileLoader
from typing import Any

#: 本文件在 `<repo>/scripts/_bootstrap.py`，仓库根是上两级。
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def _load(name: str, relpath: str) -> Any:
    """按文件路径加载一个模块，进程级缓存。

    `name` 是 `sys.modules` 里的键；脚本和测试都靠这个名字找到同一份实例。
    """
    mod = sys.modules.get(name)
    if mod is not None:
        return mod
    path = os.path.join(ROOT, *relpath.split("/"))
    loader = SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    if spec is None:
        raise ImportError(f"cannot create a module spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def load_site() -> Any:
    """`panel/core/site.py`：仓外 `~/.panel-kit/site.json` 的读取器（`.get(dotted)`）。"""
    return _load("panel_kit_site", "panel/core/site.py")


def load_i18n() -> Any:
    """`scripts/i18n.py`：运行期翻译出口（`.t(text)`）。"""
    return _load("pk_i18n", "scripts/i18n.py")


def load_http() -> Any:
    """`scripts/n4http.py`：绕代理的 urllib 封装（`.get` / `.post_var` / `.request`）。"""
    return _load("n4http", "scripts/n4http.py")


def load_spark() -> Any:
    """`panel/core/spark.py`：波形渲染（只 import 标准库，同本文件约束 1）。"""
    return _load("n4spark", "panel/core/spark.py")
