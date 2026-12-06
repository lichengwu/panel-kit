"""首页哨兵的离线态：**五个场景一个都不能少**。

守的是 `docs/交互契约-v9.md` §七验收第五条：
「数据源离线时显示"离线/陈旧"，不伪装成"全关 / 正常"」。

2026-11-21 交付审查发现 MAC / NAS 缺这一支。NAS 那个尤其阴险：
`pool_bad` 取不到时兜底 `"0"`，条件为假，于是走到 `concat('剩 ', sp_a)`，
屏上写 `剩 –` —— **兜底值恰好让它看起来健康**。

PVE 的注释把道理讲得最清楚：占位数字和真实读数在屏上长得一模一样，
但一个是灾难、一个只是网断了一下。所以这里不是"风格统一"，是语义正确性。
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.scenes import SCENES                            # noqa: E402


def _expr(scene) -> str:
    hv = scene.home_value()
    return str(getattr(hv, "expr", hv))


class TestHomeSentinelOffline(unittest.TestCase):

    def test_every_scene_has_offline_branch(self):
        missing = [s.id for s in SCENES if "离线" not in _expr(s)]
        self.assertEqual(missing, [],
                         "这些场景的首页哨兵没有离线态，数据链断了会伪装成正常：%s"
                         % missing)

    #: 各场景的**业务字段**（不是 status 本身）。离线分支必须早于它们。
    BUSINESS = {"net": None,          # net 直接读 net_status 变量，没有 jsonpath
                "pve": "vm_run", "ha": "lights_on",
                "host": "cpu", "nas": "pool_bad"}

    def test_offline_is_checked_before_business_values(self):
        """离线判断必须**排在业务读数之前**。

        排在后面的话，兜底值会先被拼进字符串——NAS 原来就是这个顺序问题。

        判据不能用"第一个 jsonpath"：`$.status` 自己就是 jsonpath 读的，
        那样任何正确实现都会被判失败（第一版就错在这）。要比的是
        **业务字段**的位置。
        """
        for s in SCENES:
            e = _expr(s)
            field = self.BUSINESS.get(s.id)
            with self.subTest(scene=s.id):
                pos_offline = e.find("离线")
                self.assertGreater(pos_offline, -1)
                if field:
                    pos_field = e.find(field)
                    self.assertGreater(pos_field, -1, "找不到业务字段 %s" % field)
                    self.assertLess(pos_offline, pos_field,
                                    "%s 的离线判断排在 %s 之后了" % (s.id, field))

    def test_nas_does_not_fall_through_to_space_when_offline(self):
        """NAS 专项：离线时不能落到 `剩 –`。

        这是审查里发现的具体 bug，单独钉一条，防止有人"简化"表达式时改回去。
        """
        nas = [s for s in SCENES if s.id == "nas"][0]
        e = _expr(nas)
        self.assertIn("OFFLINE", e)
        # 比的是**第二次**出现（条件判断那次），第一次是 status 的兜底默认值
        cond = e.find("'OFFLINE' ?")
        self.assertGreater(cond, -1)
        self.assertLess(cond, e.find("pool_bad"),
                        "必须先判 OFFLINE 再看 pool_bad，否则兜底 '0' 会伪装成健康")

    def test_mac_offline_wins_over_cpu(self):
        """MAC 专项：离线优先于 CPU 读数。

        v56 之前这里守的是"离线优先于串流中"——那台机器的首页格会在串流时
        改说"串流中"。串流删掉之后只剩 CPU，但同一条契约仍然有效：
        macstat 挂了的时候 `$.cpu` 取不到，兜底成 `–` 会被读成"读数暂时为空"，
        而不是"整条数据链断了"。
        """
        mac = [s for s in SCENES if s.id == "host"][0]
        e = _expr(mac)
        self.assertIn("OFFLINE", e)
        cond = e.find("'OFFLINE' ?")
        self.assertGreater(cond, -1)
        self.assertLess(cond, e.find("$.cpu"))
        self.assertNotIn("串流", e)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestSentinelColdStartWindow(unittest.TestCase):
    """记一条**认知**，不是代码断言：重启后有一段空窗期，哨兵会真的报离线。

    2026-11-21 审查时我一度以为 NAS 那格显示"离线"是自己改坏了，插桩才发现
    `jsonpath($.status)` 返回 MISSING —— 因为 `custom_variables` 里
    `persistCurrentValue: false`，**Companion 重启后变量回到 `{}`**，
    要等对应触发器跑一轮才有值。

    各触发器间隔不同（net/ha/pve/mac/task 1s、clash 2s、stock 5s、
    nas/sys 30s、bri 60s），所以 **NAS 那格最长会离线 30 秒、亮度 60 秒**。

    这不是 bug：那段时间里数据确实取不到，报"离线"比报 `剩 –` 诚实。
    但它意味着**重启后立刻截图会拍到离线态** —— 拿那种截图当验收证据是错的。
    本测试断言的是"变量确实不持久化"，把这个前提钉住，避免下次又误判。
    """

    def test_raw_variables_are_not_persisted(self):
        """如果哪天改成持久化，空窗期就没了，这条测试会提醒更新上面的说明。"""
        import sqlite3
        db = os.path.expanduser(
            "~/Library/Application Support/companion/v5.1/db.sqlite")
        if not os.path.exists(db):
            self.skipTest("这台机器上没有 Companion 库")
        con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
        try:
            rows = dict(con.execute(
                "SELECT id, value FROM custom_variables "
                "WHERE id IN ('nas_raw','host_raw','net_raw','pve_raw','ha_raw')"))
        finally:
            con.close()
        if not rows:
            self.skipTest("库里还没有这些变量")
        import json
        for name, raw in rows.items():
            with self.subTest(var=name):
                self.assertIs(json.loads(raw).get("persistCurrentValue"), False,
                              "%s 变成持久化了——冷启动空窗期的说明要更新" % name)
