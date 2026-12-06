"""拓竹页的契约测试（2026-11-21 立项；v52 温湿度同行 + 一台一颗旋钮后重写）。

守的六条，都是用户逐条定下来的：

1. **一行一台，两行同构（v64）。** 十格 = 合并(状态+进度) / 速度 / 剩余 /
   温湿度 / 舱灯 ×2。两行结构必须对称——不一样，并排看会以为第二行缺东西。
   合并格标签是表达式（`P1S·` + sv），只有机器名那段是常量。
2. **温湿度同一行大字。** 主值 `22° 23%`、注脚 `床 19°`；目标温度不上屏。
   v51 的「喷嘴主值 + 副行床湿」被这条取代（用户：度数跟湿度放一行）。
3. **能按的格子只有速度档和舱灯（v64）。** 暂停仍在 K1/K2（两道确认）；
   速度档按一下升一档、随时可逆，和灯同级——不需要确认。合并格是读数，
   不许挂 `down`。
4. **K1/K2 一台一颗，不 many-to-one.** v51 的 `pause both` / `speed both`
   被"两台硬合并不是好事"这条否掉；现在是 P1S 一颗、P2S 一颗，按暂停、
   转调档。
5. **条屏不复述格子。** 判据不是"动作重复"，而是条屏里不许出现进度 /
   剩余 / 任务名——那三个数格子上已经各写了一遍。
6. **离线不伪装。** `bambu stat` 跑不起来时首页那格必须写"离线"，而且
   这个判断要排在业务读数前面（`docs/交互契约-v9.md` §七第五条）。

另外钉两条容易静默失效的：

* **写命令必须写回 `bambu_raw`。** `exec_cmd` 忘了传 `into=` 时命令照样跑、
  条屏照样显示默认文案，屏上看不出错——只会让人以为"这个键坏了"。
* **回执的 `||` 优先级。** v51 第一次上机就踩了：少了那对括号，回执一有值
  屏上就永远显示"没在打"。这种错不报错、只是显示不对，只能靠断言。
"""
from __future__ import annotations

import importlib.util
import os
from importlib.machinery import SourceFileLoader
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.scenes.bambu.scene import BAMBU, CMD, RAW        # noqa: E402

#: v64：第一格标签是表达式（机器名·状态词），用 contains 断言。
LABELS_TAIL = ["剩余", "温湿度", "舱灯"]

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _cli():
    """把 `scripts/bambu` 当模块加载（没有 .py 后缀，得自己给 loader）。"""
    path = os.path.join(REPO, "scripts", "bambu")
    loader = SourceFileLoader("bambu_cli", path)
    spec = importlib.util.spec_from_loader("bambu_cli", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _page():
    # 这一页不读 ctx（没有登记 Metric，也不染色），传 None 是明确的：
    # 一旦哪天有人加回 ctx.tone()，这里会直接炸，而不是静默变白。
    # 契约测的是中文源文案：强制 zh，不受 site.json lang 影响。
    from panel.core import i18n
    i18n.set_lang("zh")
    return BAMBU.page(None)


def _cmds(acts) -> str:
    return " ".join(str((a.get("options") or {}).get("path", {}).get("value", ""))
                    for a in acts.build())


def _into(acts) -> str:
    return " ".join(str((a.get("options") or {}).get("targetVariable", {})
                        .get("value", "")) for a in acts.build())


class TestLayout(unittest.TestCase):
    def setUp(self):
        self.slots = _page().cells

    def test_ten_cells_two_identical_rows(self):
        self.assertEqual(len(self.slots), 10)
        for row, name in ((self.slots[:5], "P1S"), (self.slots[5:], "P2S")):
            merged = str(row[0].widget.label)
            self.assertIn(name + "·", merged, "合并格标签要点名机器")
            self.assertIn(".sv", merged, "状态词该读 sv（脚本拼好的）")
            self.assertEqual(str(row[1].widget.label), "速度·%s" % name)
            self.assertEqual([str(s.widget.label) for s in row[2:]],
                             LABELS_TAIL, "后三格两行必须一模一样")

    def test_temp_and_humidity_share_the_big_line(self):
        """主值是脚本拼好的 `22° 23%`，不是两个独立的格子。"""
        temp = self.slots[3].widget
        self.assertIn("$.p1s.tv", str(temp.value),
                      "主值该读 tv（喷嘴 + 湿度拼在脚本里）")
        self.assertIn("$.p1s.ts", str(temp.sub), "注脚该是热床")
        self.assertIn("$.p2s.tv", str(self.slots[8].widget.value))

    def test_only_one_temperature_cell_per_row(self):
        """一个温度格，不再拆喷嘴 / 热床两格。"""
        vals = [str(s.widget.value) for s in self.slots]
        self.assertEqual(sum("tv" in v for v in vals), 2)
        self.assertEqual(sum("noz" in v for v in vals), 0)

    def test_merged_cell_is_bar_on_big_and_pv(self):
        """合并格（第 1 格）：主值读 big、条读 pv，都是脚本拼好的。

        条的刻度用 pv 不用 pct：未打印时 pv=0（空条），而 pct 可能还
        留着上一单的 100——拿它画条会在"未打印"下面画一根满条。
        """
        merged = self.slots[0].widget
        self.assertEqual(merged.mode, "bar")
        self.assertIn("$.p1s.big", str(merged.value))
        self.assertIn("$.p1s.pv", str(merged.bar))
        self.assertIn("$.p2s.big", str(self.slots[5].widget.value))

    def test_speed_cell_reads_spd_t_and_hint(self):
        """速度格：主值档名、注脚提示语，都从脚本取。"""
        spd = self.slots[1].widget
        self.assertIn("$.p1s.spd_t", str(spd.value))
        self.assertIn("$.p1s.sp_sub", str(spd.sub))

    def test_temperature_is_plain_reading_not_a_meter(self):
        """温度不配条：条的满格是构建期常量，而目标是随材料变的。"""
        temp = self.slots[3].widget
        self.assertFalse(getattr(temp, "mode", "") == "bar")
        self.assertFalse(str(getattr(temp, "bar", "") or "").strip())


class TestActions(unittest.TestCase):
    def setUp(self):
        self.slots = _page().cells
        self.actions = _page().actions

    def test_only_speed_and_lamp_cells_are_pressable(self):
        """能按的只有速度档（2/7 格）和舱灯（5/10 格），其余不可按。

        速度格必须是 `speed <side> up`（升档循环）——不是 down、不是
        直接给档位数字。合并格是读数，挂 down 就是给误触开门。
        """
        for i, s in enumerate(self.slots):
            side = "p1s" if i < 5 else "p2s"
            if i in (1, 6):
                self.assertIsNotNone(s.down, "速度格必须能按")
                self.assertIn("speed %s up" % side, _cmds(s.down))
            elif i in (4, 9):
                self.assertIsNotNone(s.down, "舱灯格必须能按")
                self.assertIn("light %s" % side, _cmds(s.down))
            else:
                self.assertIsNone(s.down, "第 %d 格不该能按" % (i + 1))

    def test_knobs_are_one_per_machine(self):
        """K1 = P1S、K2 = P2S：条屏第一行必须点名，且不再出现 `both`。"""
        self.assertEqual(len(self.actions), 2)
        self.assertIn("P1S", str(self.actions[0].top))
        self.assertIn("P2S", str(self.actions[1].top))
        everything = " ".join(
            _cmds(a.acts) + " " + _cmds(a.rotate_left) + " " + _cmds(a.rotate_right)
            for a in self.actions)
        self.assertNotIn("both", everything,
                         "把两台塞进一颗键正是这一版要修掉的东西")

    def test_press_is_pause_rotate_is_speed(self):
        for a, side in zip(self.actions, ("p1s", "p2s")):
            self.assertIn("pause %s" % side, _cmds(a.acts))
            self.assertIn("speed %s down" % side, _cmds(a.rotate_left),
                          "左转该降一档")
            self.assertIn("speed %s up" % side, _cmds(a.rotate_right),
                          "右转该升一档")

    def test_strips_do_not_repeat_the_cells(self):
        """K1/K2 条屏里**不许**出现进度/剩余/任务名——那是"跟上面重复"的根。"""
        for a in self.actions:
            strip = str(a.top) + str(a.big) + str(a.bottom)
            for field in ("pct", "rem", "eta_t", "job"):
                self.assertNotIn(field, strip, "条屏复述了格子：%s" % field)

    def test_big_word_is_what_the_press_will_do(self):
        """大字是这台"按下去会变成什么"（`pt`），不是"现在是什么"。"""
        self.assertIn("$.p1s.pt", str(self.actions[0].big))
        self.assertIn("$.p2s.pt", str(self.actions[1].big))

    def test_every_action_writes_back_the_state(self):
        """写命令自己回整份状态：不写回去，屏上就只能等 10 秒轮询。"""
        things = [self.slots[i].down for i in (1, 4, 6, 9)]
        for a in self.actions:
            things += [a.acts, a.rotate_left, a.rotate_right]
        for acts in things:
            self.assertIn(RAW, _into(acts), "动作没写回 bambu_raw")
            self.assertNotIn("%s stat" % CMD, _cmds(acts),
                             "v52 起不该再跟第二条 stat（那是 2.2 秒的来源）")


class TestAck(unittest.TestCase):
    """回执：每台一份、读自己的、不许串台。"""

    def setUp(self):
        self.actions = _page().actions
        self.vars = {v.name: v for v in BAMBU.vars()}

    def test_only_one_variable_is_needed(self):
        self.assertEqual(list(self.vars), [RAW],
                         "v51 那两条 ack 变量被整份状态取代了")

    def test_strips_read_their_own_receipt(self):
        self.assertIn("$.p1s.msg", str(self.actions[0].bottom))
        self.assertNotIn("$.p2s.msg", str(self.actions[0].bottom))
        self.assertIn("$.p2s.msg", str(self.actions[1].bottom))
        self.assertNotIn("$.p1s.msg", str(self.actions[1].bottom))


class TestAckPrecedence(unittest.TestCase):
    """回执的 `||` 优先级：v51 第一次上机就踩了，条屏按完纹丝不动。

    `ack || t == '空闲' ? '没在打' : …` 会被读成
    `(ack || t == '空闲') ? … : …`——只要回执非空，屏上永远显示"没在打"。
    这种错**不报错、只是显示不对**，只能靠断言括号。
    """

    def test_fallback_is_parenthesized(self):
        for a in _page().actions:
            src = str(a.bottom)
            self.assertIn("|| ((", src, "三元兜底必须被一对括号包住")
            self.assertTrue(src.startswith("join(jsonpath("),
                            "`||` 左边应该是回执本身，不是三元的一部分")

    def test_no_bare_text_fallback(self):
        for a in _page().actions:
            self.assertNotIn("|| 按一下", str(a.bottom),
                             "纯文字兜底不加引号就是语法错，整行空白")


class TestCliParse(unittest.TestCase):
    """脚本侧拼字的逻辑（纯函数，不碰网络）。

    `tv` / `ts` / `pt` 在脚本里拼，是因为表达式沙箱不会"有湿度才写 %"，
    也不会把 `gcode_state` 翻成"按下去会变什么"。这几个字段错了，屏上
    不会报错，只会显示得像台正常的坏机器。
    """

    def setUp(self):
        self.cli = _cli()

    def _payload(self, state="RUNNING", hum=23, noz=220, bed=60):
        return {
            "gcode_state": state,
            "nozzle_temper": noz,
            "bed_temper": bed,
            "mc_percent": 42,
            "mc_remaining_time": 84,
            "subtask_name": "测试件",
            "lights_report": [{"node": "chamber_light", "mode": "on"}],
            "ams": {"ams": [{"id": "0", "humidity": "4", "humidity_raw": "23"}]},
        }

    def test_tv_is_nozzle_and_humidity_on_one_line(self):
        d = self.cli._parse(self._payload())
        self.assertEqual(d["tv"], "220° 23%")
        self.assertEqual(d["ts"], "床 60°")

    def test_tv_drops_the_percent_sign_without_ams(self):
        """没有 AMS 时不能写出 `220° —%`。"""
        p = self._payload()
        p["ams"] = {"ams": []}
        d = self.cli._parse(p)
        self.assertEqual(d["tv"], "220°")

    def test_merged_trio_running(self):
        """v64 合并格三件套：在打时 sv=打印中、big=百分比、pv=刻度。"""
        d = self.cli._parse(self._payload("RUNNING"))
        self.assertEqual(d["sv"], "打印中")
        self.assertEqual(d["big"], "42%")
        self.assertEqual(d["pv"], 42)
        self.assertEqual(d["sp_sub"], "按一下升档")

    def test_merged_trio_idle_says_not_printing(self):
        """空闲/完成/失败都归"未打印"，条刻度归零。

        pv 归零是关键：mc_percent 在 FINISH 后还是 100，拿它画条会在
        「未打印」下面画一根满条——比不画更误导。
        """
        for state in ("IDLE", "FINISH", "FAILED"):
            p = self._payload(state)
            p["mc_percent"] = 100
            d = self.cli._parse(p)
            self.assertEqual(d["sv"], "未打印", state)
            self.assertEqual(d["big"], "未打印", state)
            self.assertEqual(d["pv"], 0, state)
            self.assertEqual(d["sp_sub"], "打印中可调", state)

    def test_merged_trio_pause_keeps_percent(self):
        """暂停保留百分比——人要知道停在哪。"""
        d = self.cli._parse(self._payload("PAUSE"))
        self.assertEqual(d["sv"], "暂停")
        self.assertEqual(d["big"], "42%")
        self.assertEqual(d["pv"], 42)

    def test_offline_fallback_has_the_trio(self):
        """连不上的兜底不是空 dict：缺 sv/big 时屏上像"渲染坏了"。"""
        d = self.cli._offline()
        self.assertEqual(d["ok"], 0)
        self.assertEqual(d["sv"], "离线")
        self.assertEqual(d["big"], "离线")
        self.assertEqual(d["pv"], 0)

    def test_speed_base_trusts_pending_over_stale_report(self):
        """升档基数信自己刚发的（pending），不信机器滞后的报表。

        2026-12-05 实测：P2S 收到 print_speed 4 后报表里 spd_lvl 滞留 3
        超过 8 秒。拿报表当基数，连按四下全是 3→4，屏上"狂暴"卡死。
        这条守的是 cmd_speed 里那段"mine 优先"的注释不被删掉。
        """
        import inspect
        src = inspect.getsource(self.cli.cmd_speed)
        self.assertIn("mine", src, "pending 优先的基数逻辑没了")
        self.assertIn("PENDING_TTL", src)

    def test_pt_is_what_the_press_would_do(self):
        self.assertEqual(self.cli._parse(self._payload("RUNNING"))["pt"], "暂停")
        self.assertEqual(self.cli._parse(self._payload("PAUSE"))["pt"], "继续")
        self.assertEqual(self.cli._parse(self._payload("FINISH"))["pt"], "空闲")

    def test_long_job_name_is_clipped_for_the_footnote(self):
        """注脚只有 96px：30 字的任务名会被 shrink 到 9px，字还在但读不了。"""
        p = self._payload()
        p["subtask_name"] = "移动充电宝(可更换电池21700)"
        job = self.cli._parse(p)["job"]
        self.assertTrue(job.endswith("…"), job)
        self.assertLessEqual(sum(2 if ord(c) > 0x2E7F else 1 for c in job), 17)

    def test_short_job_name_is_left_alone(self):
        p = self._payload()
        p["subtask_name"] = "7号电池转5号电池"
        self.assertEqual(self.cli._parse(p)["job"], "7号电池转5号电池")


class TestHomeOffline(unittest.TestCase):
    def test_offline_branch_comes_first(self):
        e = str(BAMBU.home_value())
        self.assertIn("离线", e)
        self.assertLess(e.find("离线"), e.find("$.p1s.st"),
                        "先判离线再看读数，否则兜底值会伪装成正常")

    def test_var_declared_as_trigger(self):
        vs = {v.name: v for v in BAMBU.vars()}
        self.assertIn(RAW, vs)
        self.assertEqual(vs[RAW].written_by, "trigger")
        self.assertEqual(vs[RAW].default, "{}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
