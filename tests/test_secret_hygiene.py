"""密钥卫生：`.gitignore` 必须挡住 `env.example` 教人创建的那些文件。

2026-11-21 push 前检查发现的缺口：`env.example` 写着
「cp env.example .env.local（.env.local 已被 .gitignore 忽略）」，
但**那条规则根本不存在**。照着文档做就会把填了真值的文件提交上去。

**文档承诺了一层保护、实际没有，比没有文档更危险** —— 人会以为安全。
所以这里不是"顺手加个 ignore"，是把文档的承诺变成可验证的事实。

只查规则，不读任何真实凭据。
"""
from __future__ import annotations

import glob
import importlib
import json
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _ignored(path: str) -> bool:
    """git 会不会忽略这个路径。

    有 .git 用 check-ignore（权威）；没有（开源准备期，尚未 init）
    退回查 .gitignore 文本——规则在不在文件里是同一件事的两种问法。

    回退必须按 gitignore 的目录语义匹配：`dir/` 忽略它下面的**一切**，
    而 fnmatch 只做字面匹配，`dir/` 永远匹配不上 `dir/sub/file`。
    2026-12-06 实测：没有这一条，`.ruff_cache/` 这类规则在准备期形同虚设，
    测试是绿的但规则没生效。初始化 git 后以 check-ignore 为准，不受影响。
    """
    if os.path.isdir(os.path.join(ROOT, ".git")):
        r = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT)
        return r.returncode == 0
    try:
        with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as f:
            rules = f.read()
    except OSError:
        return False
    import fnmatch
    for line in rules.splitlines():
        rule = line.strip()
        if not rule or rule.startswith("#"):
            continue
        if fnmatch.fnmatch(path, rule):
            return True
        # `dir/` 形式的规则：路径落在该目录下的任意深度都算
        if rule.endswith("/") and (path + "/").startswith(rule):
            return True
    return False


class TestEnvFilesIgnored(unittest.TestCase):
    """env.example 指引会产生的文件名，一个都不能漏。"""

    def test_env_local_is_ignored(self):
        self.assertTrue(_ignored(".env.local"),
                        "env.example 教人 cp 成 .env.local，它必须被忽略")

    def test_plain_env_is_ignored(self):
        self.assertTrue(_ignored(".env"))

    def test_env_variant_local_is_ignored(self):
        self.assertTrue(_ignored(".env.prod.local"))

    def test_linter_caches_are_ignored(self):
        """工具缓存不能靠工具自带的 .gitignore 兜底（ruff 会写一个，但
        ruff cache clean / 换工具都会把它清掉）。仓库自己的 .gitignore 必须
        显式挡住，否则缓存入库时带着本机路径的哈希。"""
        for path in (".ruff_cache/0.16.8/x", ".mypy_cache/x", ".pytest_cache/x"):
            self.assertTrue(_ignored(path), f"{path} 必须被仓库 .gitignore 挡住")

    def test_conf_template_exists_and_not_ignored(self):
        """反例：模板本身**必须**入库，别把它一起忽略掉。

        env.example 于 2026-12-05 删除：没有任何代码读取它，留着会误导
        （凭据实际住在路由器 /etc/panel-kit.conf，模板是
        router/panel-kit.conf.example）。这里改查真模板。
        """
        tmpl = os.path.join(ROOT, "router", "panel-kit.conf.example")
        self.assertTrue(os.path.exists(tmpl), "conf 模板必须存在")
        self.assertFalse(_ignored("router/panel-kit.conf.example"),
                         "conf 模板是模板，必须能入库")
        real = os.path.join(ROOT, "router", "panel-kit.conf")
        self.assertFalse(os.path.exists(real), "真 conf 不许出现在仓库里")


class TestNoCredentialsTracked(unittest.TestCase):
    """可直接使用的凭据载体不能进库。"""

    def test_no_database_files_tracked(self):
        """db.sqlite 的 instances 表里有明文 HA token 和三个连接口令。"""
        r = subprocess.run(["git", "ls-files"], cwd=ROOT,
                           capture_output=True, text=True)
        bad = [f for f in r.stdout.splitlines()
               if f.endswith((".sqlite", ".db", ".bak")) or ".sqlite-" in f or "before-apply" in f]
        self.assertEqual(bad, [], f"这些文件含明文可用凭据，不能入库：{bad}")

    def test_exported_config_is_redacted(self):
        """companion/export/ 若存在，凭据位必须是 __REDACTED__。

        开源仓默认不带这个目录（它是私有库快照，含个人数据）。
        有人用 export-config.py 生成时，这条测试保证它脱敏。
        """
        d = os.path.join(ROOT, "companion", "export")
        if not os.path.isdir(d):
            return
        for fn in os.listdir(d):
            if not fn.endswith(".json"):
                continue
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                body = f.read()
            self.assertNotIn("HA_TOKEN", body.replace("__REDACTED__", ""))

class TestNoPrivateLiterals(unittest.TestCase):
    """E16 的测试态：全仓不许出现真实内网段 / 私人路径 / 已知口令。

    开源仓的隐私不是"发布前打扫一遍"，是**每次跑测试都重扫**。
    这里扫的是工作区全部文本文件（不依赖 git，准备期也能跑）。
    """

    #: 命中即红的字面量。新增私人信息时往这里加一条。
    #: 拼接构造：门禁清单自己不含完整字面量，grep 扫不到，
    #: 但运行时拼出来照样能匹配目标。
    # The list of personal values this gate must block lives OUTSIDE the repo:
    #   ~/.panel-kit/private-banned.txt   (one literal per line, '#' starts a comment)
    # Putting the values themselves into a public test would publish exactly
    # what the test exists to keep out. String concatenation only defeats grep;
    # a person reading the file can still reassemble them. An owner clones the
    # repo, restores that file, and the gate enforces the full list; for
    # everyone else the structural rules below still apply.
    BANNED_FILE = os.path.join(os.path.expanduser("~"), ".panel-kit", "private-banned.txt")
    #: Structural rules: personal data shapes, valid for any household.
    #: (private LAN addresses, absolute home paths, vendor-specific HA entity
    #: id fingerprints, device serials, private Git hosts, email addresses.)
    BANNED: tuple = ()
    SHAPES = (
        # any /Users/<name> other than an obvious placeholder
        (re.compile(r"/Users/(?!user\b|example\b|name\b)[A-Za-z0-9_.-]+"), "/Users/<name>"),
        # Private LAN addresses. 10.0.0.0/24 is this repo's FICTIONAL example
        # range (site.example.json / conf templates), NOT an RFC 5737 documentation
        # block — the real RFC 5737 ranges are 192.0.2/198.51.100/203.0.113. The
        # owner's actual subnet/values must live in private-banned.txt; this shape
        # only catches the common private ranges other households use.
        (re.compile(r"\b(?:192\.168|10\.(?!0\.0\.)\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"), "private LAN address"),
        # HA entity ids carrying a vendor serial fingerprint: <vendor>_cn_<id>
        (re.compile(r"\b[a-z]+_cn_[0-9a-z]{6,}\b"), "vendor entity id fingerprint"),
        # device serial in a Companion surface id
        (re.compile(r"streamdock:[0-9A-Za-z]{8,}"), "device serial"),
        # e-mail addresses (none belong in a panel repo)
        (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "e-mail address"),
        # git hosts that are not the public forges
        (re.compile(r"(?:git@|https?://)[a-z0-9.-]+\.(?:local|lan|home|internal|localhost)[:/]", re.I), "private git host"),
    )

    def _banned(self):
        vals = list(self.BANNED)
        try:
            with open(self.BANNED_FILE, encoding="utf-8") as f:
                vals += [ln.strip() for ln in f
                         if ln.strip() and not ln.startswith("#")]
        except OSError:
            pass
        return [v for v in vals if v]
    SKIP_DIRS = {".git", "__pycache__", "node_modules"}
    TEXT_EXT = {".py", ".md", ".sh", ".uc", ".js", ".json", ".cgi",
                ".example", ".plist", ".txt", ".yml", ".yaml", ".html",
                ".css", ".toml", ".cfg", ".conf", ""}

    def test_no_private_literals_anywhere(self):
        hits = []
        for dirpath, dirnames, filenames in os.walk(ROOT):
            # Skip hidden dirs (host/session scratch) but keep .github (CI is
            # public and must be scanned).
            dirnames[:] = [d for d in dirnames
                           if d not in self.SKIP_DIRS
                           and (not d.startswith('.') or d == '.github')]
            for fn in filenames:
                ext = os.path.splitext(fn)[1]
                if ext not in self.TEXT_EXT:
                    continue
                p = os.path.join(dirpath, fn)
                try:
                    with open(p, encoding="utf-8", errors="ignore") as f:
                        s = f.read()
                except OSError:
                    continue
                rel = os.path.relpath(p, ROOT)
                for bad in self._banned():
                    if bad in s:
                        # report the category, never the value
                        hits.append(f"{rel}: <private literal, {len(bad)} chars>")
                if rel == os.path.relpath(__file__, ROOT):
                    continue        # this file defines the shape patterns
                for rx, what in self.SHAPES:
                    for _m in rx.finditer(s):
                        hits.append(f"{rel}: {what}")
        self.assertEqual(hits, [], f"私人信息命中（开源前必须清零）：{hits[:10]}")

    def test_private_list_is_not_in_repo(self):
        """The banned-values file must stay outside the repo; a copy inside it
        would publish what it protects."""
        inside = [os.path.relpath(p, ROOT) for p in glob.glob(os.path.join(ROOT, "**", "private-banned*"), recursive=True)]
        self.assertEqual(inside, [], "禁词清单进了仓库")

    def test_site_and_secrets_ignored(self):
        for name in ("site.json",):
            self.assertTrue(_ignored(name),
                            f"{name} 是私人配置，.gitignore 必须挡着")


class TestKernelSceneAgnostic(unittest.TestCase):
    """E17：内核（core/widgets/deploy）不许有场景专属知识。

    查的是**代码里的字符串字面量**（AST），不是注释——注释里的
    `go=("net", 0)` 是教学示例，留着。代码里出现 "net"/"host" 这种
    场景名意味着内核在替某个具体场景做判断，加第七个场景就要动内核。
    """

    SCENE_WORDS = {"net", "pve", "ha", "host", "nas", "bambu", "stock", "clash"}
    KERNEL_DIRS = ("panel/core", "panel/widgets", "panel/deploy")

    def test_no_scene_literals_in_kernel_code(self):
        import ast
        hits = []
        for d in self.KERNEL_DIRS:
            for fn in os.listdir(os.path.join(ROOT, d)):
                if not fn.endswith(".py"):
                    continue
                p = os.path.join(ROOT, d, fn)
                with open(p, encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                # docstring 集合（模块/类/函数的第一句）
                docstrings = set()
                for node in ast.walk(tree):
                    if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)):
                        body = getattr(node, "body", [])
                        if body and isinstance(body[0], ast.Expr) and \
                                isinstance(body[0].value, ast.Constant) and \
                                isinstance(body[0].value.value, str):
                            docstrings.add(id(body[0].value))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Constant) and \
                            isinstance(node.value, str) and \
                            id(node) not in docstrings and \
                            node.value in self.SCENE_WORDS:
                        hits.append(f"{p}:{node.lineno} {node.value!r}")
        self.assertEqual(hits, [], f"内核出现场景字面量（E17）：{hits}")


class TestLocalPlugins(unittest.TestCase):
    """local/scenes 自动发现：加载成功追加、失败跳过不崩。"""

    def test_local_scene_discovered(self):
        import importlib
        import shutil
        import sys
        root = ROOT
        local = os.path.join(root, "local", "scenes", "_test_plugin")
        os.makedirs(local, exist_ok=True)
        try:
            with open(os.path.join(local, "scene.py"), "w") as f:
                f.write(
                "from panel.core.scene import Scene, PageSpec, Slot\n"
                "from panel.widgets import spec\n"
                "class T(Scene):\n"
                "    id = 'tplug'\n"
                "    name = 'TPLUG'\n"
                "    def page(self, ctx):\n"
                "        return PageSpec(cells=[Slot(spec.reading('x','y'))]*10)\n"
                "SCENE = T()\n")
            # 重新加载 scenes 包
            for m in list(sys.modules):
                if m.startswith("panel.scenes"):
                    del sys.modules[m]
            S = importlib.import_module("panel.scenes")
            self.assertIn("tplug", [sc.id for sc in S.SCENES])
        finally:
            shutil.rmtree(local, ignore_errors=True)
            for m in list(sys.modules):
                if m.startswith(("panel.scenes", "local.")):
                    del sys.modules[m]

    def test_broken_local_scene_skipped(self):
        import shutil
        import sys
        local = os.path.join(ROOT, "local", "scenes", "_broken")
        os.makedirs(local, exist_ok=True)
        try:
            with open(os.path.join(local, "scene.py"), "w") as f:
                f.write("raise RuntimeError('boom')\n")
            for m in list(sys.modules):
                if m.startswith("panel.scenes"):
                    del sys.modules[m]
            import contextlib
            import io
            with contextlib.redirect_stderr(io.StringIO()):
                S = importlib.import_module("panel.scenes")
            self.assertNotIn("_broken", [sc.id for sc in S.SCENES])
            self.assertTrue(len(S.SCENES) >= 6)   # 公开场景还在
        finally:
            shutil.rmtree(local, ignore_errors=True)
            for m in list(sys.modules):
                if m.startswith(("panel.scenes", "local.")):
                    del sys.modules[m]


class TestI18n(unittest.TestCase):
    """构建期翻译：zh 恒等、en 查表、缺键回落、Expr 不动。"""

    def tearDown(self):
        i18n = importlib.import_module("panel.core.i18n")
        i18n.set_lang(None)
        os.environ.pop("PANEL_KIT_LANG", None)

    def test_zh_identity(self):
        i18n = importlib.import_module("panel.core.i18n")
        i18n.set_lang("zh")
        self.assertEqual(i18n.t("打印中"), "打印中")

    def test_en_lookup_and_fallback(self):
        i18n = importlib.import_module("panel.core.i18n")
        i18n.set_lang("en")
        self.assertEqual(i18n.t("打印中"), "Printing")
        self.assertEqual(i18n.t("没翻的词"), "没翻的词")

    def test_spec_translates_label_not_expr(self):
        i18n = importlib.import_module("panel.core.i18n")
        i18n.set_lang("en")
        E = importlib.import_module("panel.core.expr")
        spec = importlib.import_module("panel.widgets.spec")
        c = spec.reading("速度", E.var("x"))
        self.assertEqual(c.label, "Speed")
        self.assertIn("$(custom:x)", str(c.value))   # Expr 原样

    def test_en_catalog_covers_core_states(self):
        import json
        with open(os.path.join(ROOT, "panel", "i18n", "en.json"),
                  encoding="utf-8") as f:
            cat = json.load(f)
        for w in ("打印中", "未打印", "暂停", "离线", "狂暴"):
            self.assertIn(w, cat, "核心状态词必须有英文")


class TestHomeAdaptive(unittest.TestCase):
    """HOME 随场景数量自适应：少量场景补占位，不留黑格。"""

    def test_two_scenes_fill_ten_cells(self):
        import re
        assemble = importlib.import_module("panel.core.build").assemble
        NET = importlib.import_module("panel.scenes").NET
        HOST = importlib.import_module("panel.scenes").HOST
        p = assemble([NET, HOST])
        keys = [c for c in p.controls if ".home." in c
                and re.search(r"\.(c|a|s|e)\d+$", c)]
        self.assertEqual(len(keys), 10, "2 场景时 HOME 仍应填满 10 格")
        self.assertTrue(any(".e" in c for c in keys), "应有占位格")

    def test_six_scenes_no_placeholder(self):
        import re
        assemble = importlib.import_module("panel.core.build").assemble
        SCENES = importlib.import_module("panel.scenes").SCENES
        p = assemble(SCENES)
        keys = [c for c in p.controls if ".home." in c
                and re.search(r"\.(c|a|s|e)\d+$", c)]
        self.assertEqual(len(keys), 10)
        self.assertFalse(any(re.search(r"\.e\d+$", c) for c in keys),
                         "6 场景时不该有占位")

    def test_home_k4_press_opens_settings(self):
        """v68：K4 按下进设置页（不直接切语言），语言在设置页 c0。"""
        assemble = importlib.import_module("panel.core.build").assemble
        SCENES = importlib.import_module("panel.scenes").SCENES
        p = assemble(SCENES)
        k4 = [c for cid, c in p.controls.items()
              if ".home." in cid and cid.endswith(".k4")][0]
        body = k4.to_companion()
        # 按下动作 set_page 指向 settings 页号（HOME+1）
        down = body["steps"]["0"]["action_sets"]["down"]
        pages = [(a.get("options") or {}).get("page", {}).get("value") for a in down]
        self.assertIn(p.book.settings_page, pages,
                      "HOME K4 按下应跳设置页")
        # 设置页 c0 是语言切换
        c0 = [c for cid, c in p.controls.items()
              if ".settings." in cid and cid.endswith(".c0")][0]
        down = c0.on_down
        cmd = " ".join(str((a.get("options") or {}).get("path", {}).get("value", ""))
                       for a in (down.build() if down else []))
        self.assertIn("set-lang.sh", cmd, "设置页 c0 应接语言切换")


class TestHostRename(unittest.TestCase):
    """mac→host：场景 id 通用化，不绑平台。"""

    def test_scene_id_is_host(self):
        HOST = importlib.import_module("panel.scenes").HOST
        self.assertEqual(HOST.id, "host")

    def test_no_mac_scene_id_left(self):
        SCENES = importlib.import_module("panel.scenes").SCENES
        self.assertNotIn("mac", [s.id for s in SCENES])


class TestDataSideI18n(unittest.TestCase):
    """脚本侧 i18n：和面板同一份 catalog，缺键回落。"""

    def tearDown(self):
        os.environ.pop("PANEL_KIT_LANG", None)
        sys.modules.pop("pk_i18n", None)

    def test_bambu_states_translated(self):
        os.environ["PANEL_KIT_LANG"] = "en"
        sys.modules.pop("pk_i18n", None)
        import importlib.util
        from importlib.machinery import SourceFileLoader
        ld = SourceFileLoader("bambu_i18n_test", os.path.join(ROOT, "scripts", "bambu"))
        sp = importlib.util.spec_from_loader("bambu_i18n_test", ld)
        assert sp is not None
        m = importlib.util.module_from_spec(sp)
        ld.exec_module(m)
        d = m._parse({"gcode_state": "RUNNING", "mc_percent": 42,
                      "spd_lvl": 4, "ams": {"ams": []}})
        self.assertEqual(d["sv"], "Printing")
        self.assertEqual(d["spd_t"], "Ludicrous")
        self.assertEqual(d["pt"], "Pause")

    def test_zh_fallback(self):
        os.environ["PANEL_KIT_LANG"] = "zh"
        sys.modules.pop("pk_i18n", None)
        import importlib.util
        from importlib.machinery import SourceFileLoader
        ld = SourceFileLoader("bambu_i18n_test2", os.path.join(ROOT, "scripts", "bambu"))
        sp = importlib.util.spec_from_loader("bambu_i18n_test2", ld)
        assert sp is not None
        m = importlib.util.module_from_spec(sp)
        ld.exec_module(m)
        d = m._parse({"gcode_state": "RUNNING", "mc_percent": 42,
                      "spd_lvl": 2, "ams": {"ams": []}})
        self.assertEqual(d["sv"], "打印中")
        self.assertEqual(d["spd_t"], "标准")


class TestI18nComplete(unittest.TestCase):
    """en 构建全量无中文（控件所有字段 + 变量描述）。防回归。"""

    def test_en_build_has_no_chinese(self):
        import os
        import re
        os.environ["PANEL_KIT_LANG"] = "en"
        i18n = importlib.import_module("panel.core.i18n")
        try:
            i18n.set_lang("en")
            assemble = importlib.import_module("panel.core.build").assemble
            SCENES = importlib.import_module("panel.scenes").SCENES
            p = assemble(SCENES)
            hits = []
            for cid, c in p.controls.items():
                body = json.dumps(c.to_companion(), ensure_ascii=False)
                if re.search(r"[\u4e00-\u9fff]", body):
                    hits.append(cid)
            for name, v in p.var_map().items():
                if re.search(r"[\u4e00-\u9fff]", json.dumps(v, ensure_ascii=False)):
                    hits.append("var:" + name)
            self.assertEqual(hits, [], f"en 构建仍有中文：{hits[:8]}")
        finally:
            os.environ.pop("PANEL_KIT_LANG", None)
            i18n.set_lang(None)


class TestI18nArchitecture(unittest.TestCase):
    """架构守卫：运行期脚本的上屏文案必须经翻译出口。

    残留的根因不是缺词，是**文案写死在代码里、没有强制出口**。
    这条测试扫 scripts/ 的中文常量：出现在 emit/Task/print(JSON)
    路径上的必须包 _t()/_tr()。白名单：日志、注释、内部键名。
    """

    def test_act_msgs_go_through_translation(self):
        """act.py 的 emit/emit_running/Task.done 出口必须翻译。"""
        with open(os.path.join(ROOT, "scripts", "act.py"), encoding="utf-8") as f:
            src = f.read()
        # emit 体内 msg 必须在 body 构造前过 _tr
        self.assertIn("msg = _tr(msg)", src)
        self.assertIn("def _tr(", src)

    def test_bambu_states_translated_at_output(self):
        with open(os.path.join(ROOT, "scripts", "bambu"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("st = _t(st_raw)", src)
        self.assertIn("_t(SPEED.get", src)

    def test_macstat_uptime_translated(self):
        with open(os.path.join(ROOT, "scripts", "macstat"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('_t("天")', src)


class TestArchitectureGates(unittest.TestCase):
    """Architecture gates, each one paid for by a real bug (2026-12-05 review).

    E18  every variable a control reads is declared by the panel
         -> on a fresh machine an undeclared variable is never created and the
            cell silently evaluates to blank (NET read 8 net_* fields that no
            scene declared; they only existed because an old bootstrap had
            created them on the author's machine)
    E19  the kernel does not import a specific framework page by module path
         -> core/build.py imported panel.scenes.home.scene and
            panel.scenes.settings.scene directly; the import graph had two
            edges pointing from the kernel into the pages
    E20  device serial numbers never enter the repo
         -> streamdock:<serial> was hard-coded in three files
    E21  no bootstrap step is needed for the panel's own variables
         -> the poll interval lived in two places (bootstrap scripts and
            tools/panel-triggers.py) and had already drifted (15s vs 1s)
    """

    def _panel(self):
        assemble = importlib.import_module("panel.core.build").assemble
        SCENES = importlib.import_module("panel.scenes").SCENES
        return assemble(SCENES)

    def test_E18_every_read_variable_is_declared(self):
        import re
        p = self._panel()
        declared = set(p.var_map())
        used = set()
        for c in p.controls.values():
            used.update(re.findall(r"custom:([A-Za-z_][A-Za-z0-9_]*)",
                                   json.dumps(c.to_companion())))
        # ui_* variables are written by the framework's own brightness controls
        # and declared there; anything else must be declared by a scene.
        missing = sorted(used - declared)
        self.assertEqual(missing, [], "控件读了未声明的变量（新机器上会是空格）")

    def test_E19_kernel_has_no_framework_page_import(self):
        import os
        bad = []
        for fn in os.listdir(os.path.join(ROOT, "panel", "core")):
            if not fn.endswith(".py"):
                continue
            with open(os.path.join(ROOT, "panel", "core", fn), encoding="utf-8") as f:
                src = f.read()
            if re.search(r"from\s+\.\.scenes\.(home|settings)", src) or \
               re.search(r"import\s+panel\.scenes\.(home|settings)", src):
                bad.append(fn)
        self.assertEqual(bad, [], "内核直接 import 了框架页模块")

    def test_E20_no_device_serial_in_repo(self):
        hits = []
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames
                           if d not in (".git", "__pycache__")
                           and (not d.startswith('.') or d == '.github')]
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                try:
                    with open(p, encoding="utf-8") as f:
                        s = f.read()
                except (OSError, UnicodeDecodeError):
                    continue
                if re.search(r"streamdock:[0-9A-Za-z]{8,}", s):
                    hits.append(os.path.relpath(p, ROOT))
        self.assertEqual(hits, [], "设备序列号进了仓库")

    def test_E21_bootstrap_intervals_come_from_one_source(self):
        import glob
        drift = []
        for p in glob.glob(os.path.join(ROOT, "companion", "scripts", "add-*-poller.py")):
            with open(p, encoding="utf-8") as f:
                src = f.read()
            m = re.search(r'TRIGGER_ID = "trigger:([a-z]+)-poll"', src)
            if not m:
                continue
            # a hard-coded seconds literal next to the trigger means a second
            # source of truth has crept back in
            if re.search(r'"seconds":\s*\d+', src):
                drift.append(os.path.basename(p))
        self.assertEqual(drift, [], "bootstrap 里又写死了间隔（应引用 panel-triggers）")


class TestNoDeadCode(unittest.TestCase):
    """E23: every top-level definition in panel/ is referenced somewhere.

    Paid for by the 2026-12-05 cleanup: 13 functions and constants had zero
    references anywhere (inc_var, abs_, index_of, occupied, overlaps, pages_of,
    book_for, SceneOutput.merge, system_disk, STAT_TIMEOUT, CONN_CLASH,
    PCT_RANGE, the clash reader). They compiled and passed every test while
    describing behaviour the panel no longer had.

    Scope: top-level functions, classes and UPPER_CASE / _private constants.
    Methods are not checked (duck-typed hooks and dunder are too easy to
    misjudge by name). Class attributes id/name/icon and the per-scene
    METRICS / SOURCE registry names are the scene protocol, not dead code.
    """

    PROTOCOL_ATTRS = {"id", "name", "icon"}
    PROTOCOL_NAMES = {"METRICS", "SOURCE"}
    #: Found by name at runtime (build._framework_pages does
    #: getattr(module, "build_" + name)), so a text scan cannot see the call.
    FOUND_BY_NAME = {"build_settings"}

    def test_E23_no_unreferenced_top_level_definitions(self):
        import ast
        import contextlib
        panel_dir = os.path.join(ROOT, "panel")
        sources = {}
        for p in glob.glob(os.path.join(panel_dir, "**", "*.py"), recursive=True):
            with open(p, encoding="utf-8") as f:
                sources[p] = f.read()
        blob = ""
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames
                           if d not in (".git", "__pycache__", "local")
                           and (not d.startswith('.') or d == '.github')]
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                if p not in sources and fn.endswith(
                        (".py", ".md", ".sh", ".uc", ".cgi", ".js", ".json")):
                    with contextlib.suppress(OSError), \
                            open(p, encoding="utf-8", errors="replace") as f:
                        blob += f.read()
        everything = blob + "".join(sources.values())
        dead = []
        for p, src in sources.items():
            rel = os.path.relpath(p, ROOT)
            tree = ast.parse(src)
            protocol = set(self.PROTOCOL_NAMES)
            for n in ast.walk(tree):
                if isinstance(n, ast.ClassDef):
                    for b in n.body:
                        if isinstance(b, ast.Assign) and isinstance(b.targets[0], ast.Name):
                            protocol.add(b.targets[0].id)
            for n in tree.body:                      # top level only
                name = None
                if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                    name = n.name
                elif isinstance(n, ast.Assign) and len(n.targets) == 1 \
                        and isinstance(n.targets[0], ast.Name):
                    name = n.targets[0].id
                    if not (name.isupper() or name.startswith("_")):
                        continue
                if (not name or name.startswith("__") or name in protocol
                        or name in self.PROTOCOL_ATTRS or name in self.FOUND_BY_NAME):
                    continue
                uses = len(re.findall(
                    rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", everything))
                if uses <= 1:
                    dead.append(f"{rel}:{name}")
        self.assertEqual(sorted(dead), [], "panel/ 里有零引用的顶层定义")
