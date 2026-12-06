#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Mac 的本机脚本接成面板的数据源，不需要任何常驻进程。

建的东西（和已有的 trigger:net-poll / trigger:pve-poll 同构）：

    trigger:host-poll   每 1 秒一条 exec
        `~/.local/bin/macstat` → host_raw   系统指标

（2026-11-29 起只剩这一条：串流那套随 K1 换成桌面灯一起删掉了。
这个脚本是 2026-11-08 的一次性工具，日常改间隔请用
`tools/panel-triggers.py`——那份才是唯一真相。）

为什么是 exec 而不是 HTTP
------------------------
别的三个源都是路由器上的 CGI，面板用 generic-http 连接去 GET。这台 Mac
上走不通：**launchd 在这台机器上装不了**（`launchctl bootstrap` 报
`Input/output error`，非沙箱环境同样失败），没有守护进程就没有常驻 HTTP
服务。而 Companion 的 `exec` 动作带 `targetVariable`，stdout 直接进变量，
效果一样、还少一个进程。实测已验证（2026-11-08）。

为什么 5 秒
----------
macstat 热跑约 0.1 秒（CPU 靠上次 tick 差分，不 sleep），5 秒的窗口能让
CPU 百分比稳定，又不至于让"按一下串流开关"等太久才看到状态变化。

Companion 会在退出时用内存里的表重写库，所以写之前**必须先停掉它**。
这个脚本会自己停、自己起。
"""
import json
import os
import sqlite3
import subprocess
import sys
import time

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")
TRIGGER_ID = "trigger:host-poll"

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
        return mod.INTERVALS['host-poll']
    except KeyError:
        raise SystemExit(
            'this poller is retired (not in tools/panel-triggers.py INTERVALS); '
            're-add it there first if you really want it back')
BIN = os.path.expanduser("~/.local/bin")
CWD = os.path.expanduser("~")
INTERVAL = _interval()

#: (动作 id 后缀, 命令, 目标变量, 超时 ms)
JOBS = [
    ("sys", os.path.join(BIN, "macstat"), "host_raw", 8000),
]


def _exec_action(key: str, command: str, into: str, timeout_ms: int) -> dict:
    return {
        "type": "action",
        "id": "act-mac-%s" % key,
        "definitionId": "exec",
        "connectionId": "internal",
        "upgradeIndex": None,
        "options": {
            # cwd 必须给绝对路径：不给就是 Companion 进程自己的工作目录，
            # 而它是被 LaunchServices 从 `/` 拉起来的。
            "path": {"value": command, "isExpression": False},
            "cwd": {"value": CWD, "isExpression": False},
            "timeout": {"value": timeout_ms, "isExpression": False},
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
    if not os.path.exists(DB):
        print("找不到数据库：%s" % DB, file=sys.stderr)
        return 1

    # 两个脚本都得在、且能跑——装错了在库里写一条永远失败的触发器，
    # 比直接报错难查得多。
    for path in (os.path.join(BIN, "macstat"),):
        if not (os.path.isfile(path) and os.access(path, os.X_OK)):
            print("缺可执行文件：%s" % path, file=sys.stderr)
            return 1
    for _, cmd, _, _ in JOBS:
        # 命令可能带参数，取第一段判存在
        first = cmd.split()[0]
        if not os.access(first, os.X_OK):
            print("不能执行：%s" % first, file=sys.stderr)
            return 1

    stop_companion()

    trigger = {
        "type": "trigger",
        "options": {"name": "MAC Poll", "enabled": True, "sortOrder": 10},
        "events": [{
            "id": "evt-mac-interval",
            "type": "interval",
            "enabled": True,
            "options": {"seconds": INTERVAL},
        }],
        "condition": [],
        "localVariables": [],
        "actions": [_exec_action(k, c, v, t) for k, c, v, t in JOBS],
    }

    con = sqlite3.connect(DB)
    try:
        con.execute("insert or replace into controls(id, value) values(?, ?)",
                    (TRIGGER_ID, json.dumps(trigger, ensure_ascii=False)))
        # 变量本身由 panel 的 VarDecl 建；这里兜一层是为了"只跑这个脚本、
        # 不重新 apply"时也能立刻有值可写（exec 写一个不存在的变量会刷
        # `Unknown name` 警告，而 HOME 每 1 秒轮询一次）。
        for _, _, name, _ in JOBS:
            row = {
                "description": "macstat 输出（一行 JSON）",
                "defaultValue": "{}",
                "persistCurrentValue": False,
                "sortOrder": 300,
                "collectionId": None,
            }
            cur = con.execute("select value from custom_variables where id=?",
                              (name,)).fetchone()
            if cur is None:
                con.execute("insert into custom_variables(id, value) values(?, ?)",
                            (name, json.dumps(row, ensure_ascii=False)))
        con.commit()
    finally:
        con.close()

    print("已写入 %s（每 %d 秒）" % (TRIGGER_ID, INTERVAL))
    for key, cmd, into, _ in JOBS:
        print("  %-4s %s  →  %s" % (key, cmd.replace(CWD, "~"), into))

    # 裸 open -a 会被宿主注入的 ELECTRON_RUN_AS_NODE=1 变成 Node 解释器
    # （秒退、退出码 0、无日志、屏幕黑着）。唯一出处 panel/core/applaunch.py，
    # 根因见 docs/incident-20261121-companion-起不来.md。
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
