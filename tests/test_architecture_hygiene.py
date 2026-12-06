"""架构卫生门禁（2026-12 架构 review 落地）。

守三件"收拢重复"的事不再退化：
  A1  运行期脚本的模块加载器只有一份（scripts/_bootstrap.py）。
      9 个脚本各写一份 _load_site/_load_i18n/_load_http 时，改加载逻辑要
      同步 9 处，漏一处就是运行期 NameError——安全加固那轮踩过。
  A2  router/ 的 confVal / curlConf / confEsc 是逐文件复制的（ucode 无模块
      系统），函数体必须字节一致，否则某一份会悄悄落后（confVal 的
      字符串模式 bug 就曾在 7 个文件里各修一遍）。
  A3  core/context.py 是内核里唯一允许 import widgets 的模块（它把场景钩子
      翻译成控件，必须认识 Hud/Knob）。例外要显式、可见、被守住，而不是
      作为一个"文档没提的真实违例"存在。
"""
from __future__ import annotations

import ast
import glob
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
# scripts/ 不是包：按文件路径加载 _bootstrap（仓库里加载 scripts/ 模块的
# 既有做法），对静态检查器也是可解析的，不依赖 sys.path 的运行期顺序。
# 注册进 sys.modules 后，运行期脚本里的 `import _bootstrap` 拿到的是同一份。
import importlib.util as _ilu  # noqa: E402
from importlib.machinery import SourceFileLoader as _SFL  # noqa: E402

_ldr = _SFL("_bootstrap", os.path.join(ROOT, "scripts", "_bootstrap.py"))
_spec = _ilu.spec_from_loader("_bootstrap", _ldr)
if _spec is None:
    raise ImportError("scripts/_bootstrap.py")
bootstrap = _ilu.module_from_spec(_spec)
sys.modules["_bootstrap"] = bootstrap
_ldr.exec_module(bootstrap)


def _read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _runtime_scripts():
    """scripts/ 下被 Companion 每秒/每键触发的采集与动作脚本。"""
    out = []
    for p in sorted(glob.glob(os.path.join(ROOT, "scripts", "*"))):
        if os.path.isfile(p) and not p.endswith((".sh", ".pyc")):
            out.append(p)
    return out


class TestSingleModuleLoader(unittest.TestCase):
    def test_bootstrap_exists_and_loads(self):
        b = bootstrap
        site = b.load_site()
        self.assertTrue(hasattr(site, "get"))
        i18n = b.load_i18n()
        self.assertTrue(hasattr(i18n, "t"))
        http = b.load_http()
        self.assertTrue(hasattr(http, "get"))
        # 加载器是进程级共享的：第二次拿到同一个对象
        self.assertIs(b.load_site(), site)
        self.assertIs(b.load_http(), http)

    def test_scripts_do_not_define_their_own_loader(self):
        """加载器只许住在 _bootstrap.py；脚本里的 `_load_site` 等一律删掉。"""
        offenders = []
        for p in _runtime_scripts():
            name = os.path.basename(p)
            if name == "_bootstrap.py":
                continue
            with open(p, encoding="utf-8") as f:
                src = f.read()
            for fn in ("_load_site", "_load_i18n", "_load_http", "_load_spark"):
                if re.search(rf"^def {fn}\(", src, re.M):
                    offenders.append(f"{name}:{fn}")
        self.assertEqual(offenders, [], "脚本自带模块加载器，改用 _bootstrap")

    def test_scripts_use_bootstrap(self):
        """用过加载器的脚本现在必须 import _bootstrap（不是偷偷内联 spec）。"""
        need = {"act.py", "bambu", "lamp.py", "macstat", "nasact", "nasstat",
                "screenoff.py", "tint.py", "bright"}
        missing = []
        for name in sorted(need):
            p = os.path.join(ROOT, "scripts", name)
            if not os.path.exists(p):
                continue
            with open(p, encoding="utf-8") as f:
                src = f.read()
            if "spec_from_file_location" in src or "spec_from_loader" in src:
                missing.append(name)
        self.assertEqual(missing, [], "这些脚本仍内联 spec 加载，改用 _bootstrap")


class TestRouterHelpersIdentical(unittest.TestCase):
    HELPERS = ("confVal", "curlConf", "confEsc", "shq")

    def _bodies(self, fn: str) -> dict:
        """每个 .uc 里 `function <fn>(...) {...}` 的原文（按花括号配平取）。"""
        out = {}
        for p in sorted(glob.glob(os.path.join(ROOT, "router", "*.uc"))):
            with open(p, encoding="utf-8") as f:
                src = f.read()
            m = re.search(rf"^function {fn}\(", src, re.M)
            if not m:
                continue
            i = src.index("{", m.end())
            depth, j = 0, i
            while j < len(src):
                if src[j] == "{":
                    depth += 1
                elif src[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            out[os.path.basename(p)] = src[m.start():j + 1]
        return out

    def test_helpers_are_byte_identical(self):
        for fn in self.HELPERS:
            bodies = self._bodies(fn)
            if len(bodies) < 2:
                continue
            uniq = set(bodies.values())
            self.assertEqual(len(uniq), 1,
                             f"{fn} 在 {len(bodies)} 个 .uc 里有 "
                             f"{len(uniq)} 个不同版本：{sorted(bodies)}")

    def test_confval_prefix_match(self):
        """路由器 ucode 的 match() 字符串模式不编译为正则；confVal 必须用前缀匹配。"""
        bodies = self._bodies("confVal")
        self.assertTrue(bodies, "confVal 不见了")
        for name, body in bodies.items():
            self.assertIn("index(line, prefix)", body, name)
            self.assertNotIn("match(line, '^' + key", body, name)

    def test_fnos_uses_deployed_collector_not_glances(self):
        """fnOS 采集不再依赖设备上装 glances（从未装过，所以那半边一直 DOWN）。
        远端跑的是随仓库部署的 collectors/fnos-collector.sh（零依赖），
        段标记与下游解析对齐：A=fs B=sensors C=mdstat。"""
        src = _read("router/naspanel.uc")
        self.assertIn("sh ~/.local/bin/fnos-collector.sh", src,
                      "fnOS 采集必须跑部署的采集器（用户目录，无 sudo），而不是 curl glances")
        # 只禁代码里的 glances 调用；头注里解释"为什么走 SSH 而不是直连
        # 61208"的那一句是设计理由，允许保留。
        code_hits = [ln for ln in src.splitlines()
                     if "61208" in ln and not ln.lstrip().startswith(('*', '/*', '//'))]
        self.assertEqual(code_hits, [], "代码仍在调用 glances 端口")
        self.assertTrue(os.path.exists(os.path.join(ROOT, "collectors", "fnos-collector.sh")),
                        "采集器文件必须随仓库存在")
        # 采集器输出的分段标记必须覆盖下游解析读取的那几段
        with open(os.path.join(ROOT, "collectors", "fnos-collector.sh"),
                  encoding="utf-8") as f:
            coll = f.read()
        for mark in ("===A===", "===B===", "===C===", "===END==="):
            self.assertIn(mark, coll, f"采集器缺少分段标记 {mark}")

    def test_fnos_ssh_is_key_based_batchmode(self):
        """ssh 必须密钥免密：CGI 在 uhttpd 里跑，没人能输密码。BatchMode=yes
        让认证失败立即报错而不是挂住等密码。"""
        src = _read("router/naspanel.uc")
        self.assertRegex(src, r"ssh -i [^ ]+ .*BatchMode=yes",
                         "fnOS 的 ssh 必须用密钥 + BatchMode=yes")

    def test_fnos_remote_command_is_single_quoted(self):
        """远端命令必须用单引号包：不包则会被路由器本地 ash 先解析
        （实测 syntax error）；双引号则 $var 被本地提前展开成空。"""
        src = _read("router/naspanel.uc")
        m = re.search(r"fetch_raw\(SSH_FNOS \+\s*\n?\s*\"(.{1,3})", src)
        assert m is not None, "找不到 SSH_FNOS 的命令拼接"
        self.assertEqual(m.group(1)[0], "'",
                         "远端命令必须以单引号开头（否则被本地 shell 解析）")
        self.assertIn("fnos-collector.sh'", src,
                      "远端命令必须以单引号结尾")


class TestKernelWidgetExceptionIsExplicit(unittest.TestCase):
    def test_only_context_imports_widgets(self):
        """core 里只有 context.py 可以 import widgets；其余内核模块不许。"""
        bad = []
        for p in glob.glob(os.path.join(ROOT, "panel", "core", "*.py")):
            name = os.path.basename(p)
            if name == "context.py":
                continue
            with open(p, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            # TYPE_CHECKING 块里的 import 仅类型、不构成运行期依赖，豁免
            tc_lines = set()
            for n in ast.walk(tree):
                if isinstance(n, ast.If) and isinstance(n.test, ast.Name) \
                        and n.test.id == "TYPE_CHECKING":
                    for b in ast.walk(n):
                        ln = getattr(b, "lineno", None)
                        if ln is not None:
                            tc_lines.add(ln)
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and n.module and "widgets" in n.module:
                    if n.lineno in tc_lines:
                        continue
                    bad.append(f"{name}:{n.lineno} -> {n.module}")
        self.assertEqual(bad, [], "内核模块 import 了 widgets（只允许 context.py）")

    def test_context_exception_is_documented_in_source(self):
        src = _read("panel/core/context.py")
        self.assertRegex(src, r"(?i)only .*kernel module.*widgets|widgets.*only.*here|exception")
        self.assertIn("from ..widgets.hud import", src)


if __name__ == "__main__":
    unittest.main()
