#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wire the router's /cgi-bin/netpanel.cgi into Companion, no external process.

Two things are created, mirroring the existing trigger:pve-poll:
  1. an `instances` row for a generic-http connection pointed at site.json router.host
  2. a `trigger` control whose `interval` event fires every 1s:
       - one HTTP GET, the whole JSON lands in custom variable `net_raw`
       - 25 `custom_variable_set_value` actions pull single fields out of it
         with jsonpath() expressions

Companion rewrites these tables from memory on shutdown, so it must NOT be
running when this script writes.
"""
import json
import os

import importlib
import importlib.util as _ilu
from importlib.machinery import SourceFileLoader as _SFL
_ldr = _SFL("panel_kit_site",
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "panel", "core", "site.py"))
_sp = _ilu.spec_from_loader("panel_kit_site", _ldr)
assert _sp is not None
_site = _ilu.module_from_spec(_sp); _ldr.exec_module(_site)

import shutil
import sqlite3
import sys
import time
import uuid


def _interval():
    """Single source of truth: tools/panel-triggers.py INTERVALS.

    The bootstrap only creates the trigger; the interval belongs to the
    triggers tool. Loading it here keeps a fresh install and an existing
    install in sync instead of maintaining two numbers.
    """
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__)))), "tools", "panel-triggers.py")
    from importlib.machinery import SourceFileLoader
    _ldr = SourceFileLoader("pk_triggers", path)
    spec = importlib.util.spec_from_loader("pk_triggers", _ldr)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    _ldr.exec_module(mod)
    try:
        return mod.INTERVALS['net-poll']
    except KeyError:
        raise SystemExit(
            'this poller is retired (not in tools/panel-triggers.py INTERVALS); '
            're-add it there first if you really want it back')

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")

CONN_ID = "conn-net"
INTERVAL = _interval()
TRIGGER_ID = "trigger:net-poll"
RAW_VAR = "net_raw"

# Field name in netpanel.cgi -> custom variable (pre-formatted upstream).
#
# Single source of truth: the list is exactly the net_* single-field variables
# the assembled panel reads. Before 2026-12-05 this was a hand-written list of
# 30 fields; 17 of them were written every second and read by nothing. Reading
# a cell's own value goes through r("field") straight from net_raw, so a field
# only needs its own variable when something outside the NET page reads it
# (HOME sub rows, HUD strips). Adding a reader and declaring the variable in
# the scene is enough; this list follows automatically.
def _fields():
    import json
    import re
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    assemble = importlib.import_module("panel.core.build").assemble
    SCENES = importlib.import_module("panel.scenes").SCENES
    panel = assemble(SCENES)
    used = set()
    for c in panel.controls.values():
        used.update(re.findall(r"custom:(net_[a-z0-9_]+)", json.dumps(c.to_companion())))
    return sorted(f[len("net_"):] for f in used if f != "net_raw")


FIELDS = _fields()

CONNECTION = {
    "moduleInstanceType": "connection",
    "moduleId": "generic-http",
    "moduleVersionId": "3.2.0",
    "updatePolicy": "stable",
    "sortOrder": 30,
    "label": "Router",
    "isFirstInit": False,
    "config": {
        "prefix": "http://" + _site.get("router.host", ""),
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


def http_action():
    return {
        "type": "action",
        "id": "act-net-http",
        "definitionId": "get",
        "connectionId": CONN_ID,
        "options": {
            "url": opt("/cgi-bin/netpanel.cgi"),
            "header": opt(""),
            "contenttype": opt("application/json"),
            "jsonResultDataVariable": opt(RAW_VAR),
            "result_stringify": opt(False),
            "statusCodeVariable": opt("net_api_code"),
        },
        "upgradeIndex": None,
    }


def set_action(field):
    # a dead poll leaves every field empty; status must say so rather than "–"
    fallback = "OFFLINE" if field == "status" else "–"
    expr = f"join(jsonpath($(custom:{RAW_VAR}), \"$.{field}\"), '') || '{fallback}'"
    return {
        "type": "action",
        "id": f"act-net-{field}",
        "definitionId": "custom_variable_set_value",
        "connectionId": "internal",
        "upgradeIndex": None,
        "options": {
            "name": opt(f"net_{field}"),
            "value": opt(expr, True),
            "create": opt(True),
        },
        "children": {},
    }


def trigger_control():
    return {
        "type": "trigger",
        "options": {"name": "NET Poll", "enabled": True, "sortOrder": 1},
        "actions": [http_action()] + [set_action(f) for f in FIELDS],
        "condition": [],
        "events": [{
            "id": "evt-net-interval",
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

    shutil.copy2(DB, DB + f".bak-netpoll-{time.strftime('%Y%m%d-%H%M%S')}")
    con = sqlite3.connect(DB)
    cur = con.cursor()

    cur.execute("insert or replace into instances (id, value) values (?, ?)",
                (CONN_ID, json.dumps(CONNECTION, ensure_ascii=False)))
    cur.execute("insert or replace into controls (id, value) values (?, ?)",
                (TRIGGER_ID, json.dumps(trigger_control(), ensure_ascii=False)))

    added = []
    if ensure_var(cur, RAW_VAR, "Raw /cgi-bin/netpanel.cgi response", "{}"):
        added.append(RAW_VAR)
    if ensure_var(cur, "net_api_code", "HTTP status of the NET poll", "0"):
        added.append("net_api_code")

    con.commit()
    con.close()
    print(f"instances: {CONN_ID} (generic-http -> site router.host)")
    print("control:   %s (interval %ds, %d actions)" % (TRIGGER_ID, INTERVAL, len(FIELDS) + 1))
    if added:
        print("vars added: " + ", ".join(added))
    return 0


if __name__ == "__main__":
    sys.exit(main())
