"""列表格：把一层的内容摊平，一格一个。

两个地方用它：K4 按下摊开场景、K3 按下摊开子页。两者是同一个组件——
因为对使用者来说它们本来就是同一件事：「把这一层有哪些，摆出来给我挑」。

为什么不复用内容页的格子
------------------------
内容格的语法是「标签 / 数值 / 补充」，列表格的语法是「序号 / 名字 / 补充」。
硬用一套会让两边都不像：列表格要好认，所以名字放大、居中；内容格要好读，
所以数值放大、行位置固定。

高亮怎么做
----------
**不做**。v9 试过"底色 + 文字色跟着 `ui_sel` 变"，用 `variable_value` 反馈实现，
在虚拟面板上一验就露馅：从主机页进目录、再右转一格，条屏已经写 `3/4 出口`，
底色却还停在第 1 格——反馈只在那一格被重画时求值，而变量变化不会触发重画
（框架文档 §5.3 记过同一件事）。屏上于是有两个互相矛盾的答案。

现在的做法是**把"当前"写进 `sub` 行**（`▸ 当前`），由场景生成那句三元表达式。
文字每帧都重算，所以它永远和旋钮一致。代价是少了一块高亮，换来的是
"看到的 = 按下去会去的"。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..core.layers import Style, fs
from ..core.theme import Theme

#: 三段行框。序号是配角，名字才是主角——序号 20px、名字 31px。
#: 上一版序号 44px 比名字还大，扫一排过去先看到的是 "1 2 3"，不是场景名；
#: 名字 31px 是 112 格能稳住的极限（"路由硬件" 4 字会轻缩到 28，仍清楚）。
ICON = (2, 24, fs(20, 24))     # y, h, fontsize
NAME = (26, 48, fs(31, 48))
SUB = (74, 24, fs(13, 24))


@dataclass
class CompassCell:
    """列表里的一格。

    `icon` 用单字符（⌂ ⇄ ▤ ◉ ▦ ⚙ ⚠ ✕ ＋）。不要用 emoji：面板字体是
    `companion-sans`，emoji 会退化成彩色位图或豆腐块，和其余文字不成体系。
    这里 icon 一般放序号（"1" "2"），因为子页本来就有顺序。
    """

    name: str
    icon: str = "."
    sub: str = ""
    current: bool = False      # 编译期就是"当前"（少数固定场景用）
    muted: bool = False        # 辅助格（取消、预留）
    empty: bool = False        # 什么都没有的格子：画成黑，等于不画
    tone: str = "fg"

    def render(self, t: Theme) -> Style:
        st = Style()
        if self.empty:
            # 空位就该是黑的。用"淡化的底色"来当空位是错的：淡化的对象是
            # 设备底色（黑），深色主题下 45% 看着像"没有"，浅色主题下同一句
            # 就变成一块中灰的亮键——纸白主题里五个空位全亮起来，像没做完。
            st.box(0x000000, radius=10, id="bg")
            return st
        if self.current:
            st.box(t.color("acc_bg"), radius=10, id="bg")
        elif self.muted:
            # 辅助格"淡出"同样不能靠 opacity：那是在和黑底混合。
            # 深色主题里 45% 是"暗一档"，浅色主题里就是"灰泥"，
            # 纸白下「取消」的字几乎读不出来。所以浅色主题换 bg2 打满。
            if t.dark:
                st.box(t.color("bg"), radius=10, opacity=45, id="bg")
            else:
                st.box(t.color("bg2"), radius=10, id="bg")
        else:
            st.box(t.color("bg"), radius=10, id="bg")

        iy, ih, isize = ICON
        ny, nh, nsize = NAME
        sy, sh, ssize = SUB

        icon_color = t.color("acc") if self.current else (
            t.color("fg3") if self.muted else t.color("fg2"))
        st.text(self.icon, color=icon_color,
                y=iy, h=ih, w=100, size=isize, weight="bold",
                id="icon", name="Icon")

        name_color = t.color("acc") if self.current else (
            t.color("fg3") if self.muted else t.color(self.tone))
        st.text(self.name, color=name_color,
                y=ny, h=nh, w=100, size=nsize, weight="bold",
                id="name", name="Name")

        if self.sub:
            st.text(self.sub, color=t.color("fg3"),
                    y=sy, h=sh, w=100, size=ssize, weight="medium",
                    id="sub", name="Sub")
        return st
