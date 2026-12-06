"""守 `scripts/tint.py` 和它依赖的那份染色表。

为什么这一套要单独守
--------------------
v54 之后"告警变色"整条链路换了一遍：不再重建面板、不再重启 Companion，
改成按状态 `POST /api/location/P/R/C/style`。好处是屏不黑了，代价是
**失效方式变安静了**——以前写错东西是黑屏或崩溃，现在最可能的表现是
"那格颜色不对"，没有任何报错。

所以这里守三类东西，每一类都对应一种"静默失效"：

    染色表     少一格就是少一格会变色
    口径判定   拼错指标名会被静默当成"正常"
    不许重启   有人在脚本里加回重启，整个改动就白做了
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from panel.cli import _make_panel                      # noqa: E402
from panel.core import status as S                    # noqa: E402
from panel.deploy import db as deploy                 # noqa: E402


def _load_tint():
    """按路径加载 `scripts/tint.py`——它不是包，`import` 不来。"""
    path = os.path.join(ROOT, "scripts", "tint.py")
    spec = importlib.util.spec_from_file_location("tint_script", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestTintScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tint = _load_tint()

    def test_no_restart_anywhere(self):
        """脚本里不许出现重启 Companion 的手段。

        `layeredStyleUpdateFromLegacyProperties` 那条路已经是零重启的；
        一旦有人为了"保险"加一句 killall/open -a，就等于把 v54 之前那套
        "设备自己重启"重新引回来，而且是从一个更难想到的地方。
        """
        path = os.path.join(ROOT, "scripts", "tint.py")
        with open(path, encoding="utf-8") as f:
            src = f.read()
        for banned in ("app_restart", "killall", "launchctl", "open_command",
                       "applaunch"):
            self.assertNotIn(banned, src, "tint.py 里不该有 %r" % banned)

    def test_known_metric_rejects_typos(self):
        """没登记的指标必须被拦住。

        `Status.level()` 对未知 `(src, key)` **静默返回正常**，所以拼错
        一个名字的后果是那格永远不变色，屏上看起来只是"这格不灵"。
        """
        self.assertTrue(self.tint.known_metric("net.cpu"))
        self.assertTrue(self.tint.known_metric("home"))
        self.assertTrue(self.tint.known_metric("nas"))
        self.assertFalse(self.tint.known_metric("net.nope"))
        self.assertFalse(self.tint.known_metric("bambu"))

    def test_level_of_three_shapes(self):
        """三种口径各走各的路：单条 / 整源 / 首页哨兵。"""
        snap = {"net": {"cpu": "92", "mem": "10", "temp": "50"},
                "ha": {"doors_open": "1"}}
        st = S.Status(snap)
        self.assertEqual(self.tint.level_of(st, "net.cpu"), S.ERR)
        self.assertEqual(self.tint.level_of(st, "net.mem"), S.OK)
        # 整源 = 这个源里最严重的，92% 那只脚把 net 整源拉到 ERR
        self.assertEqual(self.tint.level_of(st, "net"), S.ERR)
        # 哨兵只看 home=True 的指标
        self.assertGreaterEqual(self.tint.level_of(st, "home"), S.WARN)

    def test_color_for_returns_build_time_value_on_ok(self):
        """正常档要推回构建期那个值本身。

        推回去等于"抹掉告警"，而且不需要染色器知道主题长什么样——
        那两个值就在染色表里。
        """
        info = {"wash": 0x10203A, "label": 0x93A9C4}
        tokens = {"warn": 0xFFCC33, "err": 0xFF4D70}
        self.assertEqual(self.tint.color_for(info, S.OK, tokens),
                         (0x10203A, 0x93A9C4))
        self.assertEqual(self.tint.color_for(info, S.WARN, tokens),
                         (0xFFCC33, 0xFFCC33))
        self.assertEqual(self.tint.color_for(info, S.ERR, tokens),
                         (0xFF4D70, 0xFF4D70))

    def test_switch_on_reads_three_states(self):
        """开 / 关 / **不知道**。

        第三种结果最容易被"顺手"简化成 False：打印机离线时 `bambu_raw`
        里没有 `lid`，把它读成"关"会让一格亮着的灯凭空洗白——和断源时
        把整屏洗成正常是同一种错。
        """
        probe = {"path": ["p1s", "lid"], "on": ["开", "闪"]}
        self.assertTrue(self.tint.switch_on(probe, {"p1s": {"lid": "开"}}))
        self.assertTrue(self.tint.switch_on(probe, {"p1s": {"lid": "闪"}}))
        self.assertFalse(self.tint.switch_on(probe, {"p1s": {"lid": "关"}}))
        self.assertIsNone(self.tint.switch_on(probe, {"p1s": {}}))
        self.assertIsNone(self.tint.switch_on(probe, None))

    def test_switch_plan_skips_when_unknown(self):
        """取不到变量 / 取不到字段 → 这一轮**不推**，不是推"关"。"""
        info = {"kind": "switch",
                "switch": {"var": "bambu_raw", "path": ["p1s", "lid"], "on": ["开"]},
                "on": 0x2A6097, "off": 0x12395F}
        with mock.patch.object(self.tint, "variable", return_value=None):
            self.assertIsNone(self.tint._switch_plan("http://x", info, {}, False))
        with mock.patch.object(self.tint, "variable", return_value={"p1s": {}}):
            self.assertIsNone(self.tint._switch_plan("http://x", info, {}, False))
        with mock.patch.object(self.tint, "variable", return_value={"p1s": {"lid": "开"}}):
            plan = self.tint._switch_plan("http://x", info, {}, False)
            self.assertTrue(plan["open"])
            self.assertEqual(plan["on"], 0x2A6097)


class TestTintMap(unittest.TestCase):
    """守 `apply` 导出的那份染色表。"""

    @classmethod
    def setUpClass(cls):
        cls.panel = _make_panel(["--theme", "blueprint-lit"])
        # 写到临时目录，不碰线上那份 `~/.cache/n4panel/tint-map.json`：
        # 跑测试顺手改掉生产状态是"测试变成副作用"的经典开头。
        cls.tmpdir = tempfile.mkdtemp(prefix="tintmap-")
        cls.tmpmap = os.path.join(cls.tmpdir, "tint-map.json")
        with mock.patch.object(deploy, "tint_map_path", return_value=cls.tmpmap):
            deploy.write_tint_map(cls.panel)
        with open(cls.tmpmap, encoding="utf-8") as f:
            cls.tmap = json.load(f)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_every_cell_has_a_fallback_color(self):
        """每一格都必须有"正常色"（或"关"色）。

        没有它，染色器就不知道档位 0 该推什么，那格在告警消退之后会
        永远停在红色——比不染色更糟。
        """
        cells = self.tmap["cells"]
        self.assertGreater(len(cells), 20, "染色格数太少，映射是不是断了？")
        for coord, info in cells.items():
            if info.get("kind") == "switch":
                self.assertIsInstance(info.get("off"), int,
                                      "%s 缺'关'色" % coord)
                self.assertIsInstance(info.get("on"), int,
                                      "%s 缺'开'色" % coord)
                self.assertTrue((info.get("switch") or {}).get("var"),
                                "%s 的开关探针没有变量名" % coord)
                continue
            self.assertTrue(info.get("metric"), "%s 没有指标名" % coord)
            self.assertIsInstance(info.get("wash"), int,
                                  "%s 缺 wash 兜底色" % coord)

    def test_switch_cells_are_the_two_lights(self):
        """两格开关：BAMBU 页第 5 列的两台舱灯。

        名单写死是有意的——这两格是"底色说开关"的样板。多一格（有人给
        读数格随手挂了个探针）或丢一格（改场景时漏了 `switch=`）都该在
        这里被看见，而不是等上机之后觉得"这格怎么不亮"。
        """
        cells = self.tmap["cells"]
        lights = {c: i for c, i in cells.items() if i.get("kind") == "switch"}
        self.assertEqual(sorted(lights), ["6/0/4", "6/1/4"], "开关格的名单变了")
        for coord, info in lights.items():
            probe = info["switch"]
            self.assertEqual(probe["var"], "bambu_raw")
            self.assertEqual(probe["path"][1], "lid")
            self.assertIn("开", probe["on"])
            self.assertNotEqual(info["on"], info["off"],
                                "%s 的开 / 关是同一个颜色" % coord)

    def test_wash_layer_is_the_color_target(self):
        """要染的那层必须标成 `usage: color`。

        Companion 的 `bgcolor` 先按 usage 找 `color` 的 box，找不到才退回
        第一个 `auto` 的 box（那是主题底色）。标错就会把整块底涂成告警色，
        13% 的淡染变成纯色，数字反而看不清。

        不透明度两档（v55）：普通格 13% 淡染，开关格 100% 实心换色。
        别的值都意味着"有人把开关的效果做成了半透明"——那时"开着"会
        和"过线"长得一样。
        """
        for cid, control in self.panel.controls.items():
            for layer in getattr(control.style, "_layers", []):
                if layer.get("id") == "wash":
                    self.assertEqual(layer.get("usage"), "color",
                                     "%s 的 wash 图层 usage 不对" % cid)
                    opacity = (layer.get("opacity") or {}).get("value")
                    self.assertIn(opacity, (13, 100.0),
                                  "%s 的 wash 不透明度是 %r" % (cid, opacity))

    def test_all_layer_usage_values_are_legal(self):
        """`usage` 只能是 Companion 枚举里那五个值。

        这条是 v54 的根因回归测试：从 v17 到 v53 这里一直写着
        `automatic`，而枚举是 `Automatic = 'auto'`。写错不会报错，
        只会让所有"按 usage 找图层"的路径静默失败。
        """
        legal = {"auto", "text", "color", "image", "leds"}
        for cid, control in self.panel.controls.items():
            for layer in getattr(control.style, "_layers", []):
                self.assertIn(layer.get("usage"), legal,
                              "%s 的 %s 图层 usage=%r 不合法"
                              % (cid, layer.get("id"), layer.get("usage")))

    def test_tokens_are_ints(self):
        """三档颜色必须是整数——REST 要的是 `#rrggbb`，从这里格式化出去。"""
        for name in ("warn", "err"):
            self.assertIsInstance(self.tmap["tokens"][name], int)


if __name__ == "__main__":
    unittest.main(verbosity=2)
