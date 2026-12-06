"""scenes —— 每个主子场景一个模块，自带内容，互不 import。

注册顺序 = 页号顺序 = HOME 上四个入口的顺序 = K4 转动的邻接顺序。
加场景只需在这里加一行，其余全自动。

现在的五个场景（v13：一个场景一页）
----------------------------------
    NET    网络：通不通、哪一段不通      10 格 + 测速两颗键
    PVE    虚拟化：集群健康 + 余量        10 格 + 更新 / 备份两颗键
    HA     家居：现在有没有事             10 格 + 回家 / 睡觉两颗键
    MAC    本机：累不累 / 盘满没满 / 桌面灯   10 格 + 桌面灯 / 清理两颗键
    NAS    存储：盘够不够 / 盘坏没坏      10 格 + 体检 / 校验两颗键
    BAMBU  拓竹：两台打印机在打什么       10 格 + 两台舱灯两颗键

五种归属的边界为什么是这样
------------------------
* **NET** 答"网好不好"。CLASH 曾经是独立场景，2026-10-30 并成 NET 的一页——
  它和 NET 回答的是同一个问题（出去以后通不通），只是观测点从主路由换到了
  旁路由。
* **PVE** 不并进 NET：它回答的是另一个问题（这台机器上跑的东西扛得住吗）。
* **HA** 单独一类：它是唯一一个"点了会改变现实"的场景，其余四个看完就完。
* **MAC** 是**面板自己所在的那台机器**。看起来和 PVE 像（都在讲"机器"），
  但不是一类：PVE 看集群余量（还能再起几台），MAC 看这台 Mac 自己有没有卡、
  盘满没满。它的 K1 也是全站唯一一颗"管这台机器旁边那盏灯"的键
  （Skydimo 桌面灯；2026-11-29 之前那颗键是串流开关，同日加上配色档——
  单击开关、双击切「亮度 / 配色」、转调当前档，见 `scripts/lamp.py`）。
* **NAS** 也不并进 PVE：PVE 问"还能再起几台"，NAS 问"**已经存着的东西还
  在不在**"。一个讲算力余量，一个讲数据的余量与完整性，故障时的动作也
  不同（PVE 出事先扩容，NAS 出事先换盘）。它排在 MAC 之后，因为它是这条
  链路的最后一环：Mac 备份到它、PVE 的 dump 存在它上面。
* **BAMBU** 和上面五个都不是一类：它们问"我的系统现在怎么样"，它问
  "**我的活儿干到哪了**"。数据也不来自家里任何一台服务器，而是两台打印机
  自己的局域网 MQTT（`scripts/bambu`）。放最后，因为它不参与基础设施的
  因果链——打印机全断了，别的照转。

HOME 不在这里
-------------
首页（`scenes/home/`）不是场景：它不进 `SCENES`，由 `core/build.py` 单独
装配。把它写成 `Scene` 会逼着它去占一个"数据源"，而它没有自己的数据——
它读的是各场景的 `home_value()`。
"""
from .bambu.scene import BAMBU
from .ha.scene import HA
from .host.scene import HOST
from .nas.scene import NAS
from .net.scene import NET
from .pve.scene import PVE

#: 面板上的场景顺序。改这里会改变页号，但不会改任何场景内部的代码。
SCENES = [NET, PVE, HA, HOST, NAS, BAMBU]

# ----------------------------------------------------------------------
# 本地插件（不入库）
# ----------------------------------------------------------------------
# `local/scenes/` 是 gitignore 的：自己写的场景放那里，不贡献也不上传。
# 每个子目录一个场景包（含 scene.py，导出 SCENE 对象或 <大写ID> 对象）。
# 加载失败只警告不崩——本地插件坏了不该把公开场景一起拖死。
import importlib  # noqa: E402
import os as _os  # noqa: E402
import sys as _sys  # noqa: E402

# 包入口用相对导入：scenes/__init__.py 是 panel 包的一部分，从它的位置
# `panel` 不是一个可解析的绝对名字（仓库无 pyright extraPaths）；各场景
# 子模块用绝对导入是因为它们会被脚本按文件路径单独加载，两者不矛盾。
from ..core.scene import Scene  # noqa: E402

_LOCAL = _os.path.join(_os.path.dirname(_os.path.dirname(
    _os.path.dirname(_os.path.abspath(__file__)))), "local", "scenes")
if _os.path.isdir(_LOCAL):
    _root = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    for _name in sorted(_os.listdir(_LOCAL)):
        _pkg = _os.path.join(_LOCAL, _name)
        if not _os.path.isfile(_os.path.join(_pkg, "scene.py")):
            continue
        try:
            _mod = importlib.import_module(f"local.scenes.{_name}.scene")
            _sc = getattr(_mod, "SCENE", None) or getattr(_mod, _name.upper(), None)
            # Plugin contract: a Scene instance with a valid id. Reject with a
            # clear message instead of failing later inside assemble().
            if _sc is None:
                raise ValueError(f"scene.py does not export SCENE (or {_name.upper()})")
            if not isinstance(_sc, Scene):
                raise TypeError(f"exported object is not a Scene instance: {type(_sc)!r}")
            if not _sc.id or not _sc.id.replace("_", "").isalnum():
                raise ValueError(f"scene id must be alphanumeric/underscore, got {_sc.id!r}")
            if any(s.id == _sc.id for s in SCENES):
                raise ValueError(f"scene id {_sc.id!r} already registered")
            SCENES.append(_sc)
        except Exception as _e:                              # noqa: BLE001
            print(f"本地插件 {_name} 加载失败（跳过）：{_e}", file=_sys.stderr)

__all__ = ["SCENES", "NET", "PVE", "HA", "HOST", "NAS", "BAMBU"]
