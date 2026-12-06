"""K1 公网测速：让**路由器**发起打流，移动节点优先、中科兜底（v62）。

为什么要单独测这一层：测速结论现在取决于"谁在拉"。

    本机拉   = 这台 Mac 能跑多快（中间夹着 macOS 代理、防火墙、网卡协商）
    路由器拉 = 宽带出口能跑多快（这才是"公网多快"本来的意思）

两条路都在 `scripts/act.py` 里，任何一条把数字读错，屏上就是一个很漂亮的
假数 —— 假数比没数难查，所以每条分支都要有测试。

为什么不用 iStoreOS 自带的 `speedtest`（Ookla CLI 1.2.0）：2026-11-30 实测
国内节点全部 `Cannot open socket`，能连上的只有境外节点，测出下载 5 Mbps、
ping 1047ms。那是国际出口的数，不是宽带。

为什么要"窗口内反复拉"：移动那个节点上只有 `50000.data`（50MB），1.6 Gbps
下单路 0.3 秒就拉完，测一次等于在量一次 TCP 慢启动。脚本会把每条流在窗口
里反复拉，分母用窗口本身。

这些测试**不连路由器**：`_ssh` 全部 mock 掉。
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

# 移动节点现在是 site.json 的可选配置（开源仓不带真实节点地址）。
# 测试给一个假配置，验"配了移动就在前、没配就只剩镜像站"的逻辑。
import tempfile
_tmp = tempfile.mkdtemp(prefix="pk-wan-test-")
with open(os.path.join(_tmp, "site.json"), "w") as _f:
    json.dump({"speed": {"mobile_node": "http://192.0.2.9:9000/speed/50000.data"}}, _f)
os.environ["PANEL_KIT_CONFIG"] = _tmp

# site 有进程级缓存：全套跑时别的测试可能先加载了无 mobile 的配置。
# 这里强制丢掉缓存再加载 act，保证本文件拿到上面写的假配置。
sys.modules.pop("panel_kit_site", None)
_spec = importlib.util.spec_from_file_location(
    "act", os.path.join(ROOT, "scripts", "act.py"))
act = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(act)

# `emit` 会往审计日志追加一行（v63）。测试里全 mock 掉——不然每跑一遍
# 测试，真实 act.log 里就多几条"移动下行 1647"的假记录，事后排查会被骗。
act._act_log = lambda body: None


class TestRouterSources(unittest.TestCase):
    """源表本身：顺序、地址、并发数。"""

    def test_mobile_is_primary(self):
        """移动在前。它比中科快 30%（2026-11-30 实测 1604–1843 vs 1249）。"""
        self.assertEqual(act.ROUTER_SOURCES[0][0], "移动")
        self.assertEqual(act.ROUTER_SOURCES[1][0], "中科")

    def test_mobile_points_at_the_official_node(self):
        """移动那个地址是从测速站自己的 `/hello` 里扒出来的节点。

        写成断言是为了它哪天变了有人知道 —— 这个 IP 变了我们只剩回落，
        屏上会一直显示"中科下行"，而且是悄悄换的。
        """
        self.assertIn("192.0.2.9:9000", act.ROUTER_MOBILE)
        self.assertIn("/speed/50000.data", act.ROUTER_MOBILE)

    def test_lanes_are_per_source(self):
        """并发是**每个源各自量**的，不是全局一个数。

        移动 4 路 1604–1843（8 路不再涨）；中科 2 路 1614–1763、4 路反而
        掉到 1432（路由器 CPU 在解 TLS）。统一成一个数必有一边吃亏。
        """
        lanes = {name: n for name, _u, n in act.ROUTER_SOURCES}
        self.assertEqual(lanes["移动"], 4)
        self.assertEqual(lanes["中科"], 2)


    def test_no_mobile_config_means_mirror_only(self):
        """开源默认：没配移动节点就只用镜像站，不报错。"""
        import importlib.util
        os.environ["PANEL_KIT_CONFIG"] = tempfile.mkdtemp(prefix="pk-wan-empty-")
        sys.modules.pop("panel_kit_site", None)   # site 有进程级缓存，先丢
        try:
            sp = importlib.util.spec_from_file_location(
                "act_empty", os.path.join(ROOT, "scripts", "act.py"))
            m = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(m)
            self.assertEqual([n for n, _u, _l in m.ROUTER_SOURCES], ["中科"])
        finally:
            os.environ["PANEL_KIT_CONFIG"] = _tmp
            sys.modules.pop("panel_kit_site", None)


class TestRouterDownload(unittest.TestCase):
    """`_router_download`：把路由器上几条流的字节数读成 Mbps。"""

    def test_bytes_over_window_is_mbps(self):
        """分母是**窗口**，不是各次 curl 耗时之和。

        少乘 8 就变成 133 Mbps（实际 1067），少除 1e6 更离谱 —— 这种错在屏上
        看起来完全正常，所以必须钉住。
        """
        out = "500000000\n300000000\nLANE_OK\n500000000\n300000000\nLANE_OK\n"
        with mock.patch.object(act, "_ssh", return_value=(0, out, "")):
            mbps, nbytes = act._router_download("https://x/y.iso", 12, 2)
        self.assertAlmostEqual(mbps, 1.6e9 * 8 / 12 / 1e6, places=3)
        self.assertEqual(nbytes, 1.6e9)

    def test_remote_command_loops_inside_the_window(self):
        """远程脚本得是"窗口内反复拉"，不是拉一次。

        拉一次的话 50MB 的文件 0.3 秒就完事，量到的是慢启动那一段。
        """
        with mock.patch.object(act, "_ssh",
                               return_value=(0, "1\nLANE_OK\n1\nLANE_OK\n1\nLANE_OK\n", "")) as ssh:
            act._router_download("https://mirror/x.iso", 12, 3)
        remote = ssh.call_args[0][1]
        self.assertIn("https://mirror/x.iso", remote)
        self.assertIn("while :", remote, "没有循环，只拉了一次")
        self.assertIn("left=$(( end - $(date +%s) ))", remote, "没按剩余时间收口")
        self.assertIn("--max-time $left", remote, "窗口外还在跑，分母就不准了")
        self.assertIn("-le 3", remote, "并发数没传到路由器")

    def test_curl_timeout_still_counts_the_bytes(self):
        """curl 被 `--max-time` 砍断（rc=28）时，已经传的字节要算。

        第一版写了 `b=$(curl ...) || break`，结果大 ISO 每次都超时、每次都
        被丢掉，2/2 条流报"没拉到数据"。移动那个小文件反而正常 —— 所以这个
        bug 只在备用源上出现，正好是最少被走到的那条路。
        """
        with mock.patch.object(act, "_ssh",
                               return_value=(0, "1\nLANE_OK\n1\nLANE_OK\n1\nLANE_OK\n", "")) as ssh:
            act._router_download("https://x/y", 12, 1)
        self.assertNotIn(") || break", ssh.call_args[0][1],
                         "curl 非 0 退出时把已传字节丢了")

    def test_ssh_failure_is_its_own_exception(self):
        """rc=255 是 ssh 自己的失败，要和"站点不通"分开。

        分开的理由：ssh 不通可以回落到本机测；站点不通回落到本机也是白跑。
        """
        with mock.patch.object(act, "_ssh", return_value=(255, "", "denied")):
            with self.assertRaises(act.RouterDown):
                act._router_download("https://x/y", 12, 2)

    def test_no_numbers_is_an_error(self):
        with mock.patch.object(act, "_ssh", return_value=(0, "", "")):
            with self.assertRaises(OSError) as ctx:
                act._router_download("https://x/y", 12, 2)
        self.assertNotIsInstance(ctx.exception, act.RouterDown)

    def test_missing_lane_is_an_error_not_half_a_number(self):
        """少一条流的数是"报错"而不是"报一半"。

        四条流里挂一条还照常返回的话，屏上会写 1200 Mbps 而不是 1600 ——
        看起来像个正常读数，比报错难查得多。
        """
        out = "500000000\nLANE_OK\n"          # 要 2 条，只活了 1 条
        with mock.patch.object(act, "_ssh", return_value=(0, out, "")):
            with self.assertRaises(OSError) as ctx:
                act._router_download("https://x/y", 12, 2)
        self.assertIn("1/2", str(ctx.exception))


class TestWanProbe(unittest.TestCase):
    """`_wan_probe`：按源顺序试，区分"路由器不通"和"站点不通"。"""

    def test_router_down_stops_immediately(self):
        """ssh 不通就别挨个源试了 —— 每个源白等 12 秒。"""
        with mock.patch.object(
                act, "_router_download",
                side_effect=act.RouterDown("no route")) as rd:
            mbps, why, down, src = act._wan_probe(None, via_router=True)
        self.assertIsNone(mbps)
        self.assertTrue(down)
        self.assertEqual(src, "")
        self.assertEqual(rd.call_count, 1, "ssh 不通还在继续试下一个源")

    def test_mobile_failure_moves_to_ustc(self):
        """移动挂了要换中科，而且结果上要写清是中科给的数。"""
        calls = []

        def fake(url, seconds, lanes):
            calls.append((url, lanes))
            if len(calls) == 1:
                raise OSError("404")
            return 1249.0, 0

        with mock.patch.object(act, "_router_download", side_effect=fake), \
                contextlib.redirect_stderr(io.StringIO()):
            mbps, why, down, src = act._wan_probe(None, via_router=True)
        self.assertEqual(mbps, 1249.0)
        self.assertFalse(down)
        self.assertEqual(src, "中科")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], (act.ROUTER_MOBILE, 4))
        self.assertIn("mirrors.ustc.edu.cn", calls[1][0])
        self.assertEqual(calls[1][1], 2, "中科的并发是它自己的 2，不是移动的 4")

    def test_success_names_the_source(self):
        with mock.patch.object(act, "_router_download",
                               return_value=(1647.0, 0)) as rd:
            mbps, _why, _down, src = act._wan_probe(None, via_router=True)
        self.assertEqual(mbps, 1647.0)
        self.assertEqual(src, "移动")
        self.assertEqual(rd.call_count, 1, "主源通了不该再试备用")

    def test_local_path_has_its_own_source_table(self):
        """本机那条还是 `SPEED_SOURCES`（中科 1 路 → 清华 4 路）。

        两张表不能合并：同一个站在两台机器上的最优并发不同，硬合并会有
        一边永远吃亏（中科对本机 4 路会吃 429）。
        """
        with mock.patch.object(act, "_download_many",
                               return_value=(812.0, 12.0, 0, 812.0)) as dl:
            mbps, _why, _down, src = act._wan_probe(None, via_router=False)
        self.assertEqual(mbps, 812.0)
        self.assertEqual(src, "本机")
        self.assertEqual(dl.call_args[0][0], act.SPEED_SOURCES[0][0])


class TestSpeedWanFlow(unittest.TestCase):
    """`speed_wan` 的两条路：先路由器，ssh 不通才本机兜底。"""

    def _run(self, probe):
        with mock.patch.object(act, "_wan_probe", side_effect=probe), \
                mock.patch.object(act, "Task"), \
                contextlib.redirect_stdout(io.StringIO()) as buf:
            act.speed_wan(worker=True)
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def test_router_down_falls_back_to_local(self):
        calls = []

        def probe(task, via_router):
            calls.append(via_router)
            if via_router:
                return None, "路由器不通：denied", True, ""
            return 812.0, "", False, "本机"

        out = self._run(probe)
        self.assertEqual(calls, [True, False], "没回落到本机")
        self.assertEqual(out["ok"], "1")
        self.assertEqual(out["big"], "812")
        self.assertEqual(out["msg"], "本机下行 · 12s")

    def test_wan_down_does_not_fall_back(self):
        """路由器连得上、但下载不通 = 宽带真断了。

        这时候再让本机拉同一个 URL 只是多等 12 秒，而且大概率也失败。
        """
        calls = []

        def probe(task, via_router):
            calls.append(via_router)
            return None, "超时", False, ""

        out = self._run(probe)
        self.assertEqual(calls, [True], "宽带不通不该再跑一遍本机")
        self.assertEqual(out["ok"], "0")
        self.assertEqual(out["msg"], "下载不通")

    def test_success_names_the_winning_source(self):
        """结果文案说明这一格是谁测的 —— 两个源差 30%，看数的人得知情。"""
        out = self._run(lambda task, via_router: (1647.0, "", False, "移动"))
        self.assertEqual(out["ok"], "1")
        self.assertEqual(out["msg"], "移动下行 · 12s")
        self.assertEqual(out["big"], "1647")

    def test_ustc_result_says_ustc(self):
        out = self._run(lambda task, via_router: (1249.0, "", False, "中科"))
        self.assertEqual(out["msg"], "中科下行 · 12s")

    def test_source_label_fits_the_hud(self):
        """第一行只有 142px。四个字换四个字，宽度不变。"""
        from panel.widgets.hud import _width
        for name in ("移动", "中科", "本机"):
            self.assertLess(_width("%s下行 · 12s" % name) * 16, 142,
                            "%s下行 在条屏第一行会换行" % name)


if __name__ == "__main__":
    unittest.main()
