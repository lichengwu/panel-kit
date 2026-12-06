"""脚本与库连接的回归测试。

2026-11-22 出了两件事，都是"终端里好好的、按一下就不行"，这里各钉一条。

**一、`scripts/set-theme.sh` 语法被改坏，面板变砖。**
用 Python 切片删一段临时诊断时，`s.find("python3 -m panel apply")` 命中的是
`if ! python3 -m panel apply` 里的子串，把 `if !` 一起删了。结果第 84 行变成
`python3 -m panel apply --theme "$theme"; then` —— sh 在**已经 `--stop` 之后**
才报语法错退出，写库和重启都没跑到，屏上黑着、按什么都没反应。
所以：**所有 .sh 必须过 `sh -n`**，而且脚本里必须留着"停了就一定会起回来"的兜底。

**二、库连接用 URI 形式在系统 python 3.9 下打不开。**
屏上那格「主题」的 exec 拿到的是 `/usr/bin/python3`（3.9.6），终端里是 Homebrew
的 3.12。`sqlite3.connect("file:%s?mode=ro" % path, uri=True)` 在路径含空格
（`Application Support`）时，3.9 一律 `unable to open database file`。
现在 `_connect` 用普通路径，两个版本都一样。
"""

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from panel.deploy import db as deploy  # noqa: E402


class TestShellSyntax(unittest.TestCase):
    def test_every_script_parses(self):
        """语法错一次就够把面板变砖——每个 .sh 用它 shebang 声明的解释器过 -n。

        不能一律 `sh -n`：bash 脚本（数组等）在 Linux 的 dash 下必报语法错，
        而 macOS 的 sh 实为 bash 才碰巧通过。CI 在 Linux 上抓到了这个差异。
        """
        scripts = sorted(glob.glob(os.path.join(ROOT, "scripts", "*.sh")))
        self.assertTrue(scripts, "scripts/ 下一个 .sh 都没有？")
        for path in scripts:
            with self.subTest(script=os.path.basename(path)):
                with open(path, encoding="utf-8") as f:
                    shebang = f.readline().strip()
                interp = "bash" if shebang.endswith("bash") else "sh"
                r = subprocess.run([interp, "-n", path], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0,
                                 "%s 语法错误：%s" % (path, r.stderr.strip()))

    def test_bash_parses_too(self):
        """`sh` 和 `bash` 对个别语法判定不同，两边都过。"""
        for path in sorted(glob.glob(os.path.join(ROOT, "scripts", "*.sh"))):
            with self.subTest(script=os.path.basename(path)):
                r = subprocess.run(["bash", "-n", path], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0,
                                 "%s bash 语法错误：%s" % (path, r.stderr.strip()))


class TestSetThemeNeverBricksThePanel(unittest.TestCase):
    """换主题脚本的第一要务不是"换成功"，是"失败也别把屏留黑"。"""

    def setUp(self):
        with open(os.path.join(ROOT, "scripts", "set-theme.sh"), encoding="utf-8") as f:
            self.src = f.read()

    def test_has_exit_trap_that_restarts(self):
        self.assertIn("trap _rescue EXIT", self.src,
                      "少了 trap：脚本中途崩掉就没人把 App 起回来（2026-11-22 变砖根因）")
        self.assertIn("companion-check.py --restart", self.src)

    def test_apply_failure_is_caught_not_aborted(self):
        """`set -e` 下裸调 apply，失败就是静默中止；必须显式 `if !`。"""
        self.assertIn("if ! python3 -m panel apply", self.src,
                      "apply 没被 if 接住：写库失败时 set -e 会直接退出，屏留黑")

    def test_stop_happens_before_apply(self):
        """顺序是硬约束：写库必须在 Companion 死透之后（否则被退出回写盖掉）。"""
        stop_at = self.src.find("companion-check.py --stop")
        apply_at = self.src.find("-m panel apply")
        self.assertGreater(stop_at, 0, "找不到 --stop")
        self.assertLess(stop_at, apply_at, "--stop 必须在 apply 之前")


class TestConnect(unittest.TestCase):
    """`_connect` 必须能打开**路径含空格**的库，且不依赖解释器版本。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="n4 db ")      # 目录名里故意带空格
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "Application Support", "companion", "db.sqlite")
        os.makedirs(os.path.dirname(self.path))
        import sqlite3
        con = sqlite3.connect(self.path)
        con.execute("CREATE TABLE pages (id TEXT PRIMARY KEY, value TEXT)")
        con.execute("INSERT INTO pages VALUES ('7', '{}')")
        con.commit()
        con.close()

    def test_opens_a_path_with_spaces(self):
        conn = deploy._connect(self.path)
        try:
            self.assertEqual(conn.execute("SELECT count(*) FROM pages").fetchone()[0], 1)
        finally:
            conn.close()

    def test_works_after_the_writer_is_gone(self):
        """App 停掉后 -wal/-shm 都不在了，仍然要能读——这是 3.9 上崩的那个时刻。"""
        for suffix in ("-wal", "-shm"):
            p = self.path + suffix
            if os.path.exists(p):
                os.unlink(p)
        conn = deploy._connect(self.path)
        try:
            self.assertEqual(conn.execute("SELECT count(*) FROM pages").fetchone()[0], 1)
        finally:
            conn.close()

    def test_missing_db_is_reported_clearly(self):
        with self.assertRaises(FileNotFoundError):
            deploy._connect(os.path.join(self.dir, "nope.sqlite"))


if __name__ == "__main__":
    unittest.main()
