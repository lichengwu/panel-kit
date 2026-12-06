"""Bambu speed write-path regression: speed must use the proven _send_only path.

Root cause (2026-12-06, revised after on-device feedback): cmd_speed used
_open(), which sends pushall and then print_speed on the SAME MQTT connection.
On P2S the printer reported "MQTT command validation failed" and never applied
the speed, so the optimistic value was reverted by the next stat poll.
light/pause were unaffected because they use _send_only (a fresh connection
with a single request). cmd_speed now uses _send_only too, reading state/level
from cache like cmd_light.

(An earlier hypothesis — duplicate sequence_id within one session — was
disproved by the on-device validation error; the fix is the write path, not
the sequence id.)

This test mocks only the network layer of the real Conn (connect/subscribe/
wait_report/publish/close); _send_only/cmd_speed stay real. It never opens a
socket, so it is safe to run while a printer is printing.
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
        self.mod._speed_now = lambda conf: 3
        self.mod._speed_log = lambda *a: None
        self.mod._speed_recent = lambda key, window=0.6: False
        self.mod._speed_mark = lambda key: None
        self.emitted = []
        self.mod._emit = lambda obj: self.emitted.append(obj)

    def test_speed_uses_single_request_send_only(self):
        rc = self.mod.cmd_speed(["p2s", "up"])
        self.assertEqual(rc, 0)
        # _send_only = one fresh connection, one request; no pushall on the
        # same session (that path made P2S report "MQTT command validation
        # failed" and drop the speed change).
        self.assertEqual(len(self.sent), 1, f"expected a single request, got {len(self.sent)}")
        body = json.loads(self.sent[0][1])
        self.assertEqual(body["print"]["command"], "print_speed")
        # match official SDK exactly: param string, NO sequence_id
        self.assertEqual(body["print"]["param"], "3")
        self.assertNotIn("sequence_id", body["print"])

    def test_speed_level_advances_from_report(self):
        self.mod.cmd_speed(["p2s", "up"])
        box = self.emitted[-1]
        # report spd_lvl=2 (标准) -> up -> 3 (运动)
        self.assertEqual(box["p2s"]["spd"], 3)

    def test_rejected_speed_reports_not_effective(self):
        # printer read-back still 2 after we sent 3 => rejected; honest receipt
        self.mod._speed_now = lambda conf: 2
        self.mod.cmd_speed(["p2s", "up"])
        box = self.emitted[-1]
        self.assertIn("未生效", box["p2s"]["msg"])


if __name__ == "__main__":
    unittest.main()
