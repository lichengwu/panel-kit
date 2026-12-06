"""K2「清理」的回归测试。**全程不删任何文件**（除了测试自己造的临时文件）。

为什么这组测试必须存在
----------------------
K2 是这块面板上**唯一会删东西**的按键。v59 起它不再自己删，而是调
`~/.local/bin/mac-clean`（白名单模型）。于是安全性变成了两个问题：

  1. **交给它之前有没有传对参数。** 六个档位点没点全、`--permanent` 有没有
     带上、`--all` / `--mole-clean` 有没有被误加进来（那一档要重扫 mole
     清单，实测 171 秒换 136 KB）、那些"删了要重下"的档位（镜像 /
     dev-caches / node_modules）有没有混进来 —— 这一组把那次调用钉死。
  2. **mac-clean 的判断本身有没有松。** 它不在本仓库里，但我们靠它删文件，
     所以 `TestMacCleanPolicy` 直接加载那个脚本、拿几条真实路径问它
     `classify()`：废纸篓、Application Support、系统目录必须回 None。
     脚本哪天把白名单放宽了，这里会先红。

第三件事是"读回来"：mac-clean 用 JSON 报结果，面板要把 `total_freed_bytes`
和各项 `items` 翻成条屏那两行。解析错了不会报错，只会让屏上写个假数字——
所以每种畸形输入（空文件、非 JSON、只有告警行）都有一条测试。

历史：2026-11-21 踩过的两个真坑（mole 把 `~/.Trash` 列进 `User essentials`、
清单的行会出现在分区标题之前）随着旧实现一起删掉了；它们现在由
`TestMacCleanPolicy` 从另一个角度守着——不按分区、只按路径白名单。
"""
from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

_spec = importlib.util.spec_from_file_location(
    "act", os.path.join(ROOT, "scripts", "act.py"))
act = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(act)

#: 真机跑过一次的 JSON（2026-11-29 16:28），字段与量级都照抄。
SAMPLE = {
    "timestamp": "2026-11-29T16:28:47",
    "dry_run": False,
    "total_freed_bytes": 5034929098,
    "total_freed_human": "4.7GB",
    "disk_avail_before": 65811599360,
    "disk_avail_after": 68546990080,
    "results": [
        {"category": "docker", "mode": "delete", "freed": "4.7GB", "items": 1,
         "errors": [], "note": "build cache 已清"},
        {"category": "caches", "mode": "delete", "freed": "0B", "items": 2,
         "errors": [], "note": "Espressif、manus-updater"},
        {"category": "traces", "mode": "delete", "freed": "3.2MB", "items": 3,
         "errors": [], "note": ">14 天，剩余 714 个"},
        {"category": "mole-clean", "mode": "delete", "freed": "7.3KB", "items": 2,
         "errors": [], "note": "直删 2/2 项（safe 档）"},
    ],
    "errors": [],
}


def _tmpdir() -> str:
    d = tempfile.mkdtemp(prefix="n4-clean-test-")
    return d


class Temp(unittest.TestCase):
    """把 act 的三个状态文件都指到临时目录，测试之间互不影响。"""

    def setUp(self):
        self.dir = _tmpdir()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.result = os.path.join(self.dir, "clean-result.json")
        self.err = os.path.join(self.dir, "clean-result.err")
        self.pid = os.path.join(self.dir, "clean.pid")
        self.tasks = os.path.join(self.dir, "tasks.json")
        for name, path in (("CLEAN_RESULT", self.result),
                           ("CLEAN_ERR", self.err),
                           ("CLEAN_PID", self.pid),
                           ("TASKS_FILE", self.tasks),
                           ("ACT_LOG", os.path.join(self.dir, "act.log")),
                           ("CACHE", self.dir)):
            patcher = mock.patch.object(act, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, path: str, text: str) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def frame(self) -> dict:
        try:
            with open(self.tasks, encoding="utf-8") as fh:
                return json.load(fh).get("clean") or {}
        except (OSError, ValueError):
            return {}


class TestInvocation(unittest.TestCase):
    """传给 mac-clean 的参数。**这一组是"别把面板变成误删键"的底线。**"""

    def test_uses_explicit_safe_tiers(self):
        """六个档位一个个点名，**故意不用 `--all`**。

        `--all` 多出来的那一档是 `--mole-clean`，它依赖 mole 的候选清单；
        清单过期要重扫，而 mole 的"项目缓存"扫描会走到 `~/Library/CloudStorage`
        和 NFS/SMB 挂载（`~/.config/mole/purge_paths` 里写着）。

        2026-11-29 同一台机器上量到的两个数：

            --all（含 mole 档）        171 s    136 KB
            显式六档（不含 mole 档）    2.3 s    2.1 GB

        **按一下清磁盘的键不能有 5 分钟的尾巴。** 这条测试钉的就是"别哪天
        图省事换回 --all"。
        """
        for flag in ("--docker", "--caches", "--traces", "--logs",
                     "--backups", "--purge-trash"):
            self.assertIn(flag, act.MAC_CLEAN_ARGS)
        self.assertNotIn("--all", act.MAC_CLEAN_ARGS,
                         "--all 会带上 --mole-clean，那档要重扫 mole 清单")
        self.assertNotIn("--mole-clean", act.MAC_CLEAN_ARGS)
        self.assertIn("-y", act.MAC_CLEAN_ARGS, "不带 -y 是 dry-run，按了白按")

    def test_permanent_so_space_is_really_freed(self):
        """`--permanent` 不能省。

        默认走废纸篓，而废纸篓和源同卷——搬进去 `df` 一点不变。2026-11-21
        实测清 3.8G、`df` 前后都是 61Gi。按一下不释放空间的键等于骗人。
        """
        self.assertIn("--permanent", act.MAC_CLEAN_ARGS)

    def test_json_for_machine_output(self):
        self.assertIn("--json", act.MAC_CLEAN_ARGS,
                      "不解析 JSON 就只能靠切人话文案")

    def test_risky_flags_stay_out(self):
        """危险档位只许人在终端点名，面板这一下永远不带。

        这三条不是"顺手加上也无所谓"：
          --docker-images-all  删掉所有未被运行容器引用的镜像（误删过 1.6G）
          --dev-caches         删项目里的构建中间物，删了要重编
          --mole-purge         删 node_modules，删了要重装，很慢
        """
        for bad in ("--docker-images", "--docker-images-all",
                    "--dev-caches", "--mole-purge", "--playwright"):
            self.assertNotIn(bad, act.MAC_CLEAN_ARGS, "面板不该带 %s" % bad)

    def test_absolute_path(self):
        """Companion 的 exec 不经过登录 shell，`~` 不展开。"""
        self.assertTrue(os.path.isabs(act.MAC_CLEAN))
        self.assertTrue(act.MAC_CLEAN.endswith("/.local/bin/mac-clean"))


class TestCleanRead(Temp):
    """把 mac-clean 的 JSON 翻成条屏要的三个数。"""

    def test_happy_path(self):
        self.write(self.result, json.dumps(SAMPLE))
        got = act._clean_read()
        self.assertEqual(got["freed"], 5034929098)
        self.assertEqual(got["items"], 1 + 2 + 3 + 2, "items 要跨类别求和")
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["ts"], "11-29 16:28",
                         "`2026-11-29T16:28:47` 要切成条屏的月-日 时:分")

    def test_missing_file(self):
        self.assertEqual(act._clean_read(), {})

    def test_not_json(self):
        self.write(self.result, "Traceback (most recent call last):\n  ...\n")
        self.assertEqual(act._clean_read(), {}, "解析不出来就返回空，不能抛")

    def test_empty_file(self):
        self.write(self.result, "")
        self.assertEqual(act._clean_read(), {})

    def test_warning_before_json_is_tolerated(self):
        """mac-clean 起手可能打一行告警。从第一个 `{` 开始解才对。"""
        self.write(self.result, "warning: something\n" + json.dumps(SAMPLE))
        self.assertEqual(act._clean_read()["freed"], 5034929098)

    def test_unrelated_json_rejected(self):
        """没有 `total_freed_bytes` 的 JSON 不是我们的结果。"""
        self.write(self.result, json.dumps({"hello": "world"}))
        self.assertEqual(act._clean_read(), {})

    def test_items_defaults_to_zero(self):
        payload = dict(SAMPLE)
        del payload["results"]
        self.write(self.result, json.dumps(payload))
        got = act._clean_read()
        self.assertEqual(got["items"], 0)
        self.assertEqual(got["freed"], 5034929098)


class TestCleanPhase(Temp):
    """跑着的时候条屏①写什么。**只是估计**，但不能写成确定的进度。"""

    def test_early(self):
        self.assertIn("清理中", act._clean_phase(1))

    def test_mid(self):
        self.assertIn("清缓存", act._clean_phase(12))

    def test_late_is_docker_prune(self):
        """30 秒还没完，只可能是 docker 在啃一个大构建缓存。

        以前这里断言的是 `mole`——那是 `--all` 时代的事。现在不带 mole 档，
        慢下来只剩 docker 一种可能，写错就说明参数又变回去了。
        """
        self.assertIn("docker", act._clean_phase(40))

    def test_always_carries_seconds(self):
        for t in (0, 9, 30):
            with self.subTest(t=t):
                self.assertIn("s", act._clean_phase(t))


class TestBeat(unittest.TestCase):
    """心跳：判断「写帧的人还在不在」。

    这条判据是为了修一个实际踩到的坑：mac-clean 还活着、worker 却没了，
    屏上那盏黄灯就一直转，人以为键坏了。有了它，下一次按下能补一个 worker。
    **判错了的代价不对称**：误判成"死了"只是多起一个 worker（锁会挡住），
    漏判则是永久卡住——所以宁可敏感一点。
    """

    def _stale(self, frame, limit=8.0):
        with mock.patch.object(act, "task_of", return_value=frame):
            return act._beat_stale("clean", limit)

    def test_fresh_beat_is_alive(self):
        self.assertFalse(self._stale({"state": "running", "beat": time.time()}))

    def test_old_beat_is_dead(self):
        self.assertTrue(self._stale({"state": "running",
                                     "beat": time.time() - 30}))

    def test_done_frame_is_not_stale(self):
        """收尾的帧不需要心跳——它本来就不"还在跑"。"""
        self.assertFalse(self._stale({"state": "done",
                                      "beat": time.time() - 999}))

    def test_missing_beat_is_upgrade_leftover(self):
        """升级前写的帧没有 `beat` 字段，同样要补一个 worker 接手。"""
        self.assertTrue(self._stale({"state": "running", "ts": "⠋ 3s"}))

    def test_worker_writes_beat(self):
        """`Task.tick` 必须写 `beat`，否则上面那条判据永远成立。"""
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(act, "CACHE", tmp), \
                    mock.patch.object(act, "TASKS_FILE",
                                      os.path.join(tmp, "t.json")), \
                    mock.patch.object(act, "TASKS_LOCK",
                                      os.path.join(tmp, "t.lock")):
                frame = act.Task("clean", "清理中", unit="").tick()
        self.assertIsInstance(frame.get("beat"), int)
        self.assertLess(abs(frame["beat"] - time.time()), 3)


class TestCleanWorker(Temp):
    """worker：等它跑完 → 读 JSON → 写任务帧。"""

    def _run(self, running):
        # `_clean_running` 决定循环还转不转；`sleep` 打掉免得测试真等 1 秒。
        with mock.patch.object(act, "_clean_running", side_effect=running), \
                mock.patch.object(act.time, "sleep"), \
                contextlib.redirect_stdout(io.StringIO()) as buf:
            rc = act._clean_worker()
        return rc, buf.getvalue()

    def test_done_frame(self):
        self.write(self.result, json.dumps(SAMPLE))
        rc, out = self._run([True, False])
        self.assertEqual(rc, 0)
        frame = self.frame()
        self.assertEqual(frame["ok"], "1")
        self.assertEqual(frame["items"], "8")
        self.assertEqual(frame["freed"], "5.03G", "条屏①要紧凑写法")
        self.assertEqual(frame["msg"], "已删 8 项")
        self.assertIn('"ok": "1"', out)

    def test_no_result_is_failure(self):
        """没有 JSON 就是没跑成。事故现场只有 stderr 最后一行。"""
        self.write(self.err, "mac-clean: 参数不认识\n")
        rc, out = self._run([False])
        self.assertEqual(rc, 0)
        frame = self.frame()
        self.assertEqual(frame["ok"], "0")
        self.assertIn("参数不认识", frame["msg"])
        self.assertIn('"ok": "0"', out)

    def test_failure_without_stderr_still_says_something(self):
        self._run([False])
        frame = self.frame()
        self.assertEqual(frame["ok"], "0")
        self.assertTrue(frame["msg"], "失败也要有一句话，不能空白")

    def test_all_failed_is_red(self):
        """全部删失败：items=0、errors 非空 → 红灯，且不能说"没有可清的"。"""
        payload = dict(SAMPLE, total_freed_bytes=0,
                       results=[{"category": "caches", "items": 0, "freed": "0B",
                                 "errors": [], "note": ""}],
                       errors=["/home/user/Library/Caches/Dia: Permission denied"])
        self.write(self.result, json.dumps(payload))
        self._run([False])
        frame = self.frame()
        self.assertEqual(frame["ok"], "0")
        self.assertIn("失败", frame["msg"])
        self.assertNotIn("没有可清", frame["msg"])

    def test_nothing_to_clean_is_green(self):
        payload = dict(SAMPLE, total_freed_bytes=0, results=[], errors=[])
        self.write(self.result, json.dumps(payload))
        self._run([False])
        frame = self.frame()
        self.assertEqual(frame["ok"], "1")
        self.assertEqual(frame["msg"], "没有可清的")
        # `items` 空串不是"漏写"：条屏的分支判据是 `length(items) > 0`，
        # 写 `"0"` 会在屏上留一条「删0项·省0B」，占掉磁盘余量那一行。
        self.assertEqual(frame["items"], "",
                         "0 项要写空串，让条屏回落到余量/总量")

    def test_timeout_kills_and_reports(self):
        with mock.patch.object(act, "CLEAN_TIMEOUT", 0), \
                mock.patch.object(act, "_clean_running", return_value=True), \
                mock.patch.object(act, "_clean_kill") as kill, \
                mock.patch.object(act.time, "sleep"), \
                contextlib.redirect_stdout(io.StringIO()):
            act._clean_worker()
        kill.assert_called_once()
        frame = self.frame()
        self.assertEqual(frame["ok"], "0")
        self.assertIn("超时", frame["msg"])


@unittest.skipUnless(sys.platform == "darwin", "mac-clean / 前台清理是 macOS 专属")
class TestCleanRunForeground(Temp):
    """前台只负责起任务：立即返回、不叠加、起不来要说。"""

    def _call(self):
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            rc = act.clean_run()
        return rc, json.loads(buf.getvalue().strip().splitlines()[-1])

    def test_starts_and_returns_immediately(self):
        with mock.patch.object(act, "_clean_running", return_value=False), \
                mock.patch.object(act, "_clean_start", return_value=4242), \
                mock.patch.object(act, "spawn") as spawn:
            rc, out = self._call()
        self.assertEqual(rc, 0)
        self.assertEqual(out["ok"], "3", "还在跑：黄灯")
        spawn.assert_called_once_with(["clean", "run"])
        self.assertEqual(self.frame()["ok"], "3")

    def test_missing_script_fails_loudly(self):
        with mock.patch.object(act, "MAC_CLEAN", "/nonexistent/mac-clean"):
            rc, out = self._call()
        self.assertEqual(out["ok"], "0")
        self.assertIn("mac-clean", out["msg"])

    def test_second_press_does_not_start_another(self):
        """两轮 prune 撞在一起会 `resource busy`，条屏也会被两个 worker 抢写。"""
        with mock.patch.object(act, "_clean_running", return_value=True), \
                mock.patch.object(act, "_clean_start") as start, \
                mock.patch.object(act, "spawn") as spawn:
            rc, out = self._call()
        start.assert_not_called()
        spawn.assert_not_called()
        self.assertEqual(out["ok"], "3")

    def test_start_failure_clears_running_lamp(self):
        with mock.patch.object(act, "_clean_running", return_value=False), \
                mock.patch.object(act, "_clean_start", side_effect=OSError("nope")):
            rc, out = self._call()
        self.assertEqual(out["ok"], "0")
        self.assertEqual(self.frame()["ok"], "0",
                         "起不来必须把黄灯改成红灯，否则永远转")


class TestMacCleanPolicy(unittest.TestCase):
    """mac-clean 自己的白名单有没有松。**跳过条件：这台机器没装它。**

    它不在本仓库里，但按一下 K2 删什么完全由它决定。所以拿几条真实形态的
    路径问它的 `classify()`：该 safe 的必须 safe，该 None 的一个都不许漏。
    """

    @classmethod
    def setUpClass(cls):
        path = os.path.expanduser("~/.local/bin/mac-clean")
        if not os.path.exists(path):
            raise unittest.SkipTest("没装 mac-clean")
        # **不能用 spec_from_file_location**：这个文件没有 `.py` 后缀，
        # 它推断不出 loader，返回的 spec 是 None。显式给 SourceFileLoader。
        loader = importlib.machinery.SourceFileLoader("mac_clean_script", path)
        spec = importlib.util.spec_from_loader("mac_clean_script", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        cls.mc = mod
        cls.home = os.path.expanduser("~")

    def p(self, *parts):
        return os.path.join(self.home, *parts)

    def test_caches_are_safe(self):
        self.assertEqual(self.mc.classify(self.p("Library", "Caches", "Dia")), "safe")
        self.assertEqual(self.mc.classify(self.p("Library", "Logs", "x", "y.log")),
                         "safe")

    def test_trash_is_never_safe(self):
        """废纸篓归 `--purge-trash` 专管，不能当成普通缓存直删。"""
        self.assertIsNone(self.mc.classify(self.p(".Trash", "leftover")))

    def test_application_support_is_never_safe(self):
        """应用数据不是缓存（输入法词库、插件配置都在里面）。"""
        self.assertIsNone(self.mc.classify(
            self.p("Library", "Application Support", "WeType", "x")))

    def test_system_and_projects_are_out(self):
        self.assertIsNone(self.mc.classify("/System/Library/Caches/x"))
        self.assertIsNone(self.mc.classify(self.p("Codes", "proj", "src")))
        self.assertIsNone(self.mc.classify(self.p("Documents", "a.txt")))

    def test_playwright_is_excepted(self):
        """`tools/cdp.py` 靠它截图，删了要重下几百 MB。"""
        self.assertIsNone(self.mc.classify(
            self.p("Library", "Caches", "ms-playwright", "chromium")))

    def test_dev_cache_is_dev_not_safe(self):
        """`__pycache__` 是 DEV 档：删了要重编，`--all` 不含。"""
        self.assertEqual(self.mc.classify(self.p("Codes", "p", "__pycache__")),
                         "dev")


class TestHumanUnits(unittest.TestCase):
    """字节数 → 单位。**不是永远 GB。**

    2026-11-21 用户指出：`0.70 GB`、`0.01 GB` 这种读数看不出量级，小的
    全变成 `0.01`。条屏大字只有一行，选错单位等于白占。
    """

    CASES = [
        (3_400_000_000, "3.40 GB"),
        (10_000_000_000, "10.0 GB"),      # ≥10G 收成一位小数，两位是假精度
        (776_000_000, "776 MB"),
        (135_000_000, "135 MB"),
        (5_800_000, "5.8 MB"),
        (1_000_000, "1.0 MB"),
        (374_000, "374 KB"),
        (1_000, "1 KB"),
        (512, "512 B"),
        (0, "0 B"),
    ]

    def test_unit_boundaries(self):
        for n, want in self.CASES:
            with self.subTest(n=n):
                self.assertEqual(act._human(n), want)

    def test_never_returns_fake_precision_gb(self):
        """小于 1 GB 的**绝不**写成 `0.xx GB`——那是这次要修的具体毛病。"""
        for n in (1_000, 999_999, 135_000_000, 776_000_000, 999_999_999):
            with self.subTest(n=n):
                s = act._human(n)
                self.assertNotIn("GB", s, "小于 1G 不该用 GB：%s" % s)
                self.assertNotEqual(s, "0.00 GB")

    def test_large_keeps_two_decimals(self):
        """1–10 GB 之间两位小数是真的（`1.05 GB` 的差别有意义）。"""
        self.assertEqual(act._human(1_050_000_000), "1.05 GB")

    def test_compact_drops_unit_b(self):
        """条屏①用紧凑写法：`5.03G` / `999M` / `189K` / `512`。"""
        for n, want in ((5_034_929_098, "5.03G"), (999_000_000, "999M"),
                        (189_000, "189K"), (512, "512"), (0, "0B")):
            with self.subTest(n=n):
                self.assertEqual(act._compact(n), want)


class TestMessageSaysDeleted(unittest.TestCase):
    """文案必须说「已删」。**这是真删路径**，说"可删"会让人以为按了没反应。

    2026-11-21 用户看到「200 项可删」就是这么问的。
    """

    def test_run_path_says_deleted(self):
        import inspect
        src = inspect.getsource(act.clean_run) + inspect.getsource(act._clean_worker)
        self.assertIn("已删", src)
        self.assertNotIn("项可删", src, "clean_run 不该出现「可删」——它是真删路径")


class TestHudLineWidth(unittest.TestCase):
    """条屏①小字的宽度上限。**超了就换行，屏上会挤成两行。**

    可用宽度 142px（屏内宽 160，右上角那颗灯让出 18）。这个数字不是拍
    出来的：`panel/widgets/hud.py` 的 `INNER_W` 和 `_top_width` 决定，
    而下面这些文案是场景里实际会出现的形态。

    2026-11-21 实测踩到：`删200项·省3.19 GB` 是 146.6px，超一格。
    修法不是缩字号（那会让同一位置的字随数据跳动），而是把节省量的单位
    写成紧凑形式（`3.19G`），改完 132px。
    """

    #: (状态说明, 实际文案)。文案必须和 `mac/scene.py::_clean` 里一致。
    CASES = [
        ("平时", "余56.3G·总228G"),
        ("清理中", "清理中 · 12s"),
        ("清理中·扫清单", "mole 清单 · 91s"),
        ("清完·小量", "删5项·省189K"),
        ("清完·中量", "删8项·省5.03G"),
        ("清完·放大", "删999项·省999M"),
    ]

    LIMIT = 142.0

    def test_all_states_fit(self):
        from panel.widgets.hud import _width
        for name, text in self.CASES:
            with self.subTest(state=name):
                px = _width(text) * 16
                self.assertLessEqual(
                    px, self.LIMIT,
                    "「%s」宽 %.1fpx，超过 %s（会换行）：%s"
                    % (name, px, self.LIMIT, text))

    def test_worst_case_has_margin(self):
        """最坏情况要留余量，不能卡在 141.9 这种贴着上限的位置。"""
        from panel.widgets.hud import _width
        worst = max(_width(text) * 16 for text in (c[1] for c in self.CASES))
        self.assertLess(worst, self.LIMIT * 0.95,
                        "最坏 %.1fpx 太贴近上限，留点余量" % worst)


class TestK2StripRoles(unittest.TestCase):
    """K2 条屏三行的分工**不能串**。

    2026-11-21 上机踩到：`bottom` 和 `top` 共用了 `done_line`，于是清完
    之后①和③都写「删5项·省189K」——同一个结果重复两行，而字符条和日期
    被挤没了。①说结果、③说磁盘和时间，这是两件事。
    """

    def _src(self):
        import inspect
        from panel.scenes.host.scene import Host
        return inspect.getsource(Host._clean)

    def test_line_three_is_bar_not_text(self):
        """③ 不再有文字层，整行给条（v48）。"""
        src = self._src()
        self.assertIn('bottom="",', src, "③ 的文字应该清空")
        # ③ 挂上磁盘条：用的是**手写的纯取值表达式**，不是 `r("dsk")`
        # （后者带 `|| '–'`，见下面 TestK2Bar 那段实测记录）。
        self.assertIn("bar=(E.raw(", src, "③ 应该挂上磁盘条")
        # ① 仍然负责结果文案
        top_seg = src[src.index("top = E.raw("):]
        top_seg = top_seg[:top_seg.index("# ③")]
        self.assertIn("done_line", top_seg, "① 才是结果文案的位置")


class TestK2Bar(unittest.TestCase):
    """K2 第三行是**整根实心条**，不是字符条、不带日期。

    2026-11-21 用户：「日期都去掉，就变成一整个进度条得了，用颜色表示」，
    并明确「不要用那种点点点的样式」。所以：

      · ③ 不再有 `bottom` 文字（日期没了）
      · 条是两条 box（轨道 + 填充），不是 `bar_text` 的块字符
      · 填充宽度绑 `dsk`，是个表达式
    """

    def _strip(self):
        from panel.core.build import assemble
        from panel.scenes import SCENES
        p = assemble(SCENES)
        s = [x for x in p.screens if x.name == "HOST"][0]
        return p.controls[s.slots[(2, 1)]].style.build()["layers"]

    def test_uses_box_layers_not_characters(self):
        ids = [l.get("id") for l in self._strip()]
        self.assertIn("bar-track", ids, "要有轨道")
        self.assertIn("bar-fill", ids, "要有填充")
        boxes = [l for l in self._strip() if l.get("type") == "box"]
        self.assertGreaterEqual(len(boxes), 3, "底色 + 轨道 + 填充")

    def test_no_block_characters_left(self):
        """块字符条（█/　）不该出现在这条条屏上——那是"点点点"。"""
        for l in self._strip():
            if l.get("type") == "text":
                val = str((l.get("text") or {}).get("value", ""))
                self.assertNotIn("█", val, "还有块字符：%s" % l.get("id"))

    def test_no_date_text(self):
        """③ 不再写「上次 11-21」——日期影响展示（用户原话）。"""
        for l in self._strip():
            if l.get("type") == "text" and l.get("id") == "bottom":
                self.fail("还有 bottom 文字层，日期没去掉")

    def test_fill_width_is_expression(self):
        """填充宽度必须绑数据，不能写死。

        这是关键：box 的 `width` 是**唯一**被验证过会求值的几何表达式
        （`color` 和 `enabled` 的表达式都不生效，见 hud.py 的实测记录）。
        """
        fill = [l for l in self._strip() if l.get("id") == "bar-fill"]
        self.assertEqual(len(fill), 1, "只该有一层填充")
        self.assertTrue(fill[0]["width"]["isExpression"],
                        "填充宽度写死了，不会随磁盘占用变")
        expr = str(fill[0]["width"]["value"])
        self.assertIn("$.dsk", expr, "宽度要绑磁盘占用")
        # **不能有 `|| '–'` 兜底，也不能包 parseFloat/double/Math.**
        #
        # 2026-11-21 连试七种写法才定下来，每种都真上屏看过：
        #   parseFloat(dsk) / double(dsk) / Math.min(...) / x/100*100
        #   / join(...) || '–'   → 全部静默回落到 100%（条永远满）
        #   join(jsonpath(x), '') 纯取值 → 77% 正确
        # 失败是静默的：不报错、不报 0，报满。所以这里把"不许出现什么"
        # 也钉住，光断言"是表达式"挡不住这个坑。
        for bad in ("parseFloat", "double(", "Math.", "||"):
            self.assertNotIn(bad, expr,
                             "宽度表达式里不能有 %r，会让求值失败回落成满格"
                             % bad)

    def test_track_is_static(self):
        """轨道是满宽的常量，不该是表达式（它不变）。"""
        track = [l for l in self._strip() if l.get("id") == "bar-track"][0]
        self.assertFalse(track["width"]["isExpression"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
