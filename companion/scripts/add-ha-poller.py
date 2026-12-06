#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wire the router's /cgi-bin/hapanel.cgi into Companion, no external process.

和 add-pve-poller.py 同一个形状，三处不同：

  1. 连接是**新建的** `conn-ha-api`。不能复用库里的 `conn-ha`：那个是
     Home Assistant 模块的 WebSocket 连接（发动作用的），generic-http 的
     `get` 动作挂在它上面跑不起来。名字里的 `-api` 就是提醒这个区别。
  2. **5 秒**一跳（PVE 是 15 秒）。用户在 2026-10-31 明确要 5 秒：这块屏
     最常做的事是开关灯，10 秒会有"按完盯着屏幕等它变"的感觉。HA 那边一次
     模板渲染 2.8ms、路由器一次 CGI 约 60ms，5 秒完全跑得动。
  3. 只建两个变量（`ha_raw` / `ha_api_code`），字段一律 jsonpath 现取。

Companion 会在退出时按内存重写这些表，所以**它不能在运行时写库**。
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
        return mod.INTERVALS['ha-poll']
    except KeyError:
        raise SystemExit(
            'this poller is retired (not in tools/panel-triggers.py INTERVALS); '
            're-add it there first if you really want it back')

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")

CONN_ID = "conn-ha-api"
INTERVAL = _interval()
TRIGGER_ID = "trigger:ha-poll"
RAW_VAR = "ha_raw"
CODE_VAR = "ha_api_code"

#: 面板取数据的那台机器 —— 路由器跑聚合 CGI，不直连 8123。
ROUTER = "http://" + _site.get("router.host", "")


def opt(value, expression=False):
    return {"value": value, "isExpression": expression}


def http_action():
    return {
        "type": "action",
        "id": "act-ha-http",
        "definitionId": "get",
        "connectionId": CONN_ID,
        "options": {
            "url": opt("/cgi-bin/hapanel.cgi"),
            "header": opt(""),
            "contenttype": opt("application/json"),
            "jsonResultDataVariable": opt(RAW_VAR),
            "result_stringify": opt(False),
            "statusCodeVariable": opt(CODE_VAR),
        },
        "upgradeIndex": None,
    }


def trigger_control():
    return {
        "type": "trigger",
        "options": {"name": "HA Poll", "enabled": True, "sortOrder": 3},
        "actions": [http_action()],
        "condition": [],
        "events": [{
            "id": "evt-ha-interval",
            "type": "interval",
            "enabled": True,
            "options": {"seconds": _interval()},
        }],
        "localVariables": [],
    }


def connection():
    """独立的 generic-http 连接，prefix 指向主路由。

    `updatePolicy` 跟 PVE / NET 保持一致（stable）：升级由人决定，
    不让模块在半夜自己换版本 —— 一条连接断了，四页数据一起空。
    """
    return {
        "moduleInstanceType": "connection",
        "moduleId": "generic-http",
        "moduleVersionId": "3.2.0",
        "updatePolicy": "stable",
        "sortOrder": 11,
        "label": "HA API",
        "isFirstInit": False,
        "config": {
            "prefix": ROUTER,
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

    shutil.copy2(DB, DB + f".bak-hapoll-{time.strftime('%Y%m%d-%H%M%S')}")
    con = sqlite3.connect(DB)
    cur = con.cursor()

    cur.execute("insert or replace into instances (id, value) values (?, ?)",
                (CONN_ID, json.dumps(connection(), ensure_ascii=False)))
    cur.execute("insert or replace into controls (id, value) values (?, ?)",
                (TRIGGER_ID, json.dumps(trigger_control(), ensure_ascii=False)))

    added = []
    if ensure_var(cur, RAW_VAR, "Raw /cgi-bin/hapanel.cgi response", "{}"):
        added.append(RAW_VAR)
    if ensure_var(cur, CODE_VAR, "HTTP status of the HA poll", "0"):
        added.append(CODE_VAR)

    con.commit()
    con.close()
    print(f"instances: {CONN_ID} (generic-http -> {ROUTER})")
    print("control:   %s (interval %ds)" % (TRIGGER_ID, INTERVAL))
    if added:
        print("vars added: " + ", ".join(added))
    return 0


if __name__ == "__main__":
    sys.exit(main())
