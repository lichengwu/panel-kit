"""`aim_surfaces` 的回归测试：**所有** surface 要么回上次那页，要么钉 HOME。

规则在 2026-11-22 翻过一次，两条都守：

  * **默认（use_last=True）**：重启回到上次停的那页。用户的原话是
    "下次重启的时候，看一下是否能回到我当前的页面"。Companion 自己会回写
    `last_page_id`（实测：虚拟面板停在页 6 重启，库里那行从 7 变成 6），
    所以这里只要**不把它按回 HOME**。
  * **`--home-on-boot` / reset（use_last=False）**：钉在 HOME。清场之后页号
    全变，上次那页很可能已经不存在，开屏会是黑的。

2026-11-21 那条"所有 surface 都要改"的教训仍然有效：emulator 和虚拟面板
必须跟真机同一条规则，否则拿它们做的验收和真机不等价。

用临时库，不碰线上那份。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.deploy import db as deploy                      # noqa: E402


def _mkdb(surfaces, pages=7):
    """造一个只有 surfaces + pages 的临时库（真实库的这两张表长这样）。"""
    fd, path = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE surfaces (id TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE pages (id TEXT PRIMARY KEY)")
    for n in range(1, pages + 1):
        con.execute("INSERT INTO pages VALUES (?)", (deploy.page_id(n),))
    for sid, body in surfaces.items():
        con.execute("INSERT INTO surfaces VALUES (?, ?)",
                    (sid, json.dumps(body, ensure_ascii=False)))
    con.commit()
    con.close()
    return path


def _read(path):
    con = sqlite3.connect(path)
    got = {sid: json.loads(v) for sid, v in con.execute("SELECT id, value FROM surfaces")}
    con.close()
    return got


class TestAimSurfaces(unittest.TestCase):

    def setUp(self):
        self.path = _mkdb({
            "streamdock:ABC": {"type": "mirabox-stream-dock",
                               "groupConfig": {"startup_page_id": "pg1",
                                               "use_last_page": True}},
            "emulator:n4view1": {"type": "emulator",
                                 "groupConfig": {"startup_page_id": "pg1",
                                                 "use_last_page": True}},
            "n4virtual:bench": {"type": "n4virtual",
                                "groupConfig": {"startup_page_id": "pg1",
                                                "use_last_page": True}},
        })

    def tearDown(self):
        os.unlink(self.path)

    def test_all_surfaces_get_the_same_rule(self):
        """真机 + emulator + 虚拟面板一条规则，不能只改真机。"""
        done = deploy.aim_surfaces(self.path, 7)
        self.assertEqual(len(done), 3)
        for sid, body in _read(self.path).items():
            with self.subTest(surface=sid):
                self.assertIs(body["groupConfig"]["use_last_page"], True)

    def test_default_keeps_the_last_page(self):
        """默认回到上次那页：库里记着页6，就不能被改成 HOME。"""
        con = sqlite3.connect(self.path)
        with con:
            row = json.loads(con.execute(
                "SELECT value FROM surfaces WHERE id='n4virtual:bench'").fetchone()[0])
            row["groupConfig"]["last_page_id"] = deploy.page_id(6)
            con.execute("UPDATE surfaces SET value=? WHERE id='n4virtual:bench'",
                        (json.dumps(row, ensure_ascii=False),))
        con.close()

        deploy.aim_surfaces(self.path, 7)
        gc = _read(self.path)["n4virtual:bench"]["groupConfig"]
        self.assertEqual(gc["last_page_id"], deploy.page_id(6), "上次那页要留着")
        self.assertEqual(gc["startup_page_id"], deploy.page_id(6))
        self.assertIs(gc["use_last_page"], True)

    def test_stale_last_page_falls_back_to_home(self):
        """上次那页已经不存在（reset 过）→ 落回 HOME，别开一片黑屏。"""
        con = sqlite3.connect(self.path)
        with con:
            row = json.loads(con.execute(
                "SELECT value FROM surfaces WHERE id='n4virtual:bench'").fetchone()[0])
            row["groupConfig"]["last_page_id"] = "pg0000000000000000099"
            con.execute("UPDATE surfaces SET value=? WHERE id='n4virtual:bench'",
                        (json.dumps(row, ensure_ascii=False),))
        con.close()

        deploy.aim_surfaces(self.path, 7)
        gc = _read(self.path)["n4virtual:bench"]["groupConfig"]
        self.assertEqual(gc["last_page_id"], deploy.page_id(7))
        self.assertEqual(gc["startup_page_id"], deploy.page_id(7))

    def test_home_on_boot_pins_home(self):
        """`use_last=False`（--home-on-boot / reset）把启动页钉回 HOME。"""
        deploy.aim_surfaces(self.path, 7, use_last=False)
        want = deploy.page_id(7)
        for sid, body in _read(self.path).items():
            gc = body["groupConfig"]
            with self.subTest(surface=sid):
                self.assertEqual(gc["startup_page_id"], want)
                self.assertEqual(gc["last_page_id"], want)
                self.assertIs(gc["use_last_page"], False)

    def test_kinds_still_filters_when_asked(self):
        """`kinds` 保留：调试某一类面板时仍能只改它。"""
        done = deploy.aim_surfaces(self.path, 6, kinds=("mirabox",))
        self.assertEqual(len(done), 1)
        got = _read(self.path)
        self.assertEqual(got["streamdock:ABC"]["groupConfig"]["startup_page_id"],
                         deploy.page_id(6))
        self.assertEqual(got["emulator:n4view1"]["groupConfig"]["startup_page_id"],
                         "pg1", "没被选中的不该动")

    def test_surface_without_groupconfig_gets_one(self):
        """没有 groupConfig 的 surface 也要能补上，不能抛异常。"""
        path = _mkdb({"x:1": {"type": "emulator"}})
        try:
            deploy.aim_surfaces(path, 6)
            gc = _read(path)["x:1"]["groupConfig"]
            self.assertEqual(gc["startup_page_id"], deploy.page_id(6))
        finally:
            os.unlink(path)

    def test_malformed_value_is_skipped(self):
        """坏 JSON 跳过而不是崩——部署不该被一条脏数据搞挂。"""
        con = sqlite3.connect(self.path)
        con.execute("INSERT INTO surfaces VALUES (?, ?)", ("bad:1", "{not json"))
        con.commit()
        con.close()
        done = deploy.aim_surfaces(self.path, 6)
        self.assertEqual(len(done), 3, "坏的那条跳过，好的三条照改")


if __name__ == "__main__":
    unittest.main(verbosity=2)
