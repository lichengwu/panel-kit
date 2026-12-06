"""Bambu speed write-path regression: sequence_id must be unique per session.

Root cause (2026-12-06): cmd_speed used _open(), which sends pushall with
sequence_id "1" and then print_speed with sequence_id "1" on the SAME MQTT
connection. The printer treated the second request as a duplicate and ignored
it, so P2S speed never changed and the optimistic value was reverted by the
next stat poll. light/pause were unaffected because they use _send_only (a
fresh connection with a single request).

This test mocks only the network layer of the real Conn (connect/subscribe/
wait_report/publish/close); next_seq/send/_open/cmd_speed stay real. It never
opens a socket, so it is safe to run while a printer is printing.
"""
from __future__ import annotations

import importlib.util
import json
import os
import unittest
from importlib.machinery import SourceFileLoader
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load() -> Any:
    loader = SourceFileLoader("bambu_seq_test", os.path.join(ROOT, "scripts", "bambu"))
    spec = importlib.util.spec_from_loader("bambu_seq_test", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class TestSpeedSequenceId(unittest.TestCase):
    def setUp(self):
        self.mod = _load()
        self.sent = []
        sent = self.sent

        def fake_publish(self, topic, payload):
            sent.append((topic, payload))
            return True

        self.mod.Conn.connect = lambda self, timeout=5.0: True
        self.mod.Conn.subscribe = lambda self, topic: True
        self.mod.Conn.wait_report = lambda self, timeout=5.0: {
            "gcode_state": "RUNNING", "spd_lvl": 2}
        self.mod.Conn.publish = fake_publish
        self.mod.Conn.close = lambda self: None
        self.mod._conf = lambda: {"p2s": {"host": "h", "serial": "s", "code": "c"}}
        self.mod._load_cache = lambda: ({"p2s": {"ok": 1, "spd": 2, "spd_t": "标准", "st": "打印中"}}, {})
        self.mod._save_cache = lambda box, pend: None
        self.emitted = []
        self.mod._emit = lambda obj: self.emitted.append(obj)

    def test_pushall_and_speed_have_distinct_sequence_ids(self):
        rc = self.mod.cmd_speed(["p2s", "up"])
        self.assertEqual(rc, 0)
        ids = []
        for _topic, payload in self.sent:
            body = json.loads(payload)
            for node in body.values():
                if isinstance(node, dict) and "sequence_id" in node:
                    ids.append(node["sequence_id"])
        self.assertEqual(len(ids), 2, "expected pushall + print_speed")
        self.assertEqual(len(set(ids)), 2,
                         f"sequence_id reused within one session: {ids}")
        # the second request must be the speed command
        last = json.loads(self.sent[-1][1])
        self.assertEqual(last["print"]["command"], "print_speed")

    def test_speed_level_advances_from_report(self):
        self.mod.cmd_speed(["p2s", "up"])
        box = self.emitted[-1]
        # report spd_lvl=2 (标准) -> up -> 3 (运动)
        self.assertEqual(box["p2s"]["spd"], 3)


if __name__ == "__main__":
    unittest.main()
