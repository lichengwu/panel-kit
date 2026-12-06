__version__ = "0.2.0"

"""panel —— 把 N4 面板当代码写。

用法见 cli.py；设计取舍见 docs/框架-面板即代码.md。
"""
from .core.build import Panel, assemble
from .core.geometry import N4, EMULATOR, DEVICES
from .core.pagebook import PageBook
from .core.scene import Action, PageSpec, Scene, Slot, VarDecl
from .core.status import Status
from .core.theme import CYBER, EMBER, NEON, PAPER, SIGNAL, THEMES

__all__ = [
    "assemble", "Panel", "Scene", "PageSpec", "Slot", "Action", "VarDecl",
    "PageBook", "Status", "N4", "EMULATOR", "DEVICES",
    "NEON", "SIGNAL", "CYBER", "EMBER", "PAPER", "THEMES",
]
