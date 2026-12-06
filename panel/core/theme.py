"""主题：颜色只从这里出，别处不许写十六进制。

三条规矩，都是为了后面能少干活
------------------------------
1. **颜色不落在控件里，落在 token 里。** 控件写 `t.color("acc")`，不写 `#b57cff`。
   这样加一套配色是加一个 Theme，不是改两百个控件。

2. **语义色锁色相。** 绿=正常、黄=注意、红=故障，这三支在所有主题下色相不变，
   只调明度与饱和度。换皮肤不能把"故障"换成一个温和的颜色——那是换掉了红绿灯，
   不是换皮肤。唯一允许的例外是纸白主题，浅底上必须压暗，否则读不出来。

3. **一个颜色只说一件事。**

        紫 acc   = 界面（选中、当前、可点），**不用来表示数据**
        青 rx    = 进（下行、数据在进来），冷色
        橙 tx    = 出（上行、数据在出去），暖色
        绿/黄/红 = 阈值（ok / warn / err）

   收发这对冷/暖不是随手挑的：方向感与色温一致（进=冷、出=暖），色盲用户
   也能靠明度差分开（青偏亮、橙偏暗）。

Companion 的颜色是 32 位整数 0xRRGGBB（不是 CSS 字符串，也不带 alpha），
所以这里统一做 `hex -> int`，避免上层每处都在猜格式。

v15 换色（2026-11-09）：不是"调几个 hex"，是三处结构问题
-------------------------------------------------------
1. `tx` 的注释历来说"橙"，值却是粉 `#e0739c`。粉和 `acc` 紫（`#a371f7`）
   落在同一个明度带，混在一起就不分——这是画面看着"素"的直接来源之一。
   现在改回真橙 `#ff9440`，是全篇唯一动了色相的地方。
2. 语义三色原来偏灰（`#3fb950` / `#d29922` / `#f85149`），是 GitHub Dark
   那套"礼貌色"。现在锁色相（绿 145° / 黄 45° / 红 350°）提纯：
   `#29e57a` / `#ffc229` / `#ff4767`。
3. `fg3` 的定义是"极弱文字：占位、空态"，但副行（9.5px 的「负载 11.2」
   「余 74.8G」）用的是它。实测对比度只有 2.7–3.2，暗光下看不清。
   现在一律抬到 4.6 以上，语义也跟着改成"副行 / 单位"。

新增 `track` token：段式字符条那条"没点亮"的底。原来借 `fg3` + 35% 不透明度，
fg3 提亮之后那条底会跟着变亮、把填充段淹掉，所以给它单独一支。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, Optional


def rgb(value: str) -> int:
    """`#b57cff` -> 11894783。接受 3 位简写。"""
    s = value.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        raise ValueError(f"颜色要 6 位十六进制，收到 {value!r}")
    return int(s, 16)


def mix(a: int, b: int, t: float) -> int:
    """两色按 `t` 混合（0 = 全取 a，1 = 全取 b），逐通道线性。

    为什么要一个混合函数，而不是再加两个 token：**"开着"的底色不是一套
    独立的配色，是该主题底色往 acc 走一步**。写死一个 hex 等于给十套主题
    各配一次色，还必然有两套配歪；算法只有一条，换主题自动跟着走。
    """
    t = max(0.0, min(1.0, float(t)))
    out = 0
    for shift in (16, 8, 0):
        ca, cb = (a >> shift) & 0xFF, (b >> shift) & 0xFF
        out |= int(round(ca + (cb - ca) * t)) << shift
    return out


@dataclass(frozen=True)
class Theme:
    """一套配色。token 名固定，值随主题变。"""

    id: str
    name: str
    when: str                      # 什么时候用它——不是审美描述，是使用场合
    tokens: Dict[str, str]
    dark: bool = True
    #: 动作格（能按的）是否用 `acc_bg` 铺底，而不是和数据格同一块 `bg`。
    #:
    #: 默认关闭：动作卡本来靠左上那道 3px 短条区别于数字卡（见 cells 的分工
    #: "形状说类别"），铺底是**第二个**通道，两个一起上属于重复表达。
    #: 开着更"有设计感"，也更吵——所以它是主题的属性，不是全局的。
    lit_actions: bool = False

    def color(self, token: str) -> int:
        """取 token 的整数值。token 不存在就抛错，不做兜底。

        兜底会让一个拼错的 token 静默变成一个黑色块，排查要翻半天真机截图。
        """
        try:
            return rgb(self.tokens[token])
        except KeyError:
            raise KeyError(
                f"主题 {self.id} 没有 token {token!r}，可用：{', '.join(sorted(self.tokens))}"
            ) from None

    # --- 开关的两档底色（v55）--------------------------------------------
    def face_off(self) -> int:
        """动作格**关着**时的底色。

        `lit_actions` 的主题（蓝图·点亮）用 `acc_bg`：按键区整体浮起来，
        离远了也认得出"这块能按"。其余主题和普通格子同底——动作卡的
        身份由左上那道短条说，不占底色这一通道。
        """
        return self.color("acc_bg") if self.lit_actions else self.color("bg")

    def face_on(self) -> int:
        """**开着**时的底色：关态底色再往 `acc` 走 35%。

        为什么不是写死的"亮蓝"：十套主题的底色明度差得很远（#151823 冷灰 /
        #f7f5f1 纸白），同一个 hex 在深色底上是"点亮"，在纸白上是一块脏印子。
        往 acc 走一步这件事跟主题无关，配色自动成立。

        35% 是试出来的直径：低于 25% 和 `acc_bg`（点亮主题的关态）分不开，
        高于 45% 会盖掉左上那道 acc 短条——而短条说的是"能按"，不该被
        "开着"淹没。
        """
        return mix(self.face_off(), self.color("acc"), 0.35)

    def __getitem__(self, token: str) -> int:
        return self.color(token)


#: 所有主题都必须提供的 token。缺一个就在 import 时报错，而不是上屏才发现。
REQUIRED_TOKENS = (
    "bg",      # 按键/格子底色
    "bg2",     # HUD 条屏底色，比 bg 略深一档，用来分开两代表面
    "fg",      # 主文字：数值、标题
    "fg2",     # 次要文字：单位、说明
    "fg3",     # 副行 / 极弱文字。**对比度必须 ≥ 4.5**，它还放真信息
    "acc",     # 强调：选中、当前、高亮框
    "acc_bg",  # 强调色的低饱和填充，用于选中格的背景
    "rx",      # 进（下行）—— 冷色
    "tx",      # 出（上行）—— 暖色
    "ok",      # 正常
    "warn",    # 注意
    "err",     # 故障
    "border",  # 分隔线、细边框
    "track",   # 段式字符条的未点亮段
)


NEON = Theme(
    id="neon",
    name="霓虹",
    when="默认。延续原来的夜紫观感，只是把值提纯——肌肉记忆不用重建",
    tokens={
        "bg": "#151823", "bg2": "#0e1118",
        "fg": "#eef0f9", "fg2": "#9199b4", "fg3": "#78829f",
        "acc": "#b57cff", "acc_bg": "#2c2350",
        "rx": "#1fdcf0", "tx": "#ff9440",
        "ok": "#29e57a", "warn": "#ffc229", "err": "#ff4767",
        "border": "#262b3a", "track": "#232838",
    },
)

SIGNAL = Theme(
    id="signal",
    name="信号",
    when="NOC 大屏风。底最深、色最纯；界面色换蓝，把整支紫让给数据",
    tokens={
        "bg": "#0f1219", "bg2": "#080b10",
        "fg": "#f1f4fa", "fg2": "#8794ab", "fg3": "#717f9b",
        "acc": "#4d9fff", "acc_bg": "#12304f",
        "rx": "#00e0ff", "tx": "#ff8a2b",
        "ok": "#00e67a", "warn": "#ffd000", "err": "#ff2d55",
        "border": "#1e2634", "track": "#1c2331",
    },
)

CYBER = Theme(
    id="cyber",
    name="赛博",
    when="最跳的一套。紫青洋红，晚上想有存在感的时候用，久看易累",
    tokens={
        "bg": "#161028", "bg2": "#0d0918",
        "fg": "#f4eefe", "fg2": "#9a8fc0", "fg3": "#8379a5",
        "acc": "#c76bff", "acc_bg": "#34174f",
        "rx": "#00f2c3", "tx": "#ff4fa3",
        "ok": "#3dffa0", "warn": "#ffe03d", "err": "#ff3b6b",
        "border": "#2a1f45", "track": "#251a3d",
    },
)

EMBER = Theme(
    id="ember",
    name="余烬",
    when="暖底暖字，夜里最不刺眼。绿色在暖底上会被压一点，好在绿只表示正常",
    tokens={
        "bg": "#1c1410", "bg2": "#130d09",
        "fg": "#fbeedd", "fg2": "#b39a7d", "fg3": "#957c5f",
        "acc": "#ffb03a", "acc_bg": "#3d2814",
        "rx": "#22e0e0", "tx": "#ff7a45",
        "ok": "#5ce66b", "warn": "#ffcc33", "err": "#ff5566",
        "border": "#33251a", "track": "#2c2018",
    },
)

PAPER = Theme(
    id="paper",
    name="纸白",
    when="白天靠窗。深色板在强光下就是一面黑镜子，所有彩色都得压暗才读得出",
    dark=False,
    tokens={
        "bg": "#f7f5f1", "bg2": "#eeece6",
        "fg": "#23201c", "fg2": "#6b6459", "fg3": "#766e62",
        "acc": "#6b4bd6", "acc_bg": "#e2dcf7",
        "rx": "#0a7186", "tx": "#c2410c",
        "ok": "#12793c", "warn": "#8a5a05", "err": "#c0233a",
        "border": "#d8d3c9", "track": "#ddd7cc",
    },
)

INK = Theme(
    id="ink",
    name="墨朱",
    when="暖黑底 + 纸白字 + 朱红。对比最狠的一套，像纸上的墨与印；夜里偏暖不刺眼",
    tokens={
        "bg": "#16120e", "bg2": "#0b0907",
        "fg": "#f7f1e4", "fg2": "#ab9d88", "fg3": "#91836d",
        "acc": "#f04f28", "acc_bg": "#3a150e",
        "rx": "#2ed6db", "tx": "#ff8c2e",
        "ok": "#45d97c", "warn": "#ffd21f", "err": "#ff3d6b",
        "border": "#2e241b", "track": "#291f17",
    },
)

BLUEPRINT = Theme(
    id="blueprint",
    name="蓝图",
    when="藏蓝底 + 天蓝界面色 + 亮边框。工程图纸/航空仪表那种冷，白天的光线下最立得住",
    tokens={
        "bg": "#10203a", "bg2": "#081426",
        "fg": "#e8f2ff", "fg2": "#93a9c4", "fg3": "#7e94af",
        "acc": "#56a9ff", "acc_bg": "#12395f",
        "rx": "#35e0ff", "tx": "#ff9a3c",
        "ok": "#35e08a", "warn": "#ffcc33", "err": "#ff4d70",
        "border": "#1e3856", "track": "#182c45",
    },
)

JADE = Theme(
    id="jade",
    name="青瓷",
    when="墨绿底 + 青瓷色界面色。最安静的一套，绿底让红黄两个告警色更跳；白天偏暗",
    tokens={
        "bg": "#101e19", "bg2": "#08120f",
        "fg": "#eaf8f1", "fg2": "#8aab9c", "fg3": "#789689",
        "acc": "#2fcfb2", "acc_bg": "#0d3a32",
        "rx": "#6cc4ff", "tx": "#ff9c4a",
        "ok": "#62de72", "warn": "#ffcc33", "err": "#ff4a63",
        "border": "#1c332c", "track": "#172923",
    },
)

FROST = Theme(
    id="frost",
    name="霜白",
    when="冷白底 + 蓝界面色，浅色里更锐利的一套。强光下比纸白的米黄更干净，但更冷",
    dark=False,
    tokens={
        "bg": "#f1f3f7", "bg2": "#e5e8ee",
        "fg": "#15181e", "fg2": "#59616d", "fg3": "#5f6874",
        "acc": "#2563eb", "acc_bg": "#d9e5fb",
        "rx": "#0d7490", "tx": "#b03a12",
        "ok": "#0f7434", "warn": "#7d5304", "err": "#bd1f36",
        "border": "#d2d7df", "track": "#dee2e8",
    },
)

#: 蓝图 + 动作格点亮：同一套配色，只是"能按的格子"整块铺 `acc_bg`。
#:
#: 它不是另一套审美，是**另一个决定**——动作卡原来只有左上那道 3px 短条
#: 表明"这块能按"，离远了看不出来；铺底之后按键区自己会浮起来。代价是
#: 一屏里亮着的块变多，数据格相对退后。
BLUEPRINT_LIT = replace(
    BLUEPRINT, id="blueprint-lit", name="蓝图·点亮",
    when="蓝图配色 + 动作格铺底。按键区一眼看得出，代价是整屏更吵",
    lit_actions=True,
)

#: 主题不参与运行时切换，只由 `panel apply --theme X` 和
#: `scripts/set-theme.sh X` 在构建期决定（原因见 build.py 开头）。
#:
#: 底色明度/色相差得很开（#151823 冷灰 / #10203a 藏蓝 / #16120e 暖黑 /
#: #101e19 墨绿 / #f1f3f7 冷白），换哪一套都有感知——上一版的四套里有两对
#: 只差 2~4 个色阶，按了看不出来。`blueprint-lit` 是同一配色的另一档，
#: 差的是"按键亮不亮"，不是色相。
THEMES = (NEON, SIGNAL, CYBER, EMBER, PAPER, INK, BLUEPRINT, JADE, FROST,
          BLUEPRINT_LIT)
BY_ID = {t.id: t for t in THEMES}
DEFAULT_THEME = NEON


def counterpart(t: "Theme") -> "Theme":
    """屏上那格「主题」按下去要换成哪一套：在**你自己选过的那两套**之间切。

    原来写死 霓虹 ↔ 纸白。2026-11-22 用户定了主题之后这条就不成立了：
    选了「蓝图」，按一下变纸白，再按一下回到**霓虹**——不是他选的那套，
    看着像按键记错了。现在深色槽 / 浅色槽各记一个（见 `core/prefs.py`），
    切回来一定是你上次用过的那一套。

    为什么还是只在两套之间切、不做十套循环：真正需要现切一次的场景只有
    一个——白天靠窗还是夜里。十套里连按四下，有三下看不出区别，那会被
    当成键坏了。
    """
    from . import prefs          # 局部 import：prefs 只存字符串，不反向依赖 theme
    want = prefs.other_side(t.dark)
    if want in BY_ID and BY_ID[want].dark != t.dark:
        return BY_ID[want]
    return PAPER if t.dark else NEON


def theme(id_or_obj=None) -> Theme:
    if isinstance(id_or_obj, Theme):
        return id_or_obj
    if id_or_obj is None:
        return DEFAULT_THEME
    if id_or_obj not in BY_ID:
        raise KeyError(f"未知主题 {id_or_obj!r}，有：{', '.join(BY_ID)}")
    return BY_ID[id_or_obj]


def _check_all_themes() -> None:
    for t in THEMES:
        missing = [k for k in REQUIRED_TOKENS if k not in t.tokens]
        extra = [k for k in t.tokens if k not in REQUIRED_TOKENS]
        if missing:
            raise AssertionError(f"主题 {t.id} 缺 token：{missing}")
        if extra:
            raise AssertionError(f"主题 {t.id} 多出 token：{extra}（不认识的 token 等于没人用）")


_check_all_themes()
