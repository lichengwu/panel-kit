"""守 K1「桌面灯」+ K3「息屏顺手关灯」这两条 v56 的契约。

为什么值得单独守
----------------
这两条都是**链条外面看不见**的东西：

    K1   按下去不是"跑个脚本"，是 set_var → exec curl → 模块动作 三步。
         任何一步的变量名写错，屏上不会有异常，只会"按了没反应"。
    K3   关灯那一步在脚本里，而脚本靠 `ui_bri_mode` 值决定做不做。
         判断写反了，按 K3 调到手动档就会顺手把桌子弄黑——那个错误
         只有真的坐在桌前才会发现。

所以这里守的是**接线**（idl、URL、顺序），不是行为。行为要上机看。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from panel.scenes.host import scene as mac_scene       # noqa: E402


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
    return mac_scene.HOST.page(_Ctx())


def _cmds(acts) -> list:
    """把一串动作里的 exec 命令捞出来。"""
    return [a["options"]["path"]["value"] for a in acts.build()
            if a.get("definitionId") == "exec"]


class TestK1Lamp(unittest.TestCase):
    def setUp(self):
        self.k1 = _page().actions[0]

    def test_it_is_a_lamp_not_a_stream(self):
        self.assertEqual(self.k1.label, "桌灯")
        self.assertNotIn("串流", str(self.k1.big))

    def test_rotary_is_wired(self):
        """没有 rotate_left/right 的话，转动在 Companion 里等于没挂。"""
        self.assertTrue(self.k1.rotate_left, "K1 左转没接动作")
        self.assertTrue(self.k1.rotate_right, "K1 右转没接动作")

    def test_press_records_and_release_decides(self):
        """长短按必须拆成两个事件：按下只记时刻，松手才算差值。

        按下就动手的话，长按会先开关一次再切档——灯闪一下才进配色。
        """
        self.assertEqual(_cmds(self.k1.acts), [mac_scene.LAMP_CMD + " down"])
        self.assertEqual(_cmds(self.k1.release), [mac_scene.LAMP_CMD + " up"])

    def test_hud_keeps_an_immediate_toggle(self):
        """条屏比旋钮大三倍，不能跟着变哑。

        它的按下如果照抄"只记时刻"，硬件上又没保证给 `up`，那块屏就废了。
        """
        self.assertEqual(_cmds(self.k1.hud_acts), [mac_scene.LAMP_CMD + " tap"])

    def test_rotation_goes_through_the_script(self):
        self.assertEqual(_cmds(self.k1.rotate_left), [mac_scene.LAMP_CMD + " rot L"])
        self.assertEqual(_cmds(self.k1.rotate_right), [mac_scene.LAMP_CMD + " rot R"])
        # 工作目录必须是仓库根：脚本里用的是相对路径 scripts/lamp.py
        opt = self.k1.rotate_right.build()[0]["options"]
        self.assertEqual(opt["cwd"]["value"], mac_scene.REPO_ROOT)

    def test_hud_does_not_guess(self):
        """模块没读到（unknown）时写「–」，不是「关」。"""
        big = str(self.k1.big)
        self.assertIn("'关'", big)
        self.assertIn("'–'", big)
        self.assertIn(mac_scene._PCT, big)

    def test_hud_shows_the_mode(self):
        """配色档和亮度档在屏上必须是两句不同的话。

        否则人转到颜色上还以为在调亮度——那是"两套语义共用一块屏"的
        老毛病（v41 的教训：一条屏只能有一个意思）。
        """
        self.assertIn(mac_scene.LAMP_MODE, str(self.k1.top))
        self.assertIn(mac_scene.LAMP_MODE, str(self.k1.big))
        self.assertIn("'桌面灯·配色'", str(self.k1.top))
        # 长按是唯一一个没有物理提示的手势，必须写在第三行
        self.assertIn("双击换配色", str(self.k1.bottom))
        self.assertIn("双击回亮度", str(self.k1.bottom))

    def test_color_name_comes_from_the_device(self):
        """色名比对的是设备回读的颜色，不是面板记的下标。

        面板记的下标会和现实漂移（在手机上改过颜色）；设备回读不会。
        """
        name = str(mac_scene._name())
        self.assertIn(mac_scene._COLOR, name)
        for label, hexv in mac_scene.PALETTE:
            self.assertIn("'#%s'" % hexv, name)
            self.assertIn("'%s'" % label, name)
        # 认不出来时说实话，而不是挑一个最近的色名
        self.assertIn("'自定义'", name)
        self.assertIn("'动态'", name)

    def test_palette_matches_the_script(self):
        """条屏的色名表必须就是脚本写色值用的那张表。

        两处各写一份的话，屏上会写「暖黄」而灯上亮着天蓝——谁都不报错。
        """
        spec = importlib.util.spec_from_file_location(
            "lamp_script_for_palette", os.path.join(ROOT, "scripts", "lamp.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(tuple(mac_scene.PALETTE), tuple(mod.PALETTE))
        self.assertEqual(len(mod.PALETTE), 8)


class TestStreamingIsGone(unittest.TestCase):
    def test_no_tv_variables_or_scripts(self):
        names = [v.name for v in mac_scene.HOST.vars()]
        self.assertNotIn("tv_raw", names)
        # 模块级不再有 mac-tv 的入口；动作里也不许再出现它
        self.assertFalse(hasattr(mac_scene, "MAC_TV"))
        self.assertFalse(hasattr(mac_scene, "on_air"))
        cmds = []
        for a in _page().actions:
            for group in (a.acts, a.release, a.hud_acts,
                          a.rotate_left, a.rotate_right):
                if group:
                    cmds += _cmds(group)
        self.assertEqual([c for c in cmds if "mac-tv" in c], [], cmds)


def _load_screenoff():
    path = os.path.join(ROOT, "scripts", "screenoff.py")
    spec = importlib.util.spec_from_file_location("screenoff_script", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestScreenOffGuard(unittest.TestCase):
    def setUp(self):
        self.mod = _load_screenoff()
        # 路由器关灯口是 site.json 可选配置；测试显式给一个假 URL，
        # 验"配了就关两处"。没配的降级分支单独一条测试。
        self.mod.ROUTER = "http://10.0.0.1/cgi-bin/haact.cgi?act=screenoff"
        self.calls = []

    def _run(self, mode):
        def fake_get(url, timeout):
            self.calls.append(url)
            if "ui_bri_mode" in url:
                return (200, mode)
            return (200, '{"ok":1}')
        with mock.patch.object(self.mod, "_get", side_effect=fake_get), \
                mock.patch.object(self.mod, "log"):
            return self.mod.main()

    def test_auto_and_manual_do_not_touch_lamps(self):
        for mode in ("0", "1"):
            self.calls = []
            self.assertEqual(self._run(mode), 0)
            self.assertFalse(any("power?value=off" in c for c in self.calls), self.calls)
            self.assertFalse(any("haact" in c for c in self.calls), self.calls)

    def test_screen_off_turns_off_both_systems(self):
        self.assertEqual(self._run("2"), 0)
        self.assertTrue(any("/instance/conn-skydimo/power?value=off" in c
                            for c in self.calls), self.calls)
        self.assertTrue(any("haact.cgi?act=screenoff" in c for c in self.calls), self.calls)

    def test_no_router_config_only_local_lamp(self):
        """没配 router_off_url：只关本机灯，不报错（开源默认）。"""
        self.mod.ROUTER = ""
        self.assertEqual(self._run("2"), 0)
        self.assertTrue(any("power?value=off" in c for c in self.calls))
        self.assertFalse(any("haact" in c for c in self.calls))

    def test_unreadable_mode_turns_nothing_off(self):
        """读不到模式 ≠ 关屏。宁可少关灯，不能网络抖一下就黑桌子。"""
        calls = []

        def fake_get(url, timeout):
            calls.append(url)
            return (0, "URLError: boom")
        with mock.patch.object(self.mod, "_get", side_effect=fake_get), \
                mock.patch.object(self.mod, "log"):
            self.mod.main()
        self.assertFalse(any("off" in c for c in calls), calls)


class TestModuleVariableNamespace(unittest.TestCase):
    """模块变量的前缀是**连接标签**，不是模块 id。

    v56 第一版照目录名写成 `$(skydimo:power)`，语法完全合法、部署也不报错，
    只是取出来永远是空字符串——表现是"按下永远算成开灯、条屏永远一个 `–`"。
    真名得去 Companion 变量页看（那里印的是 `$(Skydimo____:power)`）。
    组里已经把标签改成 `Skydimo`，这里把前缀钉住。
    """

    def test_prefix_matches_the_connection_label(self):
        for ref in (mac_scene._POWER, mac_scene._PCT,
                    mac_scene._COLOR, mac_scene._EFFECT):
            self.assertTrue(ref.startswith("$(Skydimo:"), ref)

    def test_no_reference_falls_back_to_the_module_id(self):
        page = _page()
        blob = json.dumps([a.label for a in page.actions], ensure_ascii=False)
        for a in page.actions:
            for g in (a.acts, a.release, a.hud_acts, a.rotate_left, a.rotate_right):
                if g:
                    blob += json.dumps(g.build(), ensure_ascii=False)
        self.assertNotIn("$(skydimo:", blob)
        self.assertNotIn("$(conn-skydimo:", blob)


class TestDoctorNamespaceCheck(unittest.TestCase):
    """`panel doctor` 里那条前缀对账，自己也得被测。

    它守的是"前缀写错不报错"这个坑；如果它自己坏了，坑就又敞开了。
    """

    class _Stub:
        def control_map(self):
            return {"c": {"expression": "$(Skydimo:power)"}}

        def var_map(self):
            return {}

    def _db(self, tmp, label):
        import sqlite3
        path = os.path.join(tmp, "t.sqlite")
        conn = sqlite3.connect(path)
        conn.execute("create table instances (id text, value text)")
        conn.execute("insert into instances values (?, ?)",
                     ("conn-skydimo", json.dumps({"label": label})))
        conn.commit()
        conn.close()
        return path

    def test_wrong_label_is_reported(self):
        import tempfile
        from panel import cli
        with tempfile.TemporaryDirectory() as tmp:
            used, missing = cli._namespace_check(
                self._Stub(), self._db(tmp, "Skydimo____"))
        self.assertEqual(used, {"Skydimo"})
        self.assertEqual(missing, {"Skydimo"})

    def test_matching_label_passes(self):
        import tempfile
        from panel import cli
        with tempfile.TemporaryDirectory() as tmp:
            used, missing = cli._namespace_check(self._Stub(), self._db(tmp, "Skydimo"))
        self.assertEqual(used, {"Skydimo"})
        self.assertEqual(missing, set())

    def test_space_in_label_is_normalised_not_dropped(self):
        """标签里的空格换成下划线，不是删掉——`Sky dimo` ≠ `Skydimo`。"""
        import tempfile
        from panel import cli
        with tempfile.TemporaryDirectory() as tmp:
            _, missing = cli._namespace_check(self._Stub(), self._db(tmp, "Sky dimo"))
        self.assertEqual(missing, {"Skydimo"})


class TestLampScript(unittest.TestCase):
    """`scripts/lamp.py` 的行为。

    这是 v57 唯一一处"按键逻辑不在面板里"的地方，所以它自己得被测。
    测的是**决定**（灯往哪个方向变、变多少），不是 HTTP——HTTP 由
    `_get` 这个出口统一管，测试里替换掉就行。
    """

    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "lamp_script", os.path.join(ROOT, "scripts", "lamp.py"))
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.tmp = tempfile.mkdtemp()
        self.mod.STATE = os.path.join(self.tmp, "lamp-state.json")
        self.calls = []
        self.device = {"power": "on", "brightness": 85,
                       "color": "#FFB478", "effect": "SingleColor"}
        self.var_writes = []

        def fake_get(url, timeout=3.0, limit=4096):
            self.calls.append(url)
            if url.endswith("/status"):
                return 200, json.dumps(self.device)
            return 200, '{"ok": true}'

        self.mod._get = fake_get
        self.mod._post_var = lambda name, value: (
            self.var_writes.append((name, value)) or 200)
        self.mod.log = lambda line: None
        # 真进程在测试里没有意义：记下 seq，由 `_settle()` 手动推进。
        # 这也是唯一能验证"双击之后第一下的 settle 不会再敲"的办法。
        self.settles = []
        self.mod._spawn_settle = lambda state, seq: self.settles.append(seq)
        self.mod._settle_delay = lambda: None

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _state(self):
        return self.mod.load()

    def _write_state(self, **kw):
        state = self.mod.load()
        state.update(kw)
        self.mod.save(state)

    def _paths(self):
        """记下所有**写**的请求。`/status` 是读，不算动作。"""
        return [c.split("/instance/conn-skydimo")[-1] for c in self.calls
                if "/instance/conn-skydimo" in c
                and not c.endswith("/status")]

    def _settle(self):
        """把待定的 settle 跑掉（模拟"320ms 过去了，没有第二下"）。"""
        for seq in list(self.settles):
            self.mod.main(["settle", str(seq)])
        self.settles.clear()

    def _press(self):
        """一次物理按下的完整事件：down 紧跟 up（实测间隔 8–16ms）。"""
        self.mod.main(["down"])
        self.mod.main(["up"])

    # --- 单击 / 双击 / 长按 --------------------------------------------

    def test_short_press_toggles_power(self):
        """单击不立即生效——先挂 pending，等完窗口再敲。"""
        self._press()
        self.assertEqual(self._paths(), [], "up 不该当场开关")
        self._settle()
        self.assertEqual(self._paths(), ["/power?value=off"])

    def test_double_press_switches_mode_and_never_touches_power(self):
        """连按两下 = 换档。第一下的开关必须被吃掉，不然灯会先灭再切档。"""
        self._press()
        self._press()
        self.assertEqual(self._paths(), [], "双击碰了电源")
        self.assertEqual(self.var_writes, [("lamp_mode", "col")])
        self._settle()          # 第一下那个 settle 此时才醒
        self.assertEqual(self._paths(), [], "双击之后 settle 还敲了一下")

    def test_double_press_window_is_enforced(self):
        """窗口外的两下是两次单击，不是双击。

        按真实时序走：第一下等满窗口敲掉，隔一秒再按第二下。
        """
        self._press()
        self._settle()
        self.assertEqual(self._paths(), ["/power?value=off"])
        self.calls = []
        state = self._state()
        state["pending"] = {"at": time.time() - 1.0, "seq": state["seq"]}
        self.mod.save(state)                            # 假装上一按在 1 秒前
        self._press()
        self.assertEqual(self.var_writes, [], "窗口外被当成双击了")
        self._settle()
        self.assertEqual(self._paths(), ["/power?value=off"])

    def test_long_press_only_switches_mode(self):
        """真长按**不碰电源**——它是"换个东西调"，不是开关。

        硬件达不到（N4 把 down/up 一起发），这条路径由 REST 触发，留着
        是为了以后换固件时不用重写判断。
        """
        self._write_state(t=time.time() - 0.9)
        self.mod.main(["up"])
        self.assertEqual(self._paths(), [], "长按动了灯")
        self.assertEqual(self.var_writes, [("lamp_mode", "col")])
        self.assertEqual(self.settles, [], "长按不该起 settle")

    def test_hold_threshold_is_halfway(self):
        """0.3 秒算单击，0.9 秒算长按。550ms 那条线不能随手改。"""
        self._write_state(t=time.time() - 0.3)
        self.mod.main(["up"])
        self.assertEqual(self._paths(), [])
        self._settle()
        self.assertEqual(self._paths(), ["/power?value=off"])
        self.calls = []
        self.var_writes = []
        self._write_state(t=time.time() - 0.9)
        self.mod.main(["up"])
        self.assertEqual(self._paths(), [])
        self.assertEqual(len(self.var_writes), 1)

    def test_stale_timestamp_falls_back_to_a_tap(self):
        """`down` 的时刻可能是上一次残留（页面切走、脚本被 kill）。

        拿一个五分钟前的时刻算出来是"长按"，会莫名其妙切档——所以超过
        4 秒的时刻一律当单击处理。
        """
        self._write_state(t=time.time() - 300)
        self.mod.main(["up"])
        self.assertEqual(self.var_writes, [])
        self._settle()
        self.assertEqual(self._paths(), ["/power?value=off"])

    def test_tap_when_power_unknown_turns_on(self):
        """读不到电源就开灯：这是唯一一个猜错了也不心疼的方向。"""
        self.device = {"power": "-", "brightness": "-", "color": ""}
        self.mod.main(["tap"])
        self.assertEqual(self._paths(), ["/power?value=on"])

    def test_tap_realigns_the_brightness_base(self):
        """按一下 = "我开始用这盏灯了"，此时把基数拉回设备真值。"""
        self._write_state(bri=255)
        self.device["brightness"] = 60
        self.mod.main(["tap"])
        self.assertEqual(self._state()["bri"], 60)

    # --- 转一格 --------------------------------------------------------

    def test_brightness_step_and_clamp(self):
        self._write_state(mode="bri", bri=85)
        self.mod.main(["rot", "R"])
        self.assertEqual(self._paths(), ["/brightness?value=110"])
        self._write_state(bri=250)
        self.mod.main(["rot", "R"])
        self.assertEqual(self._paths()[-1], "/brightness?value=255")
        self._write_state(bri=10)
        self.mod.main(["rot", "L"])
        self.assertEqual(self._paths()[-1], "/brightness?value=0")

    def test_brightness_base_prefers_the_panel_value(self):
        """基数信面板记的，不信设备读数——快转时设备读数可能是旧的。"""
        self._write_state(mode="bri", bri=200)
        self.device["brightness"] = 40
        self.mod.main(["rot", "L"])
        self.assertEqual(self._paths(), ["/brightness?value=175"])

    def test_color_step_wraps_both_ways(self):
        self._write_state(mode="col")
        self.device["color"] = "#" + self.mod.PALETTE[0][1]
        self.mod.main(["rot", "L"])
        self.assertEqual(self._paths(), ["/color?hex=" + self.mod.PALETTE[-1][1]])
        self.mod.main(["rot", "R"])
        self.assertEqual(self._paths()[-1], "/color?hex=" + self.mod.PALETTE[0][1])

    def test_color_step_uses_the_panel_index(self):
        """基数和亮度同一条规矩：信自己刚写下去的那个下标。

        每次转都去问设备看着更实时，但设备回读要一次 RPC，快转时两次读
        可能拿到同一个旧值——那就是丢步。
        """
        self._write_state(mode="col", i=2)
        self.device["color"] = "#" + self.mod.PALETTE[6][1]   # 设备上已经变了
        self.mod.main(["rot", "R"])
        self.assertEqual(self._paths(), ["/color?hex=" + self.mod.PALETTE[3][1]])

    def test_color_step_asks_the_device_when_it_has_no_index(self):
        """还没记过下标（刚部署 / 状态文件被删）时问一次设备。"""
        self._write_state(mode="col", i=None)
        self.device["color"] = "#" + self.mod.PALETTE[3][1]
        self.mod.main(["rot", "R"])
        self.assertEqual(self._paths(), ["/color?hex=" + self.mod.PALETTE[4][1]])

    def test_unknown_color_lands_on_the_nearer_end(self):
        """当前不是预设色时，顺着方向落到最近的那一头。

        落到 0 的话，左转会先"往回走"一整圈——手感是错的。
        """
        self._write_state(mode="col")
        self.device["color"] = "#123456"
        self.mod.main(["rot", "L"])
        self.assertEqual(self._paths(), ["/color?hex=" + self.mod.PALETTE[-1][1]])

    def test_rotation_lights_the_lamp_up(self):
        """灯关着还转，屏上一片黑＝"键坏了"。转完要顺手点亮。"""
        self.device["power"] = "off"
        self._write_state(mode="bri", bri=85)
        self.mod.main(["rot", "R"])
        self.assertEqual(self._paths(),
                         ["/brightness?value=110", "/power?value=on"])

    def test_rotation_does_not_touch_power_when_already_on(self):
        self._write_state(mode="bri", bri=85)
        self.mod.main(["rot", "R"])
        self.assertEqual(self._paths(), ["/brightness?value=110"])

    def test_entering_color_mode_aligns_the_index(self):
        """进配色档时把下标对齐设备当前色——第一下转动才是"下一个"。"""
        self._write_state(mode="bri", i=None)
        self.device["color"] = "#" + self.mod.PALETTE[5][1]
        self._write_state(t=time.time() - 0.9)
        self.mod.main(["up"])
        self.assertEqual(self._state()["i"], 5)


class TestVarWrite(unittest.TestCase):
    """写自定义变量的那条 REST 口，踩过一次坑，钉住。

    `-d 'col'` 会 400（不是合法 JSON），`-d '{"value":"col"}'` 会存成对象。
    只有 `-d '"col"'` 是对的。表现特别安静：长按切了档、灯真的进了配色档，
    变量却没写进去，屏上还写着「亮度档」。
    """

    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "lamp_script_var", os.path.join(ROOT, "scripts", "lamp.py"))
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.sent = []

        outer = self

        class _Resp:
            status = 200

            def read(self, limit=0):
                return b"ok"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class _Opener:
            def open(self, req, timeout=0):
                outer.sent.append((req.full_url, req.data))
                return _Resp()

        # HTTP 实现共享在 scripts/n4http.py（v63 重构），opener 在那边。
        self.mod._http._OPENER = _Opener()

    def test_body_is_a_json_string(self):
        self.assertEqual(self.mod._post_var("lamp_mode", "col"), 200)
        url, data = self.sent[0]
        self.assertTrue(url.endswith("/api/custom-variable/lamp_mode/value"), url)
        self.assertEqual(data, b'"col"')


if __name__ == "__main__":
    unittest.main(verbosity=2)
