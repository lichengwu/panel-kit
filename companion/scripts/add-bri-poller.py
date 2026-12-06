#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「自动亮度」接成一条 Companion 触发器，不挂任何常驻进程。

它做的事和 `add-ha-poller.py` 同一个形状，只是动作从"取 JSON"换成
"跑脚本 + 设背光"：

    trigger:bri-poll   每 60 秒
      ├── exec  python3 scripts/bright     （读光照、算目标、写变量）
      └── internal set_brightness          （把结果发给硬件）

为什么两条动作而不是一条
--------------------
背光只能由 Companion 的 `set_brightness` 发（私有 HID 指令），而算法要读
HA、要算对数和平滑——表达式引擎两样都不擅长。所以切开：脚本负责"算"，
Companion 负责"发"。脚本的产出落在变量里，因此也能单独跑来看
（`./scripts/bright --dry`）。

为什么 60 秒
-----------
光照的变化尺度是分钟级（云过、开灯、拉窗帘），60 秒足够跟上；而每次要
一次 HA 往返（实测 1.6 秒），10 秒一跳纯属白烧 CPU。夜间黑屏也走这条
节拍，最多晚 60 秒黑——没人会盯着 00:00:00 那一秒。

`set_brightness` 的表达式是 `panel/core/context.py::_bri_now()` 的转录。
两处必须一致：**屏上那条条屏显示的，和这里真正发出去的，是同一个公式**。
改一处就要改另一处（v39 时两处一起写的，值一样）。
"""
import json
import os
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
        return mod.INTERVALS['bri-poll']
    except KeyError:
        raise SystemExit(
            'this poller is retired (not in tools/panel-triggers.py INTERVALS); '
            're-add it there first if you really want it back')

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")

TRIGGER_ID = "trigger:bri-poll"
INTERVAL = _interval()

#: 和 `context.py::_bri_now()` 同一条公式。`self` 在触发器里由 Companion
#: 解析成"面板自己的 surface"——如果哪天发现触发器里 self 不生效，改成
#: 具体的 `streamdock:xxxx` 即可，公式不需要动。
BRI_EXPR = (
    "($(custom:ui_bri_mode)) == 2 ? 0 "
    ": (($(custom:ui_bri_mode)) == 1 ? ($(custom:ui_bri)) * 5 "
    ": (($(custom:ui_night)) == 1 ? 0 : $(custom:ui_bri_auto_pct)))"
)


def opt(value, expression=False):
    return {"value": value, "isExpression": expression}


def exec_action():
    return {
        "type": "action",
        "id": "act-bri-scan",
        "definitionId": "exec",
        "connectionId": "internal",
        "options": {
            "path": opt("python3 %s/scripts/bright" % REPO),
            "cwd": opt(REPO),
            "timeout": opt(8000),
            # 不收回 stdout：脚本的产出直接写进变量（走 Companion 的 REST），
            # 比"用完 stdout 再解析"少一层格式约定。
            "targetVariable": opt(None),
        },
        "upgradeIndex": None,
    }


def brightness_action():
    return {
        "type": "action",
        "id": "act-bri-apply",
        "definitionId": "set_brightness",
        "connectionId": "internal",
        "options": {
            "surfaceId": opt("self"),
            "brightness": opt(BRI_EXPR, True),
        },
        "upgradeIndex": None,
    }


def trigger_control():
    return {
        "type": "trigger",
        "options": {"name": "Brightness Poll", "enabled": True, "sortOrder": 8},
        "actions": [exec_action(), brightness_action()],
        "condition": [],
        "events": [{
            "id": "evt-bri-interval",
            "type": "interval",
            "enabled": True,
            "options": {"seconds": INTERVAL},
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

    shutil.copy2(DB, DB + f".bak-bripoll-{time.strftime('%Y%m%d-%H%M%S')}")
    con = sqlite3.connect(DB)
    cur = con.cursor()

    for name, desc, default in (
        ("ui_bri_mode", "亮度模式：0=自动 1=手动 2=关屏", "0"),
        ("ui_bri_auto_pct", "自动模式下此刻该开多少（0-100）", "70"),
        ("ui_night", "夜间标记：1=0-7 点", "0"),
        ("ui_lux", "自动亮度用的环境光（lx）", "–"),
    ):
        print("  var %-16s %s" % (name, "新建" if ensure_var(cur, name, desc, default) else "已存在"))

    val = json.dumps(trigger_control(), ensure_ascii=False)
    if cur.execute("select 1 from controls where id=?", (TRIGGER_ID,)).fetchone():
        cur.execute("update controls set value=? where id=?", (val, TRIGGER_ID))
        print("  trigger %s 已更新" % TRIGGER_ID)
    else:
        cur.execute("insert into controls (id, value) values (?, ?)", (TRIGGER_ID, val))
        print("  trigger %s 已新建" % TRIGGER_ID)

    con.commit()
    con.close()
    print("done: %d 秒一次（exec bright + set_brightness）" % INTERVAL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
