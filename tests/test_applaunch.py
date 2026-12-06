"""`panel/core/applaunch.py` 的回归测试。**不启动真 App。**

跑法：
    python3 -m unittest discover -s tests -v
    python3 tests/test_applaunch.py          # 单跑这个文件

为什么用 unittest 而不是 pytest：这台机器上 pytest 没装，而 `pip install`
要走网（和 `tools/cdp.py` 不用 playwright 同一条理由）。标准库够用。

这些测试守的是 2026-11-21 那次黑屏的根因（`ELECTRON_RUN_AS_NODE=1` 让
Companion 变成 Node 解释器）以及**修它时我自己踩的三个 pgrep 坑**。
真起 App 的验证在 `scripts/drill-poisoned-env.sh`（显式演练，不进自动化）。

分两类：
  纯函数（clean_env / open_command / poisoned / explain）—— 直接断言
  进程判据（_processes）—— 喂假的 `ps` 输出，断言不被自匹配/宿主/正则骗到
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.core import applaunch as al                     # noqa: E402


class TestCleanEnv(unittest.TestCase):
    """清环境：只清那两个变量，别的一个都不动。"""

    def test_strips_both_poison_vars(self):
        env = {"ELECTRON_RUN_AS_NODE": "1", "NODE_OPTIONS": "--require=x.cjs",
               "PATH": "/usr/bin", "HOME": "/home/user"}
        got = al.clean_env(env)
        self.assertNotIn("ELECTRON_RUN_AS_NODE", got)
        self.assertNotIn("NODE_OPTIONS", got)

    def test_keeps_everything_else(self):
        """PATH / HOME 必须留着——open 和 App 自己要靠它们。"""
        env = {"ELECTRON_RUN_AS_NODE": "1", "PATH": "/usr/bin",
               "HOME": "/home/user", "LANG": "zh_CN.UTF-8"}
        got = al.clean_env(env)
        self.assertEqual(got["PATH"], "/usr/bin")
        self.assertEqual(got["HOME"], "/home/user")
        self.assertEqual(got["LANG"], "zh_CN.UTF-8")

    def test_does_not_mutate_caller(self):
        """**不能改调用者的环境**：宿主自己还需要那两个变量。"""
        env = {"ELECTRON_RUN_AS_NODE": "1", "PATH": "/usr/bin"}
        al.clean_env(env)
        self.assertEqual(env["ELECTRON_RUN_AS_NODE"], "1")

    def test_does_not_mutate_os_environ(self):
        before = dict(os.environ)
        al.clean_env()
        self.assertEqual(dict(os.environ), before)

    def test_clean_env_is_idempotent(self):
        env = {"ELECTRON_RUN_AS_NODE": "1", "NODE_OPTIONS": "x", "PATH": "/bin"}
        once = al.clean_env(env)
        self.assertEqual(al.clean_env(once), once)

    def test_already_clean_env_unchanged(self):
        env = {"PATH": "/usr/bin", "HOME": "/home/user"}
        self.assertEqual(al.clean_env(env), env)


class TestPoisoned(unittest.TestCase):
    """报告环境脏在哪。失败归因要用它。"""

    def test_reports_both(self):
        got = al.poisoned({"ELECTRON_RUN_AS_NODE": "1", "NODE_OPTIONS": "x"})
        self.assertEqual(set(got), {"ELECTRON_RUN_AS_NODE", "NODE_OPTIONS"})

    def test_reports_only_electron(self):
        self.assertEqual(al.poisoned({"ELECTRON_RUN_AS_NODE": "1"}),
                         ["ELECTRON_RUN_AS_NODE"])

    def test_clean_env_reports_nothing(self):
        self.assertEqual(al.poisoned({"PATH": "/bin"}), [])

    def test_empty_value_is_not_poison(self):
        """空串不算污染：Electron 看的是变量有没有值。

        `ELECTRON_RUN_AS_NODE=` 导出的是空串，不会触发 Node 模式。
        把它报成"脏"会让人去查一个不存在的问题。
        """
        self.assertEqual(al.poisoned({"ELECTRON_RUN_AS_NODE": ""}), [])


class TestOpenCommand(unittest.TestCase):
    """启动命令的形状。**这是修复的核心，形状错了修复就失效。**"""

    def test_uses_env_u_for_both_vars(self):
        cmd = al.open_command()
        self.assertIn("-u", cmd)
        for var in al.POISON_VARS:
            i = cmd.index(var)
            self.assertEqual(cmd[i - 1], "-u",
                             "%s 必须跟在 -u 后面" % var)

    def test_ends_with_open_a_companion(self):
        self.assertEqual(al.open_command()[-3:], ["open", "-a", "Companion"])

    def test_env_is_absolute_path(self):
        """`env` 必须绝对路径：宿主 PATH 前面塞了自己的 shim 目录，
        启动 App 不该经过任何 shim。"""
        self.assertTrue(os.path.isabs(al.open_command()[0]))

    def test_custom_app_name(self):
        self.assertEqual(al.open_command("Companion Beta")[-1], "Companion Beta")


class TestProcessDetection(unittest.TestCase):
    """进程判据。**三个 pgrep 坑各有一条测试守着。**

    喂假 `ps` 输出而不是真起 App：这些坑都是"匹配逻辑"的错，用文本就能复现，
    而且能在 CI / 无 GUI 环境里跑。
    """

    def _ps(self, lines):
        """造一份 `ps -eo pid,args` 输出。"""
        return "  PID ARGS\n" + "\n".join(lines) + "\n"

    def _run(self, ps_output):
        # returncode 必须给 0：_ps_output() 现在检查它，只给 stdout 会被
        # 判成"探针失败"（2026-11-21 加降级检测时这 4 条测试就是这么挂的）。
        fake = mock.Mock(stdout=ps_output, returncode=0)
        with mock.patch.object(al.subprocess, "run", return_value=fake):
            return al._processes()

    def test_healthy_app_has_main_and_renderer(self):
        out = self._ps([
            "100 /Applications/Companion.app/Contents/MacOS/Companion",
            "101 /Applications/Companion.app/Contents/Frameworks/Companion Helper (Renderer).app/Contents/MacOS/Companion Helper (Renderer) --type=renderer --x=1",
        ])
        main, rend = self._run(out)
        self.assertEqual(main, [100])
        self.assertEqual(rend, [101])

    def test_node_mode_has_no_renderer(self):
        """Node 模式：主进程可能在，但**永远没有渲染进程**。

        这就是那次黑屏的形态——只看主进程会误判成"起来了"。
        """
        out = self._ps([
            "100 /Applications/Companion.app/Contents/MacOS/Companion -e console.log(1)",
        ])
        main, rend = self._run(out)
        self.assertEqual(main, [100])
        self.assertEqual(rend, [], "Node 模式不该被判成 App 模式")

    def test_pgrep_self_match_is_excluded(self):
        """坑 2：pgrep / 调用 shell 的命令行里含判据字符串。

        它们的第一个 token 不是 App 内的可执行文件，必须排掉。
        """
        out = self._ps([
            "200 pgrep -f /Applications/Companion.app/Contents/Frameworks --type=renderer",
            "201 /bin/zsh -c python3 -c 'check /Applications/Companion.app/ --type=renderer'",
        ])
        main, rend = self._run(out)
        self.assertEqual(main, [])
        self.assertEqual(rend, [], "自匹配必须排掉，否则判据永远为真")

    def test_host_electron_is_not_counted(self):
        """坑 3：HostApp 也是 Electron，也有 Helper (Renderer)。"""
        out = self._ps([
            "300 /Applications/HostApp.app/Contents/MacOS/HostApp",
            "301 /Applications/HostApp.app/Contents/Frameworks/HostApp Helper (Renderer).app/Contents/MacOS/HostApp Helper (Renderer) --type=renderer",
        ])
        main, rend = self._run(out)
        self.assertEqual(main, [])
        self.assertEqual(rend, [], "宿主的渲染进程不能算成 Companion 的")

    def test_literal_parens_need_no_regex(self):
        """坑 1：`(Renderer)` 里的括号是正则元字符。

        这里用子串匹配而非正则，所以字面括号天然安全。测试留着是为了
        防止有人"优化"成 pgrep -f 又踩回去。
        """
        out = self._ps([
            "100 /Applications/Companion.app/Contents/MacOS/Companion",
            "101 /Applications/Companion.app/Contents/Frameworks/Companion Helper (Renderer).app/Contents/MacOS/Companion Helper (Renderer) --type=renderer",
        ])
        self.assertEqual(self._run(out)[1], [101])

    def test_companion_own_node_children_are_not_main(self):
        """Companion **自己**会起 node 跑模块。

        所以"命令行里有 node"不能用来判断它变成了 Node 解释器；
        这些子进程也不该被数成主进程。
        """
        out = self._ps([
            "100 /Applications/Companion.app/Contents/MacOS/Companion",
            "110 /Applications/Companion.app/Contents/Resources/node-runtimes/node26/bin/node /x/mod.js",
        ])
        main, rend = self._run(out)
        self.assertEqual(main, [100], "node 子进程不是主进程")
        self.assertEqual(rend, [])

    def test_nothing_running(self):
        self.assertEqual(self._run(self._ps(["999 /usr/bin/vim notes.txt"])),
                         ([], []))

    def test_ps_failure_degrades_to_empty(self):
        """`ps` 跑不起来时返回空，而不是抛异常。

        自检不该因为探针自己坏了就把调用方（panel apply）搞崩。
        """
        with mock.patch.object(al.subprocess, "run",
                               side_effect=OSError("no ps")):
            self.assertEqual(al._processes(), ([], []))

    def test_ps_failure_is_reported_not_silenced(self):
        """**探不到 ≠ 没在跑。** 探针失败必须能被上层识别。

        2026-11-21 push 后复查踩到：受限 shell 里 `ps` 被拒绝执行
        （`operation not permitted: ps`），旧实现静默返回空，于是自检报
        "主进程=False 渲染进程=False"，而同时 HTTP 200、pgrep 数到 3 个进程。
        那看起来像"App 坏了但端口还开着"，会指使人去重启一个好着的 App。
        """
        with mock.patch.object(al.subprocess, "run",
                               side_effect=OSError("operation not permitted")):
            al._processes()
            self.assertTrue(al.probe_degraded(), "探针失败必须留痕")
            snap = al.snapshot()
        self.assertTrue(snap["probe_degraded"])
        self.assertFalse(snap["app_mode"], "判据不完整时不能宣称 App 模式正常")

    def test_degraded_explain_blames_the_probe(self):
        """降级时的说明要指向探针，不是指向 App 故障。"""
        msg = al.explain({"app_mode": False, "probe_degraded": True,
                          "main": False, "renderer": False,
                          "http": True, "http_detail": "HTTP 200"})
        self.assertIn("探针", msg)
        self.assertNotIn("ELECTRON_RUN_AS_NODE", msg,
                         "探针坏了不该甩锅给环境变量")

    def test_degraded_but_alive_is_acceptable(self):
        """探针降级 + HTTP 通 + pgrep 有 → **可接受**，别阻断部署。

        为什么重要：`wait_ready` 的调用方是 panel apply / repaint 门禁。
        若探针坏了就一律判失败，退出码 4 会让 **launchd 从此不再重画** ——
        一个探针的环境问题升级成面板停更。实测踩过（2026-11-21）。
        """
        with mock.patch.object(al.subprocess, "run",
                               side_effect=OSError("no ps")), \
             mock.patch.object(al, "http_ok", return_value=(True, "HTTP 200")), \
             mock.patch.object(al, "_pgrep_fallback", return_value=True):
            snap = al.snapshot()
        self.assertTrue(snap["acceptable"])
        self.assertFalse(snap["app_mode"], "仍不能宣称三层判据全过")
        self.assertTrue(snap["probe_degraded"], "必须留下降级标记")

    def test_degraded_and_dead_is_not_acceptable(self):
        """探针降级但 HTTP 也不通 → 不可接受（真可能挂了）。"""
        with mock.patch.object(al.subprocess, "run",
                               side_effect=OSError("no ps")), \
             mock.patch.object(al, "http_ok", return_value=(False, "URLError")), \
             mock.patch.object(al, "_pgrep_fallback", return_value=False):
            snap = al.snapshot()
        self.assertFalse(snap["acceptable"])

    def test_wait_ready_accepts_degraded_alive(self):
        """wait_ready 也要走退化判据，不能只看 app_mode。"""
        snap = {"app_mode": False, "acceptable": True, "probe_degraded": True}
        with mock.patch.object(al, "snapshot", return_value=snap):
            ok, _ = al.wait_ready(timeout=1)
        self.assertTrue(ok)

    def test_ps_nonzero_returncode_is_failure(self):
        """returncode 非 0 也算探针失败，不能拿空 stdout 当"没进程"。"""
        fake = mock.Mock(stdout="", returncode=1)
        with mock.patch.object(al.subprocess, "run", return_value=fake):
            self.assertIsNone(al._ps_output())

    def test_malformed_lines_skipped(self):
        out = self._ps(["garbage", "", "   ", "abc /Applications/Companion.app/Contents/MacOS/Companion"])
        main, rend = self._run(out)
        self.assertEqual(main, [], "pid 不是数字的行要跳过")
        self.assertEqual(rend, [])


class TestExplain(unittest.TestCase):
    """失败原因必须**可读且可区分**。

    那次黑屏查了一整轮，就是因为所有信号都长得一样（open 返回 0）。
    把"没起来"和"起来了但不是 App 模式"混成一句"启动失败"，等于把结论又丢掉。
    """

    def test_healthy(self):
        msg = al.explain({"app_mode": True, "http_detail": "HTTP 200"})
        self.assertIn("App 模式正常", msg)

    def test_node_mode_names_the_culprit(self):
        """主进程在、渲染进程没了 → 必须点名 ELECTRON_RUN_AS_NODE。"""
        msg = al.explain({"app_mode": False, "main": True,
                          "renderer": False, "http": False,
                          "http_detail": "URLError"})
        self.assertIn("ELECTRON_RUN_AS_NODE", msg)
        self.assertIn("渲染进程", msg)

    def test_not_running_points_to_incident_doc(self):
        msg = al.explain({"app_mode": False, "main": False,
                          "renderer": False, "http": False,
                          "http_detail": "URLError"})
        self.assertIn("incident-20261121", msg)

    def test_slow_start_is_not_called_broken(self):
        """进程齐了但 HTTP 还没通 → 说"可能还在初始化"，不说"坏了"。"""
        msg = al.explain({"app_mode": False, "main": True,
                          "renderer": True, "http": False,
                          "http_detail": "URLError"})
        self.assertIn("初始化", msg)


class TestSnapshot(unittest.TestCase):
    """体检的 app_mode 必须是三层**与**关系，不是任一为真。"""

    def _snap(self, main, rend, http):
        with mock.patch.object(al, "_processes",
                               return_value=([1] if main else [],
                                              [2] if rend else [])), \
             mock.patch.object(al, "http_ok", return_value=(http, "HTTP 200")), \
             mock.patch.object(al, "probe_degraded", return_value=False):
            return al.snapshot()

    def test_all_three_required(self):
        for main, rend, http, want in [
            (True, True, True, True),
            (True, True, False, False),   # 还在初始化
            (True, False, True, False),   # Node 模式（HTTP 可能是别的进程占着）
            (False, False, True, False),  # 端口被别的东西占了
            (False, False, False, False),
        ]:
            with self.subTest(main=main, renderer=rend, http=http):
                self.assertEqual(self._snap(main, rend, http)["app_mode"], want)


class TestWaitReady(unittest.TestCase):
    """等待逻辑：成功要早返回，超时要给最后一次体检。"""

    def test_returns_immediately_when_ready(self):
        good = {"app_mode": True, "main": True, "renderer": True, "http": True}
        with mock.patch.object(al, "snapshot", return_value=good) as m:
            ok, snap = al.wait_ready(timeout=5)
        self.assertTrue(ok)
        self.assertEqual(m.call_count, 1, "已就绪就不该再轮询")

    def test_times_out_and_returns_last_snapshot(self):
        bad = {"app_mode": False, "main": False, "renderer": False,
               "http": False, "http_detail": "URLError"}
        with mock.patch.object(al, "snapshot", return_value=bad), \
             mock.patch.object(al.time, "sleep"):
            ok, snap = al.wait_ready(timeout=0.2, poll=0.05)
        self.assertFalse(ok)
        self.assertIn("http_detail", snap, "超时要带回诊断信息")

    def test_becomes_ready_midway(self):
        bad = {"app_mode": False}
        good = {"app_mode": True}
        with mock.patch.object(al, "snapshot", side_effect=[bad, bad, good]), \
             mock.patch.object(al.time, "sleep"):
            ok, _ = al.wait_ready(timeout=10, poll=0.01)
        self.assertTrue(ok)


class TestNoBareLaunchSites(unittest.TestCase):
    """**防复发的守门测试**：仓库里不许再出现裸启动 Companion 的执行点。

    2026-11-21 那次只修了 2 处、漏了 6 处。这条测试让"漏一处"变成 CI 失败，
    而不是等下一次黑屏。

    只查执行点，不查注释/文案——文档里要能写"别裸 open -a Companion"。
    """

    #: 允许出现 open -a 的文件：唯一出处自己，以及这条测试（它要写判据字符串）。
    ALLOWED = {"panel/core/applaunch.py", "tests/test_applaunch.py"}

    def _python_exec_lines(self, src: str):
        """用 AST 找**真正的调用语句**，返回 `(行号, 源码行)`。

        为什么不用关键词过滤：第一版靠 "echo / print / 裸" 这些词排除文案，
        结果把 docstring 里的说明和测试自己的判据字符串都误报了。
        **判"是不是执行点"要交给语法，不要交给猜。**

        只认 `subprocess.run/Popen/call/check_call([... "open" ...])`、
        `os.system("… open -a …")`、`os.popen(…)` 这几种形状。
        """
        import ast
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return []
        lines = src.splitlines()
        hits = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = ""
            if isinstance(fn, ast.Attribute):
                name = fn.attr
            elif isinstance(fn, ast.Name):
                name = fn.id
            if name not in {"run", "Popen", "call", "check_call", "check_output",
                            "system", "popen"}:
                continue
            # 把这次调用的所有字符串常量拼起来看
            blob = " ".join(
                n.value for n in ast.walk(node)
                if isinstance(n, ast.Constant) and isinstance(n.value, str))
            if "open" in blob and "Companion" in blob and "env -u" not in blob:
                ln = node.lineno
                hits.append((ln, lines[ln - 1].strip() if ln <= len(lines) else ""))
        return hits

    def _shell_exec_lines(self, src: str):
        """shell 里的裸 `open -a Companion`。

        排除：注释行、`echo`/`printf` 文案、heredoc 里的说明文字。
        heredoc 用状态机跟一遍——`cat <<EOF … EOF` 之间的内容不是命令。
        """
        hits = []
        heredoc = None
        for lineno, line in enumerate(src.splitlines(), 1):
            stripped = line.strip()
            if heredoc is not None:
                if stripped == heredoc:
                    heredoc = None
                continue
            if "<<" in line:
                # cat <<EOF / cat <<'EOF' / <<-EOF
                import re
                m = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)", line)
                if m:
                    heredoc = m.group(1)
                    continue
            if stripped.startswith("#"):
                continue
            if "open -a Companion" not in line and \
               "open -a /Applications/Companion" not in line:
                continue
            if stripped.startswith(("echo", "printf")) or "env -u" in line:
                continue
            # 纯变量赋值（note="…open -a Companion…"）是文案不是执行。
            # 只认 `名=值` 且值里没有被命令替换/分号接出来的真命令。
            import re
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", stripped) \
               and "$(" not in stripped and "`" not in stripped \
               and ";" not in stripped and "&&" not in stripped:
                continue
            hits.append((lineno, stripped))
        return hits

    def test_all_launch_sites_go_through_applaunch(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        offenders = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames
                           if d not in {".git", "node_modules", "__pycache__",
                                        "docs"}]
            for fn in filenames:
                if not fn.endswith((".py", ".sh")):
                    continue
                path = os.path.join(dirpath, fn)
                rel = os.path.relpath(path, root)
                if rel in self.ALLOWED:
                    continue
                try:
                    with open(path, encoding="utf-8") as fh:
                        src = fh.read()
                except (OSError, UnicodeDecodeError):
                    continue
                hits = (self._python_exec_lines(src) if fn.endswith(".py")
                        else self._shell_exec_lines(src))
                for lineno, text in hits:
                    offenders.append("%s:%d %s" % (rel, lineno, text[:70]))
        self.assertEqual(offenders, [],
                         "这些点绕过了 applaunch，会被 ELECTRON_RUN_AS_NODE 坑到：\n  "
                         + "\n  ".join(offenders))

    def test_gate_actually_catches_a_bare_launch(self):
        """守门测试自己也要被验：喂一段裸启动，它必须报出来。

        不验这个的话，"测试通过"可能只是因为判据写松了什么都抓不到。
        """
        bad_py = 'import subprocess\nsubprocess.run(["open", "-a", "Companion"])\n'
        self.assertTrue(self._python_exec_lines(bad_py),
                        "裸 subprocess.run 应该被抓到")
        good_py = ('import subprocess\n'
                   'subprocess.run(["env", "-u", "ELECTRON_RUN_AS_NODE",'
                   ' "open", "-a", "Companion"])\n')
        self.assertEqual(self._python_exec_lines(good_py), [],
                         "走了 env -u 的不该报")
        self.assertTrue(self._shell_exec_lines("open -a Companion\n"))
        self.assertEqual(self._shell_exec_lines("# open -a Companion\n"), [])
        self.assertEqual(
            self._shell_exec_lines('echo "手动 open -a Companion"\n'), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)

class TestRepaintGate(unittest.TestCase):
    """守 `panel-repaint.sh` 的测试门禁本身。

    门禁是这条防线的**自动执行点**（launchd 每 5 分钟）。它一旦被改松或
    改错，前面 33 条测试就只在有人手动跑时才起作用——等于回到"靠自觉"。

    这里只查脚本形状，不真的跑 repaint（那会重启 Companion）。
    """

    def setUp(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "scripts", "panel-repaint.sh"),
                  encoding="utf-8") as fh:
            self.src = fh.read()

    def test_gate_runs_before_repaint(self):
        """门禁必须在真正动手**之前**——之后跑就晚了。

        v54 起动手的那一步从 `panel repaint`（重建 + 重启）换成了
        `scripts/tint.py`（只改色），锚点跟着改；"先测后用"这条规矩不变。
        """
        gate = self.src.find("unittest discover")
        run = self.src.find("ARGS=(--all")
        self.assertGreater(gate, 0, "门禁不见了")
        self.assertGreater(run, 0)
        self.assertLess(gate, run, "门禁必须在重画之前")

    def test_does_not_restart_companion(self):
        """这个脚本**不许**再重建面板或重启 App。

        v54 之前它每 5 分钟就可能重启一次（指纹一变就重建），那是"设备
        时不时自己重启"的根因。现在变色走 REST，重启只该发生在人主动
        `panel apply` 的时候。这条断言就是防止有人把老逻辑改回来。
        """
        for banned in ("panel repaint", "panel apply", "app_restart",
                       "killall Companion"):
            self.assertNotIn(
                banned, self.src,
                "panel-repaint.sh 里不该再出现 %r：染色走 tint.py，不重启" % banned)

    def test_gate_failure_exits_nonzero(self):
        """没过要 exit 1，不能继续往下走。"""
        idx = self.src.find("TEST_RC")
        self.assertGreater(idx, 0)
        block = self.src[idx:idx + 900]
        self.assertIn("exit 1", block, "门禁失败必须退出")

    def test_gate_failure_is_logged_with_guidance(self):
        """失败路径要有日志 + 排查指引，不能静默。

        静默失败的门禁比没有门禁更糟：人以为它在守着。
        """
        idx = self.src.find("TEST_RC")
        block = self.src[idx:idx + 1200]
        self.assertIn("log ", block)
        self.assertIn("unittest discover -s tests -v", block)
        self.assertIn("incident-20261121", block)

    def test_skip_switch_logs_a_warning(self):
        """绕过开关必须留痕。

        找的是**判断语句**那一处，不是头部注释里的说明——`find` 会先命中
        注释，那样断言的就是一段文档而不是代码（第一版就错在这）。
        """
        idx = self.src.find('if [ "${PANEL_SKIP_TESTS')
        self.assertGreater(idx, 0, "找不到跳过开关的判断语句")
        block = self.src[idx:idx + 300]
        self.assertIn("log ", block)

    def test_gate_uses_relative_start_dir(self):
        """不能加 `-t "$ROOT"`：系统 python 3.9 会因 tests/ 不是包而
        `ImportError: Start directory is not importable`，
        于是**门禁在正常路径下就失败**（实测踩过）。"""
        idx = self.src.find("unittest discover")
        line = self.src[idx:self.src.find("\n", idx)]
        self.assertIn("-s tests", line)
        self.assertNotIn("-t ", line)


class TestMeasureWrites(unittest.TestCase):
    """守 `tools/measure-writes.py` 的测量口径。

    这个工具的存在理由是一次**错误归因**：曾把磁盘写入推测成"1 秒轮询写
    SQLite"，实测（触发器全停用后写入不变）推翻了它。工具本身必须靠谱，
    否则下次又会拿错数据去优化。
    """

    def setUp(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sys.path.insert(0, os.path.join(root, "tools"))
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "measure_writes", os.path.join(root, "tools", "measure-writes.py"))
        self.mw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mw)

    def test_rusage_field_order(self):
        """字段顺序错了会读到别的字段。

        `diskio_byteswritten` 必须在 `logical_writes` **之前**，且两者之间
        恰好隔着 10 个 qos/时间字段。这是从 sys/resource.h 抄的，别凭记忆改。
        """
        f = self.mw._RUSAGE_FIELDS
        self.assertEqual(f[16], "diskio_bytesread")
        self.assertEqual(f[17], "diskio_byteswritten")
        self.assertEqual(f[27], "logical_writes")

    def test_process_role_anchors_on_app_dir(self):
        """判进程必须锚定 App 目录首 token，不能用子串。

        否则会撞上宿主 Electron 和调用方 shell（heredoc 内容进 ps）。
        """
        fake = ("  PID ARGS\n"
                "100 /Applications/Companion.app/Contents/MacOS/Companion\n"
                "101 /Applications/Companion.app/Contents/Frameworks/Companion Helper (Renderer).app/Contents/MacOS/x --type=renderer\n"
                "102 /Applications/Companion.app/Contents/Resources/node-runtimes/node26/bin/node x.js\n"
                "200 /Applications/HostApp.app/Contents/MacOS/HostApp --type=renderer\n"
                "201 /bin/zsh -c echo /Applications/Companion.app/Contents/MacOS/Companion\n")
        with mock.patch.object(self.mw.subprocess, "run",
                               return_value=mock.Mock(stdout=fake)):
            got = self.mw.processes()
        self.assertEqual(got.get(100), "主进程")
        self.assertEqual(got.get(101), "渲染")
        self.assertEqual(got.get(102), "node 模块运行时")
        self.assertNotIn(200, got, "宿主的进程不能算进来")
        self.assertNotIn(201, got, "调用方 shell 不能算进来")

    def test_reports_all_three_metrics(self):
        """三个口径都要给：diskio / logical / 文件增量。

        只给文件增量会得出"根本没在写"的错误结论（原地覆写看不见）。
        """
        with mock.patch.object(self.mw, "processes", return_value={1: "主进程"}), \
             mock.patch.object(self.mw, "open_regular_files", return_value=[]), \
             mock.patch.object(self.mw, "_rusage", side_effect=[(0, 0), (10240, 20480)]), \
             mock.patch.object(self.mw, "db_stats", return_value={}), \
             mock.patch.object(self.mw.time, "sleep"):
            r = self.mw.measure(1)
        for key in ("total_disk_kb_s", "total_logical_kb_s", "file_growth"):
            self.assertIn(key, r)

    def test_no_companion_gives_readable_error(self):
        with mock.patch.object(self.mw, "processes", return_value={}):
            r = self.mw.measure(1)
        self.assertIn("error", r)
        self.assertIn("companion-check", r["error"])
