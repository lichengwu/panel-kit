"""MAC 页 v47 的回归测试：K2 磁盘可读性 + 运行时长格。

用户 2026-11-21 上机反馈钉成的三条契约：

1. **K2 大字必须带方向**——`76%` 而不是 `54G`。不带方向的绝对量
   读不出是剩余还是已用，"要不要清理"的判断会整个反掉。
2. **①小字必须同时给剩余和总量**，且用「余」「总」两个方向词钉死。
3. **③小字必须有字符条**——"整体大概什么情况"一眼可读。条走
   bar_text 文本层（v46 误以为条屏画不了条，漏了这条路）。

外加一条布局契约：十格第八格是「运行」不是「内存余」——后者和
第一排「内存」互为换算，同一件事说两遍。

宽度契约用 textfit 实测守：块字符是全角，拿 `_width()` 的 0.62em
估宽会漏掉压字。最坏情况文案必须在 MIN_LEGIBLE 之上。
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.core import textfit                            # noqa: E402
from panel.scenes.host.scene import HOST                    # noqa: E402
from panel.widgets.cell import bar_text                   # noqa: E402


class _Ctx:
    def verdict(self, src, key, unit="%"):
        return unit

    def tone(self, *a):
        return "fg"

    def tint(self, *a):
        return ""

    def dot(self, *a):
        return "ok"


def _page():
    return HOST.page(_Ctx())


class TestK2DiskReadability(unittest.TestCase):
    def setUp(self):
        self.k2 = _page().actions[1]

    def test_big_is_percent_not_absolute(self):
        """大字 = 占用率 + %，不再是裸的剩余量。"""
        big = str(self.k2.big)
        self.assertIn("$.dsk", big)          # 读占用百分比字段
        self.assertIn("'%'", big)            # 带 % 方向
        self.assertNotIn("$.dsk_f", big)     # 不再是剩余量
        self.assertEqual(self.k2.fit, "100%")

    def test_top_gives_free_and_total_with_direction_words(self):
        """①小字同时含「余」「总」和 dsk_f / dsk_t 两个字段。"""
        top = str(self.k2.top)
        self.assertIn("余", top)
        self.assertIn("总", top)
        self.assertIn("$.dsk_f", top)
        self.assertIn("$.dsk_t", top)

    def test_bottom_is_gone_in_favour_of_a_bar(self):
        """③小字**没有**了：v48 把那一行整行让给进度条。

        用户 2026-11-21：「日期都去掉，我感觉日期影响展示，就变成一整个
        进度条得了，用颜色表示」。所以 v47 的「块字符条 + 日期」两样都撤：
        日期撤到 ③ 之外，块字符条换成 box 实心条。

        这条测试守的是"别又把文字塞回去"——那一行只有 26px，同时放字和
        条两边都不够（v47 就是靠压字号硬塞的）。
        """
        self.assertEqual(str(self.k2.bottom), "", "③ 不该再有文字")
        self.assertFalse(self.k2.bar == () or self.k2.bar is None,
                         "③ 的位置应该交给 bar")

    def test_bar_binds_disk_percent(self):
        """条的值的来源是 `dsk`（占用百分比），量程 100。"""
        value, hi = self.k2.bar
        self.assertIn("$.dsk", str(value))
        self.assertEqual(float(hi), 100.0)

    def test_running_and_done_still_take_over_line_one(self):
        """清理中/刚清完时，**①**让位给进度/结果——动画契约不破坏。

        v47 这条同时断言 ① 和 ③；③ 现在没有文字了，所以只查 ①。
        """
        top = str(self.k2.top)
        self.assertIn("$.clean.ok", top)
        self.assertIn("$.clean.msg", top)
        self.assertIn("$.clean.items", top)
        self.assertIn("$.clean.freed", top)


class TestMacGridV47(unittest.TestCase):
    def test_eighth_cell_is_fan_not_memory_free(self):
        """第八格是「风扇」（用户指定），不再是「内存余」。"""
        cells = _page().cells
        self.assertEqual(cells[7].widget.label, "风扇")
        self.assertNotIn("内存余", [c.widget.label for c in cells])
        # 第一排内存格还在——压力读数没有被删
        self.assertEqual(cells[4].widget.label, "内存")

    def test_ten_cells_two_actions(self):
        p = _page()
        self.assertEqual(len(p.cells), 10)
        self.assertEqual([a.label for a in p.actions], ["桌灯", "清理"])


class TestK2TextFits(unittest.TestCase):
    """最坏情况文案的宽度契约（textfit 实测，块字符全角）。"""

    def test_top_worst_case_legible(self):
        for s in ["余54G·总228G", "余56.3G·总228G", "余999M·总228G",
                  "余1.2T·总2.0T"]:
            f = textfit.fit(s, box_w=139, box_h=26, size=17, weight="bold")
            self.assertFalse(f.overflow, s)
            self.assertGreaterEqual(f.shrink_to, 15.0, s)

    def test_bottom_worst_case_legible(self):
        for s in ["█████ 12-31", "█████ 未清过", "░░░░░ 11-21",
                  "███░░ 11-21"]:
            f = textfit.fit(s, box_w=160, box_h=26, size=17, weight="bold")
            self.assertFalse(f.overflow, s)
            self.assertGreaterEqual(f.shrink_to, 16.0, s)

    def test_bar_working_range_steps(self):
        """磁盘常年 60–95%：5 段条在这区间给出 3→4→5 三档。"""
        import re
        def blocks(v):
            e = str(bar_text(str(v), segments=5))
            edges = [float(x) for x in re.findall(r">= ([\d.]+) \?", e)]
            return sum(1 for edge in edges if v >= edge)
        self.assertEqual(blocks(60), 3)
        self.assertEqual(blocks(76), 3)
        self.assertEqual(blocks(80), 4)
        self.assertEqual(blocks(93), 4)
        self.assertEqual(blocks(100), 5)
        self.assertEqual(blocks(0), 0)
        self.assertEqual(blocks(5), 1)   # 非零看得出来


class TestMacstatDiskFields(unittest.TestCase):
    def test_disks_emit_total_and_used(self):
        """macstat 的 _disks() 每卷给 t/u，根卷短字段 dsk_t/dsk_u 存在。"""
        mod = self._load_macstat()
        disks = mod._disks()
        self.assertTrue(disks, "至少要有根卷")
        for d in disks:
            self.assertIn("t", d)
            self.assertIn("u", d)
            self.assertTrue(d["t"].endswith(("G", "T", "M")))

    def test_disk_bytes_rounds_large_g(self):
        """≥10G 取整 G（53.8G→54G），<10G 留一位小数。"""
        mod = self._load_macstat()
        g = 1024 ** 3
        self.assertEqual(mod._disk_bytes(53.8 * g), "54G")
        self.assertEqual(mod._disk_bytes(228 * g), "228G")
        self.assertEqual(mod._disk_bytes(5.3 * g), "5.3G")
        self.assertEqual(mod._disk_bytes(9.96 * g), "10G")

    @staticmethod
    def _load_macstat():
        import importlib.machinery
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # macstat 没有 .py 后缀，spec_from_file_location 认不出 loader，
        # 显式给 SourceFileLoader。
        loader = importlib.machinery.SourceFileLoader(
            "macstat", os.path.join(root, "scripts", "macstat"))
        spec = importlib.util.spec_from_loader("macstat", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod


if __name__ == "__main__":
    unittest.main()