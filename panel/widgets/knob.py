"""旋钮本体：N4 上那 4 个能转能按的坨子。

它没有自己的屏（屏是上面一格的 HUD 条），所以在物理设备上"长什么样"
并不重要——但**控件本身必须存在**，因为动作槽挂在控件上，不挂在旋钮上。

这里的图层只做一件事：让它在 Companion 的模拟器和 Web 面板里能被找到、
能被点。省掉它反而更难调试——你会看到四条 HUD 都不知道自己在为谁工作。

配色刻意压到最暗：真机上它不该存在感太强，抢走内容页的注意力。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..core.i18n import t as _t
from ..core.layers import Style
from ..core.theme import Theme


@dataclass
class Knob:
    """一个旋钮的动作载体。

    `active=False` 用来表示"这个旋钮在当前页不参与"——画成几乎看不见的
    一条细线。看得见的空位比看不见的空位诚实：你会知道那儿有个键，
    只是这页不用它。
    """

    label: str           # "K1"
    hint: str = ""       # "亮度"
    tone: str = "fg3"
    active: bool = True

    def render(self, t: Theme) -> Style:
        if isinstance(self.hint, str):
            self.hint = _t(self.hint)
        st = Style()
        st.box(t.color("bg"), radius=8, opacity=100 if self.active else 40, id="bg")
        if not self.active:
            # 不参与的一格只留一条 2px 横线，位置可辨、存在感为零。
            st.box(t.color("border"), x=30, y=49, w=40, h=2, radius=1, name="Dash")
            return st
        st.text(self.label, color=t.color(self.tone),
                y=18, h=40, w=100, size=30, weight="bold", id="label")
        if self.hint:
            st.text(self.hint, color=t.color("fg3"),
                    y=58, h=26, w=100, size=15, weight="medium", id="hint")
        return st
