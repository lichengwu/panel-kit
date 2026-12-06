#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 NAS 采集器接成面板的数据源：`trigger:nas-poll` 每 30 秒 exec 一次。

建的东西（和 `trigger:host-poll` 同构）：

    trigger:nas-poll   每 30 秒一条 exec
        `scripts/nasstat`  → nas_raw   存储指标（一行 JSON）

为什么要重建这条触发器
--------------------
`trigger:nas-poll` 这条 id **库里本来就有**——它是 2026-10-31 那版 NAS 场景
留下的，2026-11-08 砍页之后成了孤儿（没人读它写的变量），2026-11-10 被
`tools/panel-triggers.py` 停用。停用的是"开关"，里面挂的还是当年的
`generic-http` GET，指向一个早已不存在的端点。

所以这里不是"新建"，是**换掉它的动作**：id 保留（间隔表、页面里的引用都
按 id 找它），actions 整段重写成 exec。只把它重新 enable 而不换动作，屏上
会得到一个每 30 秒打一次死端点的触发器，而 `nas_raw` 永远是 `{}`——
这种"跑着但没数据"的故障比不跑更难查。

Companion 会在退出时用内存里的表覆盖库，所以写之前必须先停掉它。这个脚本
自己停；`--no-restart` 时留给调用方起（panel apply 也要求它是停的，连着跑
的时候省一次重启）。

    python3 companion/scripts/add-nas-poller.py
    python3 companion/scripts/add-nas-poller.py --no-restart
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 启动 Companion 的方式与判活都从这里取，不再自己拼 open -a。
sys.path.insert(0, REPO)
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
        return mod.INTERVALS['nas-poll']
    except KeyError:
        raise SystemExit(
            'this poller is retired (not in tools/panel-triggers.py INTERVALS); '
            're-add it there first if you really want it back')
TRIGGER_ID = "trigger:nas-poll"

#: 30 秒。**不是 1 秒**：这是唯一一个采集本身就要 1.1 秒的源（SSH 往返
#: 180ms + 0.5 秒采样窗口 + 四次 smartctl），而它报的东西（空间、阵列、
#: 盘温、备份时间）变化尺度是小时。1 秒只会让 SSH 握手白烧 CPU。
INTERVAL = _interval()

#: exec 超时。采集实测 1.1 秒；给到 15 秒是留 SSH 慢启动和磁盘从休眠醒来
#: 的余量（`-n standby` 不唤醒，但插着盘在转的那一下要等）。Companion 的
#: 上限是 20 秒，撞上会被它杀掉——杀掉等于变量保持上一代的值，屏上看不出
#: "这次没采到"，所以宁可自己先死。
TIMEOUT = 15000

VAR = "nas_raw"


def exec_action(command: str, into: str) -> dict:
    return {
        "type": "action",
        "id": "act-nas-stat",
        "definitionId": "exec",
        "connectionId": "internal",
        "upgradeIndex": None,
        "options": {
            # cwd 必须绝对：不给就是 Companion 自己的 cwd，而它是被
            # LaunchServices 从 `/` 拉起来的。
            "path": {"value": command, "isExpression": False},
            "cwd": {"value": REPO, "isExpression": False},
            "timeout": {"value": TIMEOUT, "isExpression": False},
            "targetVariable": {"value": into, "isExpression": False},
        },
    }


def stop_companion() -> None:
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

    script = os.path.join(REPO, "scripts", "nasstat")
    if not (os.path.isfile(script) and os.access(script, os.X_OK)):
        # 装错了就会在库里留一条永远失败、屏上永远 `{}` 的触发器，
        # 那种故障比脚本本身报错难查十倍。
        print("缺可执行文件：%s（chmod +x）" % script, file=sys.stderr)
        return 1
    if not os.access("/usr/bin/ssh", os.X_OK):
        print("没有 /usr/bin/ssh，这条路走不通", file=sys.stderr)
        return 1

    stop_companion()

    con = sqlite3.connect(DB)
    try:
        row = con.execute("select value from controls where id = ?",
                          (TRIGGER_ID,)).fetchone()
        if row is None:
            # 第一次建：照 trigger:host-poll 的骨架造，漏字段会被 Companion
            # 当成旧版本迁移掉（见 add-host-poller.py 的同一条注释）。
            tpl = con.execute("select value from controls where id = ?",
                              ("trigger:host-poll",)).fetchone()
            if tpl is None:
                print("库里没有 trigger:host-poll 可作模板", file=sys.stderr)
                return 2
            d = json.loads(tpl[0])
            d["options"] = {"name": "NAS Poll", "enabled": True, "sortOrder": 20}
            d["events"] = [{"id": "evt-nas-interval", "type": "interval",
                            "enabled": True, "options": {"seconds": INTERVAL}}]
            d["actions"] = [exec_action(script, VAR)]
            new = True
        else:
            d = json.loads(row[0])
            d.setdefault("options", {})["enabled"] = True
            d["options"]["name"] = "NAS Poll"
            d["events"] = [{"id": "evt-nas-interval", "type": "interval",
                            "enabled": True, "options": {"seconds": INTERVAL}}]
            d["actions"] = [exec_action(script, VAR)]
            new = False

        con.execute("insert or replace into controls(id, value) values(?, ?)",
                    (TRIGGER_ID, json.dumps(d, ensure_ascii=False)))

        # 变量本身由 panel 的 VarDecl 建；这里兜一层是为了"只跑这个脚本、
        # 不重新 apply"时也能立刻有值可写。
        for name, desc in ((VAR, "nasstat 输出的存储指标（一行 JSON）"),
                           ("nas_check", "体检回执（scripts/nasact 输出的一行 JSON）")):
            if con.execute("select 1 from custom_variables where id = ?",
                           (name,)).fetchone() is None:
                con.execute(
                    "insert into custom_variables(id, value) values(?, ?)",
                    (name, json.dumps({"description": desc,
                                       "defaultValue": "{}",
                                       "persistCurrentValue": False,
                                       "sortOrder": 320, "collectionId": None},
                                      ensure_ascii=False)))
        con.commit()
    finally:
        con.close()

    print("%s %s（每 %d 秒）" % ("已新建" if new else "已改动作",
                                TRIGGER_ID, INTERVAL))
    print("  %s  →  %s" % (script.replace(os.path.expanduser("~"), "~"), VAR))

    if not args.no_restart:
        # 裸 open -a 会被宿主注入的 ELECTRON_RUN_AS_NODE=1 变成 Node 解释器
        # （秒退、退出码 0、无日志、屏幕黑着）。唯一出处 panel/core/applaunch.py，
        # 根因见 docs/incident-20261121-companion-起不来.md。
        ok, snap = applaunch.restart()
        if ok:
            print("Companion 已重启并确认 App 模式")
        else:
            print("✗ 触发器已写库，但 Companion 启动自检没过：%s"
                  % applaunch.explain(snap), file=sys.stderr)
            print("  排查：python3 tools/companion-check.py", file=sys.stderr)
            return 1
    else:
        print("Companion 仍是停的（--no-restart）。拉起来："
              "python3 tools/companion-check.py --restart")
    return 0


if __name__ == "__main__":
    sys.exit(main())
