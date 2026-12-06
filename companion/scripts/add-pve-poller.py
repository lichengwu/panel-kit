#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wire the router's /cgi-bin/pvepanel.cgi into Companion, no external process.

和 add-net-poller.py 是同一个形状，只差三件事：

  1. 连接用 `conn-pve`，但 prefix 从 `site.json pve.api`
     改成路由器 —— 面板打的是路由器的聚合 CGI，不是 PVE 本身。PVE 令牌在
     路由器 `/etc/pve-panel.conf` 里，Companion 的库里不落第二份。
  2. 只建**两个**变量：`pve_raw`（整份 JSON）和 `pve_api_code`。NET 那边
     还摊了 25 个字段变量，是本项目早期留下的；现在页面一律 `jsonpath`
     直接从 raw 里取（见 scenes/net/scene.py 顶部），PVE 不重复那个弯路。
  3. 15 秒一跳：节点 CPU 是瞬时值，5 秒会让同一台在 3% 和 40% 之间跳。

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
        return mod.INTERVALS['pve-poll']
    except KeyError:
        raise SystemExit(
            'this poller is retired (not in tools/panel-triggers.py INTERVALS); '
            're-add it there first if you really want it back')

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")

CONN_ID = "conn-pve"
INTERVAL = _interval()
TRIGGER_ID = "trigger:pve-poll"
RAW_VAR = "pve_raw"
CODE_VAR = "pve_api_code"

#: 面板取数据的那台机器 —— 路由器跑聚合 CGI，不直连 8006。
ROUTER = "http://" + _site.get("router.host", "")


def opt(value, expression=False):
    return {"value": value, "isExpression": expression}


def http_action():
    return {
        "type": "action",
        "id": "act-pve-http",
        "definitionId": "get",
        "connectionId": CONN_ID,
        "options": {
            "url": opt("/cgi-bin/pvepanel.cgi"),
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
        "options": {"name": "PVE Poll", "enabled": True, "sortOrder": 2},
        "actions": [http_action()],
        "condition": [],
        "events": [{
            "id": "evt-pve-interval",
            "type": "interval",
            "enabled": True,
            "options": {"seconds": _interval()},
        }],
        "localVariables": [],
    }


def connection():
    """沿用 conn-pve 的 id，只改 prefix —— 控件里写的是 `conn-pve`。

    不动 moduleId / 版本：它本来就是 generic-http，原来是为了直连 8006 建的，
    建了之后一直没用上（authType 是 none，PVE 根本不认）。
    """
    return {
        "moduleInstanceType": "connection",
        "moduleId": "generic-http",
        "moduleVersionId": "3.2.0",
        "updatePolicy": "stable",
        "sortOrder": 10,
        "label": "PVE",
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

    shutil.copy2(DB, DB + f".bak-pvepoll-{time.strftime('%Y%m%d-%H%M%S')}")
    con = sqlite3.connect(DB)
    cur = con.cursor()

    cur.execute("insert or replace into instances (id, value) values (?, ?)",
                (CONN_ID, json.dumps(connection(), ensure_ascii=False)))
    cur.execute("insert or replace into controls (id, value) values (?, ?)",
                (TRIGGER_ID, json.dumps(trigger_control(), ensure_ascii=False)))

    added = []
    if ensure_var(cur, RAW_VAR, "Raw /cgi-bin/pvepanel.cgi response", "{}"):
        added.append(RAW_VAR)
    if ensure_var(cur, CODE_VAR, "HTTP status of the PVE poll", "0"):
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
