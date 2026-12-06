#!/usr/bin/env python3
"""量 Companion 的磁盘写入，并**定位到进程/文件**。

    python3 tools/measure-writes.py              # 60 秒，按进程角色 + 文件增量
    python3 tools/measure-writes.py 120          # 换窗口
    python3 tools/measure-writes.py --json

为什么要有这个工具
------------------
2026-11-20 那份系统诊断（`/Library/Logs/DiagnosticReports/Companion_*.diag`）
说 Companion 21 小时写了 8.59 GB（112 KB/s，超过系统 advisory 阈值）。
当时我**推测**原因是"1 秒轮询 × 6 个数据源写 SQLite"，还写进了文档。

2026-11-21 实测推翻了这个推测：

    基线（1s 轮询全开）              17.4 KB/s
    1s 触发器全降到 60s              17.1 KB/s   ← 几乎没变
    **全部 10 个触发器停用**          16.1 KB/s   ← 还是没变

所以写入和面板的轮询业务**无关**，是 Companion / Chromium 自身的底噪。
按角色分离也证实了：主进程 15.4 KB/s，渲染 / GPU / utility / node 模块运行时
**全是 0**。

**教训：先测量再优化。** 如果按当初的推测去做"数据无变化不写库 + 慢变量降频"，
会付出改动代价、拿到接近 0 的收益，还会让面板刷新变慢——纯负收益。

三个测量口径，别混
------------------
`diskio_byteswritten`  真实落盘字节（含原地覆写）—— **这才对应 .diag**
`logical_writes`       逻辑写请求字节，通常大于前者
文件尺寸增量           只能看到"变大"，**看不到原地覆写**

第三项是陷阱：db.sqlite 的 mtime 和尺寸可以长时间不变，而进程仍在写它
（WAL + 页覆写）。只看 `ls -la` 会得出"根本没在写"的错误结论。
本工具三个口径一起给，避免再踩。

另外这个库的 `freelist_count / page_count` 高达 92%（2775/3013）——库被反复
撑大又清空，页在原地复用。这解释了为什么尺寸不变而 diskio 不为零。

只读，不改任何东西。
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time

APP_DIR = "/Applications/Companion.app/"
SUPPORT = os.path.expanduser("~/Library/Application Support")

#: `rusage_info_v4` 的字段顺序（`proc_pid_rusage` flavor 4）。
#: 顺序错了读出来的就是别的字段——这份是从 sys/resource.h 抄的，别凭记忆改。
_RUSAGE_FIELDS = (
    "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins",
    "wired_size", "resident_size", "phys_footprint", "proc_start_abstime",
    "proc_exit_abstime", "child_user_time", "child_system_time",
    "child_pkg_idle_wkups", "child_interrupt_wkups", "child_pageins",
    "child_elapsed_abstime", "diskio_bytesread", "diskio_byteswritten",
    "cpu_time_qos_default", "cpu_time_qos_maintenance", "cpu_time_qos_background",
    "cpu_time_qos_utility", "cpu_time_qos_legacy", "cpu_time_qos_user_initiated",
    "cpu_time_qos_user_interactive", "billed_system_time", "serviced_system_time",
    "logical_writes", "lifetime_max_phys_footprint", "run_time", "billed_energy",
    "serviced_energy", "interval_max_phys_footprint", "runnable_time",
)


class _RUsage(ctypes.Structure):
    _fields_ = ([("uuid", ctypes.c_ubyte * 16)]
                + [(n, ctypes.c_uint64) for n in _RUSAGE_FIELDS])


def _rusage(pid: int):
    """返回 `(diskio_byteswritten, logical_writes)`，拿不到返回 None。"""
    lib = ctypes.CDLL("libSystem.dylib")
    r = _RUsage()
    if lib.proc_pid_rusage(pid, 4, ctypes.byref(r)) != 0:
        return None
    return (r.diskio_byteswritten, r.logical_writes)


def processes():
    """Companion 的进程表 `{pid: 角色}`。

    判据和 `panel/core/applaunch.py` 一致：**命令行第一个 token 必须在
    App 目录内**。不能用子串匹配——那会撞上宿主（它也是 Electron）
    和调用方自己的 shell（heredoc 内容会出现在 ps 里）。
    """
    out = subprocess.run(["ps", "-eo", "pid,args"],
                         capture_output=True, text=True).stdout
    found = {}
    for line in out.splitlines()[1:]:
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        pid_s, args = parts
        exe = args.split(None, 1)[0]
        if not exe.startswith(APP_DIR):
            continue
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        if "--type=renderer" in args:
            role = "渲染"
        elif "--type=gpu-process" in args:
            role = "GPU"
        elif "--type=utility" in args:
            role = "utility"
        elif "/node-runtimes/" in args:
            role = "node 模块运行时"
        elif exe.endswith("/Contents/MacOS/Companion"):
            role = "主进程"
        else:
            role = args.split("/Contents/")[-1][:34]
        found[pid] = role
    return found


def open_regular_files(pid: int):
    """主进程打开的普通文件（排除 App 自身和系统库）。

    用 `lsof -F n` 拿机器可读输出：**路径里有空格**
    （`Application Support`），按列切会切错，第一版就栽在这。
    """
    out = subprocess.run(["lsof", "-p", str(pid), "-F", "n"],
                         capture_output=True, text=True).stdout
    paths = set()
    for line in out.splitlines():
        if not line.startswith("n/"):
            continue
        p = line[1:]
        if p.startswith(("/Applications", "/usr", "/System", "/dev")):
            continue
        try:
            if os.path.isfile(p):
                paths.add(p)
        except OSError:
            continue
    return sorted(paths)


def db_stats():
    """库的页统计。只读打开，不碰线上数据。"""
    import sqlite3
    path = os.path.join(SUPPORT, "companion", "v5.1", "db.sqlite")
    if not os.path.exists(path):
        return {}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        keys = ("page_count", "freelist_count", "page_size", "journal_mode")
        got = {}
        for k in keys:
            row = con.execute("pragma %s" % k).fetchone()
            got[k] = row[0] if row else None
        con.close()
        pc, fc = got.get("page_count") or 0, got.get("freelist_count") or 0
        got["freelist_pct"] = round(100.0 * fc / pc, 1) if pc else None
        return got
    except Exception:                                    # noqa: BLE001
        return {}


def measure(seconds: int = 60):
    procs = processes()
    if not procs:
        return {"error": "Companion 没在跑（python3 tools/companion-check.py）"}
    main = [p for p, r in procs.items() if r == "主进程"]
    files = open_regular_files(main[0]) if main else []

    def fsnap():
        r = {}
        for p in files:
            try:
                st = os.stat(p)
                r[p] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass
        return r

    before = {p: _rusage(p) for p in procs}
    fbefore = fsnap()
    t0 = time.time()
    time.sleep(seconds)
    dt = time.time() - t0
    after = {p: _rusage(p) for p in procs}
    fafter = fsnap()

    rows = []
    total_disk = total_logical = 0
    for pid, role in procs.items():
        a, b = before.get(pid), after.get(pid)
        if a is None or b is None:
            continue
        d, l = b[0] - a[0], b[1] - a[1]
        total_disk += d
        total_logical += l
        rows.append({"pid": pid, "role": role,
                     "disk_kb_s": round(d / 1024 / dt, 2),
                     "logical_kb_s": round(l / 1024 / dt, 2)})
    rows.sort(key=lambda r: -r["disk_kb_s"])

    grown = []
    for p, (sz, mt) in fafter.items():
        old = fbefore.get(p)
        if old is None:
            delta, kind = sz, "new"
        elif mt != old[1]:
            delta, kind = (sz - old[0] if sz >= old[0] else sz), "rewritten"
        else:
            continue
        grown.append({"path": p.replace(os.path.expanduser("~"), "~"),
                      "delta_kb": round(delta / 1024, 1), "kind": kind})
    grown.sort(key=lambda r: -r["delta_kb"])

    return {
        "window_s": round(dt, 1),
        "processes": rows,
        "total_disk_kb_s": round(total_disk / 1024 / dt, 2),
        "total_logical_kb_s": round(total_logical / 1024 / dt, 2),
        "extrapolated_gb_per_21h": round(total_disk / dt * 76459 / 1e9, 3),
        "file_growth": grown[:12],
        "db": db_stats(),
    }


def main(argv):
    args = [a for a in argv[1:] if not a.startswith("--")]
    as_json = "--json" in argv
    secs = int(args[0]) if args else 60
    r = measure(secs)
    if as_json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    if "error" in r:
        print("✗ %s" % r["error"], file=sys.stderr)
        return 1
    print("窗口 %.1fs" % r["window_s"])
    print("%-8s %-18s %11s %11s" % ("PID", "角色", "disk KB/s", "logical KB/s"))
    for row in r["processes"]:
        print("%-8d %-18s %11.2f %11.2f"
              % (row["pid"], row["role"], row["disk_kb_s"], row["logical_kb_s"]))
    print("-" * 52)
    print("合计 disk %.2f KB/s   logical %.2f KB/s"
          % (r["total_disk_kb_s"], r["total_logical_kb_s"]))
    print("按 21h 外推 %.3f GB（.diag 当时报 8.59 GB）" % r["extrapolated_gb_per_21h"])
    if r["file_growth"]:
        print("\n文件尺寸变化（**看不到原地覆写**，只是下限）：")
        for g in r["file_growth"]:
            print("  %+9.1f KB %-10s %s" % (g["delta_kb"], g["kind"], g["path"][-64:]))
    else:
        print("\n文件尺寸无变化 —— 但 diskio 不为零就是**原地覆写**，"
              "别据此说「没在写」。")
    if r["db"]:
        d = r["db"]
        print("\n库：%s  page=%s free=%s（%s%% 空闲）page_size=%s"
              % (d.get("journal_mode"), d.get("page_count"),
                 d.get("freelist_count"), d.get("freelist_pct"), d.get("page_size")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))