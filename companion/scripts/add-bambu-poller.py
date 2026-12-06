#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把两台拓竹打印机接成面板的数据源，不需要任何常驻进程。

建的东西（和 `trigger:host-poll` / `trigger:nas-poll` 同构）：

    trigger:bambu-poll   每 10 秒一条 exec
        `scripts/bambu stat` → bambu_raw   两台状态

为什么 10 秒
-----------
打印是个慢过程，进度一分钟才动 1–2 个百分点。5 秒刷新只会让剩余时间在
`1:23` / `1:24` 之间来回跳，看着像抽风。代价是"按完键最多 10 秒才看到
变化"——所以场景里每次操作都跟在后面补一条 `bambu stat`（见
`panel/scenes/bambu/scene.py` 的 `_act`），把刷新提前到按键当场。

为什么不用 bambu-mcp
-------------------
那个 MCP 读 `BAMBU_IP` 这一组环境变量，一个进程只能连一台；两台要跑两个
实例，而面板的 exec 动作调 MCP 没有现成路子。自己写个脚本直连 MQTT，
和 `macstat` 一个套路，反而少两样东西要维护。

Companion 会在退出时用内存里的表重写库，所以写之前**必须先停掉它**。
这个脚本会自己停、自己起；`--no-restart` 时留给调用方起（`panel apply`
也要求它是停的，连着跑的时候省一次重启）。
"""
import argparse
import json
import os
import sqlite3
import sys
import time

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")
TRIGGER_ID = "trigger:bambu-poll"

# 启动 Companion 的方式与判活都从这里取，不再自己拼 open -a。
sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
from panel.core import applaunch                          # noqa: E402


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
        return mod.INTERVALS['bambu-poll']
    except KeyError:
        raise SystemExit(
            'this poller is retired (not in tools/panel-triggers.py INTERVALS); '
            're-add it there first if you really want it back')

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "scripts", "bambu")
CWD = ROOT
INTERVAL = _interval()
TIMEOUT = 15000
INTO = "bambu_raw"


def stop_companion() -> None:
    import subprocess
    subprocess.run(["pkill", "-x", "Companion"], capture_output=True)
    for _ in range(20):
        if subprocess.run(["pgrep", "-x", "Companion"],
                          capture_output=True).returncode != 0:
            return
        time.sleep(1)
    print("警告：Companion 没停下来，写到库里的东西可能被它覆盖", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-restart", action="store_true",
                    help="写完后不拉起 Companion（调用方会连着跑 panel apply）")
    args = ap.parse_args()

    if not os.path.exists(DB):
        print("找不到数据库：%s" % DB, file=sys.stderr)
        return 1
    if not (os.path.isfile(SCRIPT) and os.access(SCRIPT, os.X_OK)):
        print("缺可执行文件：%s" % SCRIPT, file=sys.stderr)
        return 1

    stop_companion()

    trigger = {
        "type": "trigger",
        "options": {"name": "BAMBU Poll", "enabled": True, "sortOrder": 11},
        "events": [{
            "id": "evt-bambu-interval",
            "type": "interval",
            "enabled": True,
            "options": {"seconds": INTERVAL},
        }],
        "condition": [],
        "localVariables": [],
        "actions": [{
            "type": "action",
            "id": "act-bambu-sys",
            "definitionId": "exec",
            "connectionId": "internal",
            "upgradeIndex": None,
            "options": {
                # cwd 必须给绝对路径：不给就是 Companion 进程自己的工作目录，
                # 而它是被 LaunchServices 从 `/` 拉起来的。
                "path": {"value": "%s stat" % SCRIPT, "isExpression": False},
                "cwd": {"value": CWD, "isExpression": False},
                "timeout": {"value": TIMEOUT, "isExpression": False},
                "targetVariable": {"value": INTO, "isExpression": False},
            },
        }],
    }

    con = sqlite3.connect(DB)
    try:
        con.execute("insert or replace into controls(id, value) values(?, ?)",
                    (TRIGGER_ID, json.dumps(trigger, ensure_ascii=False)))
        # 变量本身由 panel 的 VarDecl 建；这里兜一层是为了"只跑这个脚本、
        # 不重新 apply"时也能立刻有值可写。
        cur = con.execute("select value from custom_variables where id=?",
                          (INTO,)).fetchone()
        if cur is None:
            con.execute("insert into custom_variables(id, value) values(?, ?)",
                        (INTO, json.dumps({
                            "description": "scripts/bambu 输出（一行 JSON）",
                            "defaultValue": "{}",
                            "persistCurrentValue": False,
                            "sortOrder": 300,
                            "collectionId": None,
                        }, ensure_ascii=False)))
        con.commit()
    finally:
        con.close()

    print("已写入 %s（每 %d 秒）" % (TRIGGER_ID, INTERVAL))
    print("  %s stat  →  %s" % (SCRIPT.replace(os.path.expanduser("~"), "~"), INTO))

    # 裸 open -a 会被宿主注入的 ELECTRON_RUN_AS_NODE=1 变成 Node 解释器
    # （秒退、退出码 0、无日志、屏幕黑着）。唯一出处 panel/core/applaunch.py。
    if args.no_restart:
        print("Companion 仍是停的（--no-restart）。拉起来："
              "python3 tools/companion-check.py --restart")
        return 0

    ok, snap = applaunch.restart()
    if ok:
        print("Companion 已重启并确认 App 模式")
        return 0
    print("✗ 触发器已写库，但 Companion 启动自检没过：%s"
          % applaunch.explain(snap), file=sys.stderr)
    print("  排查：python3 tools/companion-check.py", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
