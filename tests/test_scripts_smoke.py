"""脚本冒烟：每个数据源/动作脚本必须能启动并产出合法输出。

为什么有这条（2026-12-05 教训）
------------------------------
i18n 重构批量插 loader，macstat/nasact/bright 三个脚本运行时崩
（软链路径 / 缺 import / 定义在使用后），compile() 和单元测试全绿，
真机上 host 页空、NAS 体检崩、自动亮度停。**编译检查抓不到运行时
NameError，必须真跑一遍。**

这里跑的是"无副作用"路径：stat/status/--help/无参数。写命令
（light/pause/speed/apply）不碰——那会改变现实。
"""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(args, timeout=30):
    return subprocess.run([sys.executable] + args, cwd=ROOT,
                          capture_output=True, text=True, timeout=timeout)


class TestScriptSmoke(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "macstat 读 SMC/libSystem，macOS 专属")
    def test_macstat_outputs_json(self):
        r = _run(["scripts/macstat"])
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        d = json.loads(r.stdout)
        self.assertIn("cpu", d)

    def test_bambu_stat_outputs_json(self):
        # 无凭据时输出 ok:0 兜底，也是合法 JSON（不该崩）
        r = _run(["scripts/bambu", "stat"])
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        json.loads(r.stdout)

    def test_nasact_help_no_crash(self):
        r = _run(["scripts/nasact"])
        # 无参数给用法/错误回执，但不许 traceback
        self.assertNotIn("Traceback", r.stderr)

    def test_bright_imports_clean(self):
        # --once 会真调亮度，这里只验模块能加载到 main 前
        r = _run(["-c",
                  "import importlib.util,sys;"
                  "from importlib.machinery import SourceFileLoader;"
                  "ld=SourceFileLoader('b','scripts/bright');"
                  "sp=importlib.util.spec_from_loader('b',ld);"
                  "m=importlib.util.module_from_spec(sp);"
                  "sys.modules['b']=m;ld.exec_module(m)"])
        self.assertEqual(r.returncode, 0, r.stderr[-300:])

    def test_lamp_status_no_crash(self):
        r = _run(["scripts/lamp.py", "status"])
        self.assertNotIn("Traceback", r.stderr)

    def test_act_help(self):
        r = _run(["scripts/act.py"])
        self.assertNotIn("Traceback", r.stderr)
