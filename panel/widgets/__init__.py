"""widgets —— 公共组件库：格子、条屏、旋钮。

`compass.py` 还在仓库里（目录页那套高亮格），但 v13 之后没人引用了：
一个场景一页，就没有"摊开这一层"的目录页。留着不删是因为里面那段
"高亮不能靠底色"的实测记录还有参考价值；`__init__` 不再导出它，
避免下一个人以为它能用。
"""
from .cell import ActionCell, Cell, StatusCell, bar_text
from .hud import Hud, adjacent
from .knob import Knob

__all__ = ["Cell", "StatusCell", "ActionCell", "bar_text",
           "Hud", "adjacent", "Knob"]
