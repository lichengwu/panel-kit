#!/usr/bin/env python3
"""改 Companion 触发器的轮询间隔，并保证「任务回执」那条存在。

为什么需要这个工具
----------------
触发器和页面不是一回事：页面由 `python3 -m panel apply` 从代码生成，触发器
从 2026-10-27 起一直只活在库里（当初由 `companion/scripts/add-*-poller.py`
一次性写入）。于是"把刷新改成 1 秒"这种事，翻遍仓库也找不到一处可改的地方
——它不在代码里。这个脚本把那张表搬进代码，改成一次 `apply` 就够。

    INTERVALS = {"net-poll": 1, ...}     ← 唯一的真相

规矩（和 apply 一样）
-------------------
Companion 退出时会用内存里的表覆盖库，所以**必须先停它**再写。这个脚本自己
做这件事：killall → 等它真的退 → 写 → open -a Companion。顺序反了，写完的
值在下一次退出时会被抹掉，而且不会报错。

    python3 tools/panel-triggers.py list          # 只看，不写库
    python3 tools/panel-triggers.py apply         # 停面板 → 写 → 起面板
    python3 tools/panel-triggers.py apply --dry-run
    python3 tools/panel-triggers.py apply --no-restart   # 面板已经是停的

退出码：0 正常，1 写库失败，2 前置条件不满足。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from panel.core import site as _site_mod  # noqa: E402
CACHE = _site_mod.CACHE_DIR

# 启动 Companion 的方式与判活都从这里取，不再自己拼 open -a。
sys.path.insert(0, REPO)
from panel.core import applaunch                          # noqa: E402

#: 触发器 id → 间隔秒数。`None` 表示**停用**（页面上已经没人读它的数据了）。
#:
#: 为什么 1 秒：数据源本身都是毫秒级的（netpanel.cgi 70ms、hapanel 25ms、
#: pvepanel 29ms），瓶颈原来在"每 5 秒才问一次"。2026-11-09 实测把四个
#: 触发器临时改成 1 秒跑了 90 秒：路由器 1 分钟负载 0.54→0.69，回包没有变慢。

INTERVALS = {
    "net-poll": 1,
    "ha-poll": 1,
    "pve-poll": 1,
    "host-poll": 1,
    "task-poll": 1,
    # 下面两条是 2026-11-08 砍页之后留下的孤儿：页面上没有任何控件读它们
    # 写的变量，但它们还在按 5/30 秒打端点。1 秒化的同时顺手关掉。
    "stock-poll": None,
    "sys-poll": None,
    # nas-poll 2026-11-12 复活了（NAS 场景回来了），**但它不是 1 秒**：
    # 它是唯一一个"采集本身要 1.1 秒"的源（SSH + 0.5 秒采样窗口），
    # 而空间/阵列/温度的变化尺度是小时。30 秒一次是原值，也是合理值。
    "nas-poll": 30,
    # bri-poll（2026-11-15）：自动亮度。60 秒一次，因为它每跳都要一次 HA
    # 往返（实测 1.6 秒），而光照的变化尺度是分钟级。**它不是 1 秒**：
    # 这条触发器的动作是 exec 脚本 + set_brightness，1 秒跳一次会把背光
    # 当 PWM 用，硬件和日志都受不了。
    "bri-poll": 60,
    # bambu-poll（2026-11-21）：两台拓竹的局域网 MQTT。10 秒一次——打印
    # 进度一分钟才动 1–2 个点，5 秒刷新只会让剩余时间在 1:23/1:24 之间跳。
    # 每条采集要 2.1 秒（两台并行各等一条报表），所以它比别的源"贵"，
    # 但它自己的节奏就是秒级以下无意义。
    "bambu-poll": 10,
}

#: **已经退役的触发器**：apply 时从库里删掉，不是停用。
#:
#: 停用和删除的差别在半年后：停用的那行还在 `list` 里，下一个人会以为
#: "关掉是有原因的，也许哪天要开回来"，于是它永远占着一个位置；而删掉
#: 之后要恢复就得重新写代码——那才是"确实不要了"的正确成本。
#:
#: tv-poll（2026-11-22 拆出 / 2026-11-29 删除）：K1 从串流换成桌面灯
#: （v56），`tv_raw` 没有任何控件读了。它当年的教训仍然有效，记在这里：
#: host-poll 1 秒化时把 `mac-tv status` 也带进去了，而那个探针当时是 SSH
#: 到 pve1——1 秒一次 = 86,400 次 SSH/天，六天把 pve1 日志灌了 26GB。
RETIRED = {
    "trigger:tv-poll": "2026-11-29 串流整套删除（K1 改桌面灯）",
    # clash-poll（2026-12-05）：NET 页 v42 起没有出口格，`clash_raw` 没有任何
    # 控件读，但这条触发器还在每 2 秒聚合 mihomo 的 41 个节点。路由器侧的
    # clashpanel / clashset 和 bootstrap 脚本都保留——要把出口格加回来，
    # 重新跑 companion/scripts/add-clash-poller.py 并把 "clash-poll": 2 加回
    # INTERVALS 即可。
    "trigger:clash-poll": "2026-12-05 出口格下线后无人读 clash_raw",
}

#: 任务回执：每秒 `cat` 一次 `tasks.json`，写进 `tasks_raw`。
#: 条屏的三态（进行中/成/败）全从这条变量读，见 `panel/core/feed.py`。
TASK_TRIGGER = {
    "id": "trigger:task-poll",
    "name": "Task Poll",
    "interval": 1,
    "command": "cat %s/tasks.json 2>/dev/null || echo '{}'" % CACHE,
    "variable": "tasks_raw",
}

#: 染色（2026-11-23）：每 5 秒按状态给格子改色，**不重启 Companion**。
#:
#: 它不拉数据——读的是上面那些 poller 已经写好的 `*_raw` 变量，只做「档位
#: 判定 + 往变了的那几格 POST 一次颜色」。实测一次 120ms（含 python 启动），
#: 稳定态零请求。
#:
#: 为什么 5 秒而不是 1 秒：人对"屏上颜色多久追上状态"的感知阈值就在这个
#: 量级，而 1 秒 = 8.6 万次解释器启动/天。也不该更慢——它现在是唯一让
#: 告警可见的东西，5 分钟的延迟没有意义了（那条路已经不重启了）。
TINT_TRIGGER = {
    "id": "trigger:tint-poll",
    "name": "Tint Poll",
    "interval": 5,
    "command": "/usr/bin/python3 %s/scripts/tint.py" % REPO,
    "variable": "tint_ret",
}


def connect(path: str = DB) -> sqlite3.Connection:
    if not os.path.exists(path):
        sys.exit("找不到数据库：%s" % path)
    return sqlite3.connect(path)


def read_all(conn) -> dict:
    return {cid: json.loads(val) for cid, val in
            conn.execute("select id, value from controls where id like 'trigger:%'")}


def show(rows: dict) -> None:
    for cid in sorted(rows):
        d = rows[cid]
        secs = [(e.get("options") or {}).get("seconds") for e in d.get("events", [])]
        on = (d.get("options") or {}).get("enabled", True)
        name = (d.get("options") or {}).get("name", "")
        state = "on " if on else "off"
        print("  %-22s %-14s %s  %s" % (cid, name, state,
                                        " · ".join("%ss" % s for s in secs) or "—"))


def stop_companion() -> bool:
    """停掉 Companion。返回 True 表示它本来在跑（跑完要拉起来）。"""
    running = subprocess.run(["pgrep", "-f", "MacOS/Companion"],
                             capture_output=True).returncode == 0
    if not running:
        return False
    subprocess.run(["killall", "Companion"], capture_output=True)
    for _ in range(100):
        if subprocess.run(["pgrep", "-f", "MacOS/Companion"],
                          capture_output=True).returncode != 0:
            return True
        time.sleep(0.1)
    sys.exit("Companion 10 秒还没退干净，什么都没写")


def start_companion() -> None:
    """用干净环境启动，并确认真的以 App 模式起来了。

    裸 `open -a Companion` 会被宿主注入的 `ELECTRON_RUN_AS_NODE=1` 变成
    Node 解释器（秒退、退出码 0、无日志、屏幕黑着）。启动方式与判活的唯一
    出处是 `panel/core/applaunch.py`；根因见
    `docs/incident-20261121-companion-起不来.md`。
    """
    ok, snap = applaunch.restart()
    if not ok:
        sys.exit("Companion 启动自检没过：%s\n"
                 "  触发器已写入库，但面板可能还是旧的。"
                 "排查：python3 tools/companion-check.py"
                 % applaunch.explain(snap))


def set_interval(d: dict, seconds: int) -> None:
    events = d.setdefault("events", [])
    if not events:
        events.append({"id": "evt-%s" % d.get("options", {}).get("name", "x").lower()
                       .replace(" ", "-"), "type": "interval", "enabled": True,
                       "options": {"seconds": seconds}})
    for e in events:
        if e.get("type") == "interval":
            e.setdefault("options", {})["seconds"] = seconds


def make_poll_trigger(template: dict, *, name: str, interval: int,
                      command: str, variable: str, sort_order: int,
                      timeout: int = 2000) -> dict:
    """照 `trigger:net-poll` 的骨架造一条，只换 id / 事件 / 动作。

    照抄骨架而不是手写：trigger 控件有 `condition` / `localVariables` 这些
    字段，漏一个就可能在加载时被 Companion 当成旧版本迁移掉。
    """
    slug = name.lower().replace(" ", "-")
    d = json.loads(json.dumps(template))
    d["options"] = {"name": name, "enabled": True, "sortOrder": sort_order}
    d["events"] = [{"id": "evt-%s-interval" % slug, "type": "interval",
                    "enabled": True, "options": {"seconds": interval}}]
    d["actions"] = [{
        "type": "action",
        "id": "act-%s-exec" % slug,
        "definitionId": "exec",
        "connectionId": "internal",
        "upgradeIndex": None,
        "options": {
            "path": {"value": command, "isExpression": False},
            "cwd": {"value": REPO, "isExpression": False},
            "timeout": {"value": timeout, "isExpression": False},
            "targetVariable": {"value": variable, "isExpression": False},
        },
    }]
    return d


def make_task_trigger(template: dict) -> dict:
    return make_poll_trigger(template, name=TASK_TRIGGER["name"],
                             interval=TASK_TRIGGER["interval"],
                             command=TASK_TRIGGER["command"],
                             variable=TASK_TRIGGER["variable"],
                             sort_order=2)


def apply(dry: bool, restart: bool) -> int:
    was_running = False
    if not dry:
        was_running = stop_companion()
    try:
        conn = connect()
        rows = read_all(conn)
        changed = []

        # 退役的触发器：**从库里删掉**。留着停用半年后没人说得清为什么。
        for cid, why in RETIRED.items():
            if cid in rows:
                if not dry:
                    conn.execute("delete from controls where id = ?", (cid,))
                changed.append("删除 %s（%s）" % (cid, why))
                rows.pop(cid, None)

        # mac→host 改名（v67）：旧触发器 id/变量名迁过来。
        if "trigger:mac-poll" in rows and "trigger:host-poll" not in rows:
            d = rows.pop("trigger:mac-poll")
            d["id"] = "trigger:host-poll"
            (d.setdefault("options", {}))["name"] = "Host Poll"
            for a in (d.get("actions") or []):
                o = a.get("options") or {}
                tv = o.get("targetVariable")
                if isinstance(tv, dict) and tv.get("value") == "mac_raw":
                    tv["value"] = "host_raw"
            if not dry:
                conn.execute("delete from controls where id = 'trigger:mac-poll'")
                conn.execute("insert into controls (id, value) values (?, ?)",
                             ("trigger:host-poll", json.dumps(d, ensure_ascii=False)))
            rows["trigger:host-poll"] = d
            changed.append("trigger:mac-poll → host-poll（变量 mac_raw→host_raw）")

        # 路径迁移：exec 命令里指向别的仓（旧私有仓）的脚本路径 → 本仓。
        # 开源后主线在 panel-kit，触发器还指着旧仓就会跑旧代码。
        import re as _re
        for cid, d in rows.items():
            for a in (d.get("actions") or []):
                o = a.get("options") or {}
                path = o.get("path")
                if not isinstance(path, dict):
                    continue
                cmd = path.get("value") or ""
                if "companion-kit" in cmd and "panel-kit" not in cmd:
                    new_cmd = _re.sub(r"/[^\s]*/companion-kit/", REPO + "/", cmd)
                    if new_cmd != cmd:
                        path["value"] = new_cmd
                        changed.append("%s 脚本路径迁到本仓" % cid)
                # 旧缓存路径
                if ".cache/n4panel" in cmd:
                    path["value"] = cmd.replace(".cache/n4panel", ".cache/panel-kit")
                    changed.append("%s 缓存路径迁移" % cid)
                # cwd 也要迁：脚本按绝对路径跑，但 cwd 决定相对路径解析
                cwd = o.get("cwd")
                if isinstance(cwd, dict) and "companion-kit" in (cwd.get("value") or ""):
                    cwd["value"] = REPO
                    changed.append("%s cwd 迁到本仓" % cid)

        for key, seconds in INTERVALS.items():
            cid = "trigger:" + key
            d = rows.get(cid)
            if d is None:
                print("  ! 库里没有 %s，跳过" % cid)
                continue
            want_on = seconds is not None
            if (d.get("options") or {}).get("enabled", True) != want_on:
                d.setdefault("options", {})["enabled"] = want_on
                changed.append("%s 启停 → %s" % (cid, "on" if want_on else "off"))
            if want_on:
                old = [(e.get("options") or {}).get("seconds") for e in d.get("events", [])]
                set_interval(d, seconds)
                if old != [seconds]:
                    changed.append("%s 间隔 %s → %ss" % (cid, old, seconds))

        if TASK_TRIGGER["id"] not in rows:
            template = rows.get("trigger:net-poll")
            if template is None:
                print("  ! 没有 trigger:net-poll 可作模板，建不了 task-poll")
                return 2
            rows[TASK_TRIGGER["id"]] = make_task_trigger(template)
            changed.append("新建 %s（每 %ss：%s → %s）"
                           % (TASK_TRIGGER["id"], TASK_TRIGGER["interval"],
                              TASK_TRIGGER["command"], TASK_TRIGGER["variable"]))
        else:
            d = rows[TASK_TRIGGER["id"]]
            if (d.get("actions") or [{}])[0].get("options", {}).get("path", {}).get("value") \
                    != TASK_TRIGGER["command"]:
                rows[TASK_TRIGGER["id"]] = make_task_trigger(
                    rows.get("trigger:net-poll") or d)
                changed.append("%s 命令已更新" % TASK_TRIGGER["id"])

        # 染色触发器：新建，或把命令/间隔改回目标值。
        if TINT_TRIGGER["id"] not in rows:
            template = rows.get("trigger:net-poll")
            if template is None:
                print("  ! 没有 trigger:net-poll 可作模板，建不了 tint-poll")
                return 2
            rows[TINT_TRIGGER["id"]] = make_poll_trigger(
                template, name=TINT_TRIGGER["name"],
                interval=TINT_TRIGGER["interval"], command=TINT_TRIGGER["command"],
                variable=TINT_TRIGGER["variable"], sort_order=12, timeout=8000)
            changed.append("新建 %s（每 %ss：%s → %s）"
                           % (TINT_TRIGGER["id"], TINT_TRIGGER["interval"],
                              TINT_TRIGGER["command"], TINT_TRIGGER["variable"]))
        else:
            d = rows[TINT_TRIGGER["id"]]
            cur = (d.get("actions") or [{}])[0].get("options", {}).get(
                "path", {}).get("value")
            old_secs = [(e.get("options") or {}).get("seconds")
                        for e in d.get("events", [])]
            if cur != TINT_TRIGGER["command"] or old_secs != [TINT_TRIGGER["interval"]]:
                rows[TINT_TRIGGER["id"]] = make_poll_trigger(
                    rows.get("trigger:net-poll") or d,
                    name=TINT_TRIGGER["name"], interval=TINT_TRIGGER["interval"],
                    command=TINT_TRIGGER["command"],
                    variable=TINT_TRIGGER["variable"],
                    sort_order=(d.get("options") or {}).get("sortOrder", 12),
                    timeout=8000)
                changed.append("%s 已同步（命令/间隔 → %ss）"
                               % (TINT_TRIGGER["id"], TINT_TRIGGER["interval"]))
        # 它要往一个变量里写回执（exec 动作必须有 targetVariable 才合法）。
        if not conn.execute("select 1 from custom_variables where id = ?",
                            (TINT_TRIGGER["variable"],)).fetchone():
            conn.execute(
                "insert into custom_variables (id, value) values (?, ?)",
                (TINT_TRIGGER["variable"], json.dumps({
                    "description": "Last tint.py run output",
                    "defaultValue": "",
                    "persistCurrentValue": False,
                    "sortOrder": 99,
                    "collectionId": None,
                }, ensure_ascii=False)))
            changed.append("新建变量 %s" % TINT_TRIGGER["variable"])

        if not changed:
            print("触发器已经是目标状态，什么都没写")
            return 0

        for line in changed:
            print("  · " + line)
        if dry:
            print("（--dry-run，没有写库）")
            return 0

        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(DB, DB + ".triggers-%s.bak" % stamp)
        for cid, d in rows.items():
            conn.execute("insert or replace into controls(id, value) values (?, ?)",
                         (cid, json.dumps(d, ensure_ascii=False)))
        conn.commit()
        print("已写入 %d 条触发器（备份 db.triggers-%s.bak）" % (len(rows), stamp))
        return 0
    finally:
        if was_running and restart:
            start_companion()
            print("Companion 已重新拉起并确认 App 模式")
        elif was_running:
            print("注意：Companion 是停的（--no-restart）。拉起来："
                  "python3 tools/companion-check.py --restart")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="改 Companion 触发器间隔")
    ap.add_argument("cmd", choices=("list", "apply"))
    ap.add_argument("--db", default=DB)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-restart", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "list":
        show(read_all(connect(args.db)))
        return 0
    return apply(args.dry_run, not args.no_restart)


if __name__ == "__main__":
    raise SystemExit(main())
