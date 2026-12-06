"""配色的两条硬约束：token 齐全，以及"动作格点亮"只改底色不改结构。

为什么值得单独立一个文件
------------------------
主题是最容易被"顺手改一下"的地方：加一套配色只要往 `THEMES` 里塞一个
`Theme`，改一个 hex 不会报错、不会崩，只会让屏上某一样东西读不出来
（fg3 掉到对比度 3 以下、err 变成接近 ok 的绿）。这类错没有异常可抓，
只能靠断言。

守三件事：

1. **每套都必须给全 `REQUIRED_TOKENS`，且不多给。** 少一个 → `Theme.color`
   在渲染那一刻抛 KeyError（那时已经上屏一半）；多一个 → 没人在用的
   token 会让人以为它管着什么。
2. **语义三色不许跨套串台。** ok / warn / err 的色相锁在绿 / 黄 / 红：
   换皮肤不能把"故障"换成一个温和的颜色，那是换掉了红绿灯。
3. **`lit_actions` 只换底色。** 动作格铺 acc_bg 之后，左上那道短条、标签、
   值、注脚的位置必须一模一样——它加的是"这块能按"的第二个通道，
   不是另一种格子。
"""
from __future__ import annotations

import colorsys
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.core.theme import (REQUIRED_TOKENS, THEMES, BY_ID, counterpart,  # noqa: E402
                              rgb, theme)
from panel.widgets.cell import ActionCell, Cell                                    # noqa: E402


def _hue(token_hex: str) -> float:
    v = rgb(token_hex)
    r, g, b = (v >> 16 & 0xFF) / 255.0, (v >> 8 & 0xFF) / 255.0, (v & 0xFF) / 255.0
    return colorsys.rgb_to_hsv(r, g, b)[0] * 360.0


def _dist(a: int, b: int) -> float:
    """两个颜色在 RGB 空间里的距离。用来判"这一档有没有视觉差"。"""
    return sum(((a >> s & 0xFF) - (b >> s & 0xFF)) ** 2 for s in (16, 8, 0)) ** 0.5


def _hue_gap(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


class TestTokens(unittest.TestCase):
    def test_every_theme_declares_exactly_required_tokens(self):
        for t in THEMES:
            self.assertEqual(set(t.tokens), set(REQUIRED_TOKENS), t.id)

    def test_ids_are_unique(self):
        ids = [t.id for t in THEMES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_lookup_by_id_and_object(self):
        self.assertIs(theme("neon"), BY_ID["neon"])
        self.assertIs(theme(BY_ID["ink"]), BY_ID["ink"])
        with self.assertRaises(KeyError):
            theme("没有这套")


class TestSemanticHues(unittest.TestCase):
    """语义三色的色相锁。纸白/霜白这类浅底允许压暗，但色相不挪。"""

    OK, WARN, ERR = 145.0, 45.0, 350.0
    TOL = 35.0

    def test_green_yellow_red_stay_in_their_family(self):
        for t in THEMES:
            with self.subTest(theme=t.id):
                self.assertLess(_hue_gap(_hue(t.tokens["ok"]), self.OK), self.TOL)
                self.assertLess(_hue_gap(_hue(t.tokens["warn"]), self.WARN), self.TOL)
                self.assertLess(_hue_gap(_hue(t.tokens["err"]), self.ERR), self.TOL)

    def test_acc_never_lands_on_a_semantic_hue(self):
        """界面色撞上红绿灯，就分不出"能按"和"出事了"。

        和 err / ok 要求差得开（20°）——那两支是"这块坏了"和"这是正常的"，
        与"这个能按"混在一起会出真问题。和 warn 只要求 8°：余烬那套的
        琥珀 acc 离黄 warn 只有 9°，它靠明度差（琥珀暗、纯黄亮）分开，
        而且 warn 只出现在标签带右端那一小槽，acc 是动词/名字，不同槽。
        这条 8° 就是把那个既有取舍写成断言，不是给它开后门。
        """
        for t in THEMES:
            with self.subTest(theme=t.id):
                acc = _hue(t.tokens["acc"])
                for name, h, need in (("ok", self.OK, 20.0), ("err", self.ERR, 20.0),
                                      ("warn", self.WARN, 8.0)):
                    self.assertGreater(_hue_gap(acc, h), need,
                                       "%s 的 acc 撞上了 %s" % (t.id, name))


class TestLitActions(unittest.TestCase):
    def _layers(self, style):
        return style.build()["layers"]

    def _bg_box(self, style):
        return next(l for l in self._layers(style) if l.get("id") == "bg")

    def _wash(self, style):
        return next(l for l in self._layers(style) if l.get("id") == "wash")

    def _color(self, layer):
        return layer["color"]["value"]

    def test_off_by_default_keeps_same_bg_as_data_cells(self):
        t = theme("blueprint")
        data = Cell(value="22°", label="温湿度").render(t)
        act = ActionCell(value="开", label="舱灯").render(t)
        self.assertEqual(self._color(self._bg_box(data)),
                         self._color(self._bg_box(act)))

    def test_on_paints_action_cells_with_acc_bg(self):
        """点亮主题：动作格的"关态"是 `acc_bg`。

        v55 起这个颜色落在**状态层**（`wash`，100% 实心）上，不再是底色层。
        底色层因此永远说"这是面板的底"，浮起来的那块归状态层——运行期改色
        改的也是它。
        """
        t = theme("blueprint-lit")
        act = ActionCell(value="开", label="舱灯").render(t)
        self.assertEqual(self._color(self._bg_box(act)), t.color("bg"))
        self.assertEqual(self._color(self._wash(act)), t.color("acc_bg"))
        self.assertEqual((self._wash(act).get("opacity") or {}).get("value"), 100)

    def test_switch_glow_is_one_step_brighter_than_idle(self):
        """**开着**必须和关态分得开，而且每套主题自动成立。

        判据用"离底色的距离"而不是"更亮"：纸白主题上"点亮"是往 acc 走、
        颜色变深，硬要求亮度上升会把浅色主题全排除掉。
        """
        for t in THEMES:
            with self.subTest(theme=t.id):
                on, off, bg = t.face_on(), t.face_off(), t.color("bg")
                self.assertNotEqual(on, off, "%s 的开 / 关是同一个颜色" % t.id)
                self.assertGreater(_dist(on, bg), _dist(off, bg),
                                   "%s 的'开着'没有比关态更显眼" % t.id)

    def test_on_leaves_data_cells_alone(self):
        t = theme("blueprint-lit")
        data = Cell(value="22°", label="温湿度").render(t)
        self.assertEqual(self._color(self._bg_box(data)), t.color("bg"))

    def test_on_does_not_change_geometry(self):
        """点亮只换颜色。多一层、少一层、挪一像素都会让两套配色的排版不一样。"""
        off = ActionCell(value="开", label="舱灯").render(theme("blueprint"))
        on = ActionCell(value="开", label="舱灯").render(theme("blueprint-lit"))
        off_l, on_l = self._layers(off), self._layers(on)
        self.assertEqual([l.get("id") for l in off_l], [l.get("id") for l in on_l])
        for a, b in zip(off_l, on_l):
            for k in ("x", "y", "width", "height", "fontSize", "halign"):
                if k in a:
                    self.assertEqual(a[k], b[k], k)


class TestContrast(unittest.TestCase):
    """文字必须在它自己的底上读得出来。

    这三档不是审美线，是**能读的底线**：fg 是数值（要能横向比大小），
    fg2 是单位（要能扫到），fg3 放的是副行，虽然弱但写的是真信息
    （"床 19°"、"余 74.8G"），掉到 4.5 以下暗光里就没了。
    上一版 fg3 实测 2.7–3.2，用户的原话是"字看着发灰"。
    """

    def _lum(self, h: str) -> float:
        v = rgb(h)
        out = []
        for shift in (16, 8, 0):
            c = ((v >> shift) & 0xFF) / 255.0
            out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
        return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]

    def _ratio(self, a: str, b: str) -> float:
        la, lb = self._lum(a), self._lum(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

    def test_text_tiers_are_legible(self):
        for t in THEMES:
            with self.subTest(theme=t.id):
                self.assertGreater(self._ratio(t.tokens["fg"], t.tokens["bg"]), 12.0)
                self.assertGreater(self._ratio(t.tokens["fg2"], t.tokens["bg"]), 5.0)
                self.assertGreaterEqual(self._ratio(t.tokens["fg3"], t.tokens["bg"]), 4.5)

    def test_lit_action_cells_stay_readable(self):
        """点亮之后字写在 acc_bg 上，不是写在 bg 上——那一格也得读得出来。"""
        for t in THEMES:
            with self.subTest(theme=t.id):
                self.assertGreater(self._ratio(t.tokens["fg"], t.tokens["acc_bg"]), 7.0)


class TestThemeSwitchAction(unittest.TestCase):
    """首页那格「主题」的动作形状：**一条** 后台 exec，不许再挂 app_restart。

    为什么值得钉：这格曾经是两条动作（`exec(--no-restart)` + `app_restart`），
    按下去要么顺序不对（写库早于 App 死透，颜色被退出时的回写盖掉），
    要么写库失败时没人把 App 起回来，面板停在黑屏。现在整条链在脚本里，
    动作只剩一条 exec——多挂一条 `restart` 就会先起一个读旧库的实例。
    """

    def setUp(self):
        # 对面是哪套取决于偏好文件；测试里指到临时目录，走"从没选过"的默认。
        import tempfile
        from panel.core import prefs
        self._prefs = prefs
        self._old = (prefs.STATE_DIR, prefs.FILE)
        self.dir = tempfile.mkdtemp(prefix="n4pref-")
        prefs.STATE_DIR = self.dir
        prefs.FILE = os.path.join(self.dir, "theme.json")

    def tearDown(self):
        self._prefs.STATE_DIR, self._prefs.FILE = self._old
        for n in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, n))
        os.rmdir(self.dir)

    def _steps(self):
        from panel.core.build import assemble
        from panel.scenes import SCENES
        panel = assemble(SCENES, theme="blueprint-lit", page_base=1)
        ctl = next(c for cid, c in panel.controls.items()
                   if cid.startswith("bank:g.") and cid.endswith(".s0")
                   and ".home." in cid)
        return ctl.to_companion()["steps"]

    def test_single_exec_with_detach(self):
        steps = self._steps()
        acts = steps["0"]["action_sets"]["down"]
        self.assertEqual(len(acts), 1, "只允许一条动作：exec")
        act = acts[0]
        self.assertEqual(act["definitionId"], "exec")
        path = act["options"]["path"]["value"]
        self.assertIn("scripts/set-theme.sh", path)
        self.assertIn("--detach", path, "必须是后台模式，否则按键会卡 10 秒")

    def test_points_at_the_other_side_of_the_pair(self):
        path = self._steps()["0"]["action_sets"]["down"][0]["options"]["path"]["value"]
        # 出厂偏好下 blueprint-lit 的对面是纸白
        self.assertIn("paper", path)


class TestCounterpart(unittest.TestCase):
    """那格「主题」切的是**你自己选过的那两套**，不是出厂的一对。

    之前写死 霓虹 ↔ 纸白：选了蓝图之后按一下变纸白、再按回霓虹，看着像
    按键记错了。现在深浅各记一个槽（`core/prefs.py`）。测试必须把偏好文件
    指到临时目录——否则跑测试的机器上"上次用的主题"会把断言带跑。
    """

    def setUp(self):
        import tempfile
        from panel.core import prefs
        self._prefs = prefs
        self._old = (prefs.STATE_DIR, prefs.FILE)
        self.dir = tempfile.mkdtemp(prefix="n4pref-")
        prefs.STATE_DIR = self.dir
        prefs.FILE = os.path.join(self.dir, "theme.json")

    def tearDown(self):
        self._prefs.STATE_DIR, self._prefs.FILE = self._old
        for n in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, n))
        os.rmdir(self.dir)

    def test_without_any_preference_falls_back_to_the_classic_pair(self):
        self.assertIs(counterpart(theme("neon")), BY_ID["paper"])
        self.assertIs(counterpart(theme("paper")), BY_ID["neon"])

    def test_switches_between_the_two_you_chose(self):
        self._prefs.remember("blueprint-lit", dark=True)
        self._prefs.remember("frost", dark=False)
        self.assertIs(counterpart(theme("blueprint-lit")), BY_ID["frost"])
        self.assertIs(counterpart(theme("frost")), BY_ID["blueprint-lit"])

    def test_never_switches_to_the_same_side(self):
        """槽位写坏了（两条都是深色）也不能切出"深 → 深"，那按键就成了没反应。"""
        self._prefs.remember("ink", dark=True)
        self._prefs.save({"current": "jade", "dark": "jade", "light": "jade"})
        self.assertIs(counterpart(theme("jade")), BY_ID["paper"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
