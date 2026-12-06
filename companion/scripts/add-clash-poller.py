#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wire the side router's /cgi-bin/clashpanel.cgi into Companion.

和 add-net-poller.py 是同一个套路，只是换了一台机器和一个端点：

  1. `instances` 加一条 generic-http 连接指向 旁路由（site.json clash.host）
  2. `trigger` 每 2 秒 GET 一次，整个 JSON 进 `clash_raw`
  3. 不再给每个字段建变量——面板侧用 jsonpath 直接从 clash_raw 取

为什么 10 秒而不是 NET 的 5 秒：mihomo 的速率是"两次采样差分"算的，
采样越密，抖动越大（一次 curl 3ms 的延迟就能让这一格从 300K 跳到 900K）。
10 秒一个点，屏幕上不至于乱跳。

Companion 退出时会把内存里的表写回磁盘，所以必须先退出再跑这个脚本。
"""
import json
import os

import importlib.util as _ilu
_sp = _ilu.spec_from_file_location("panel_kit_site",
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "panel", "core", "site.py"))
_site = _ilu.module_from_spec(_sp); _sp.loader.exec_module(_site)

import shutil
import sqlite3
import sys
import time


def _interval():
    """Single source of truth: tools/panel-triggers.py INTERVALS.

    The bootstrap only creates the trigger; the interval belongs to the
    triggers tool. Loading it here keeps a fresh install and an existing
    install in sync instead of maintaining two numbers.
    """
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__)))), "tools", "panel-triggers.py")
    spec = importlib.util.spec_from_file_location("pk_triggers", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        return mod.INTERVALS['clash-poll']
    except KeyError:
        raise SystemExit(
            'this poller is retired (not in tools/panel-triggers.py INTERVALS); '
            're-add it there first if you really want it back')

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")

CONN_ID = "conn-clash"
INTERVAL = _interval()
TRIGGER_ID = "trigger:clash-poll"
RAW_VAR = "clash_raw"
ROUTER = _site.get("clash.host", "")

CONNECTION = {
    "moduleInstanceType": "connection",
    "moduleId": "generic-http",
    "moduleVersionId": "3.2.0",
    "updatePolicy": "stable",
    "sortOrder": 31,
    "label": "Clash",
    "isFirstInit": False,
    "config": {
        "prefix": "http://" + ROUTER,
        "proxyAddress": "",
        "authType": "none",
        "authUser": "",
        "rejectUnauthorized": False,
        "insecureHTTPParser": False,
    },
    "secrets": {"authPassword": ""},
    "lastUpgradeIndex": 3,
    "enabled": True,
}


def opt(value, expression=False):
    return {"value": value, "isExpression": expression}


def trigger_control():
    return {
        "type": "trigger",
        "options": {"name": "Clash Poll", "enabled": True, "sortOrder": 2},
        "actions": [
            {
                "type": "action",
                "id": "act-clash-http",
                "definitionId": "get",
                "connectionId": CONN_ID,
                "options": {
                    "url": opt("/cgi-bin/clashpanel.cgi"),
                    "header": opt(""),
                    "contenttype": opt("application/json"),
                    "jsonResultDataVariable": opt(RAW_VAR),
                    "result_stringify": opt(False),
                    "statusCodeVariable": opt("clash_api_code"),
                },
                "upgradeIndex": None,
            },
        ],
        "condition": [],
        "events": [{
            "id": "evt-clash-interval",
            "type": "interval",
            "enabled": True,
            "options": {"seconds": _interval()},
        }],
        "localVariables": [],
    }


def ensure_var(cur, name, desc, default):
    if cur.execute("select 1 from custom_variables where id=?", (name,)).fetchone():
        return False
    order = cur.execute(
        "select max(json_extract(value,'$.sortOrder')) from custom_variables"
    ).fetchone()[0] or 0
    cur.execute("insert into custom_variables (id, value) values (?, ?)", (name, json.dumps({
        "description": desc, "defaultValue": default, "persistCurrentValue": False,
        "sortOrder": order + 1, "collectionId": None,
    }, ensure_ascii=False)))
    return True


def main():
    if os.popen("pgrep -f '/Applications/Companion.app/Contents/MacOS/Companion'").read().strip():
        print("ERROR: Companion is running - quit it first.")
        return 1

    shutil.copy2(DB, DB + f".bak-clash-{time.strftime('%Y%m%d-%H%M%S')}")
    con = sqlite3.connect(DB)
    cur = con.cursor()

    cur.execute("insert or replace into instances (id, value) values (?, ?)",
                (CONN_ID, json.dumps(CONNECTION, ensure_ascii=False)))
    cur.execute("insert or replace into controls (id, value) values (?, ?)",
                (TRIGGER_ID, json.dumps(trigger_control(), ensure_ascii=False)))

    added = []
    if ensure_var(cur, RAW_VAR, "Raw /cgi-bin/clashpanel.cgi response", "{}"):
        added.append(RAW_VAR)
    if ensure_var(cur, "clash_api_code", "HTTP status of the Clash poll", "0"):
        added.append("clash_api_code")

    con.commit()
    con.close()
    print(f"instances: {CONN_ID} (generic-http -> http://{ROUTER})")
    print("control:   %s (interval %ds)" % (TRIGGER_ID, INTERVAL))
    if added:
        print("vars added: " + ", ".join(added))
    return 0


if __name__ == "__main__":
    sys.exit(main())
