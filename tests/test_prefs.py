"""偏好文件的回归测试：坏文件不能让面板起不来，两个槽位不能互相覆盖。

这个文件小，但它守的是一个很容易被忽略的契约：**偏好是"意图"，不是"结果"**。
库里那套颜色只说明上一次构建用了什么；`theme.json` 说明用户选了哪套。重建
（`apply` / 定时的 `repaint`）时没人在命令行上重新指定，就必须落在意图上，
否则每换一次状态指纹，配色就悄悄回到出厂设置。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.core import prefs                                    # noqa: E402


class PrefsCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="n4prefs-")
        self._old = (prefs.STATE_DIR, prefs.FILE)
        prefs.STATE_DIR = self.dir
        prefs.FILE = os.path.join(self.dir, "theme.json")

    def tearDown(self):
        prefs.STATE_DIR, prefs.FILE = self._old
        for name in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, name))
        os.rmdir(self.dir)


class TestLoad(PrefsCase):
    def test_missing_file_gives_defaults(self):
        got = prefs.load()
        self.assertIsNone(got["current"])
        self.assertEqual(got["dark"], "neon")
        self.assertEqual(got["light"], "paper")

    def test_corrupt_json_does_not_raise(self):
        """半截 JSON 只有一种处理方式：当没选过。抛异常会让整块面板起不来。"""
        with open(prefs.FILE, "w", encoding="utf-8") as f:
            f.write('{"current": "ink"')
        self.assertIsNone(prefs.load()["current"])

    def test_unknown_fields_are_dropped_and_missing_filled(self):
        with open(prefs.FILE, "w", encoding="utf-8") as f:
            json.dump({"current": "jade", "whatever": 1}, f)
        got = prefs.load()
        self.assertEqual(got["current"], "jade")
        self.assertEqual(got["dark"], "neon", "缺的槽位补默认，不是缺就 None")
        self.assertNotIn("whatever", got)

    def test_non_string_values_are_ignored(self):
        with open(prefs.FILE, "w", encoding="utf-8") as f:
            json.dump({"current": 42, "dark": ["neon"]}, f)
        got = prefs.load()
        self.assertIsNone(got["current"])
        self.assertEqual(got["dark"], "neon")


class TestRemember(PrefsCase):
    def test_records_current_and_dark_slot(self):
        prefs.remember("blueprint-lit", dark=True)
        got = prefs.load()
        self.assertEqual(got["current"], "blueprint-lit")
        self.assertEqual(got["dark"], "blueprint-lit")
        self.assertEqual(got["light"], "paper", "记深色不该动浅色槽")

    def test_light_slot_is_separate(self):
        prefs.remember("blueprint-lit", dark=True)
        prefs.remember("frost", dark=False)
        got = prefs.load()
        self.assertEqual(got["current"], "frost")
        self.assertEqual(got["dark"], "blueprint-lit", "深浅两个槽互不覆盖")
        self.assertEqual(got["light"], "frost")

    def test_other_side_flips(self):
        prefs.remember("ink", dark=True)
        prefs.remember("frost", dark=False)
        self.assertEqual(prefs.other_side(dark=True), "frost")
        self.assertEqual(prefs.other_side(dark=False), "ink")

    def test_no_tmp_file_left_behind(self):
        prefs.remember("jade", dark=True)
        self.assertEqual(sorted(os.listdir(self.dir)), ["theme.json"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
