#!/usr/bin/env python3
"""Companion 启动自检：它是不是**真的以 App 模式在跑**。

    python3 tools/companion-check.py            # 体检一次，人读
    python3 tools/companion-check.py --wait     # 等就绪（最多 40 秒）
    python3 tools/companion-check.py --restart  # 停 → 干净环境起 → 等就绪
    python3 tools/companion-check.py --stop     # 只停（改库前用，见下）
    python3 tools/companion-check.py --json     # 机器读
    python3 tools/companion-check.py --quiet    # 只用退出码说话

为什么要这个脚本
----------------
2026-11-21 那次黑屏的根因是 `ELECTRON_RUN_AS_NODE=1`：宿主（某个 AI 工作台 Electron 应用）
注入的变量让 Companion 的二进制变成 Node 解释器，秒退、退出码 0、不写日志。
`open -a Companion` 返回 0，`pgrep` 在某些时刻也能匹配到，**但屏幕是黑的**。

所以"进程存在"不算起来了。判据三层，最后一层才是充分的：

    主进程     /Applications/Companion.app/Contents/MacOS/Companion
    渲染进程   --type=renderer          ← Node 模式永远没有这个
    HTTP 200   127.0.0.1:8000/          ← 服务真的在监听

退出码
------
    0  App 模式正常
    1  没起来 / 起来了但不是 App 模式（stderr 给可读原因）
    2  用法错误

给 shell 用：`install-surface.sh` 和 `set-theme.sh` 调它，失败时把原因
打出来，而不是各自 echo 一句"已重启"然后不管实际结果。
"""
from __future__ import annotations

import json
import os
import sys

# 按文件路径加载，不经过 panel/__init__.py（那会拉起六个场景）。
# 和 scripts/macstat 加载 core/spark.py 同一条约定。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.core import applaunch as al                   # noqa: E402


def main(argv: list) -> int:
    args = set(argv[1:])
    known = {"--wait", "--restart", "--stop", "--json", "--quiet", "--help", "-h"}
    bad = args - known
    if bad:
        print("不认识的参数：%s" % " ".join(sorted(bad)), file=sys.stderr)
        print(__doc__, file=sys.stderr)
        return 2
    if args & {"--help", "-h"}:
        print(__doc__)
        return 0

    as_json = "--json" in args
    quiet = "--quiet" in args
    port = int(os.environ.get("COMPANION_PORT", al.DEFAULT_PORT))

    if "--stop" in args:
        # 为什么单独一条：**写库必须在进程死透之后**。Companion 退出时会把
        # 内存里的控件表写回库，`apply` 在它还活着时写的颜色会被这个回写
        # 覆盖——2026-11-22 实测：`set-theme.sh blueprint-lit` 跑完、重启，
        # 屏上一格都没变，而库里已经是新配色。先停、再写、再起，三段分开。
        gone = al.stop()
        if not quiet:
            print("已停 Companion" if gone else "Companion 本来就没在跑")
        return 0 if gone else 1
    if "--restart" in args:
        if not quiet and not as_json:
            dirt = al.poisoned()
            if dirt:
                print("环境里有 %s —— 会用干净环境启动（不改你的 shell）"
                      % " / ".join(dirt))
            print("重启 Companion…")
        ok, snap = al.restart(port)
    elif "--wait" in args:
        ok, snap = al.wait_ready(port)
    else:
        snap = al.snapshot(port)
        # acceptable 而不是 app_mode：探针降级时 HTTP+pgrep 也算过，
        # 否则一个探针的环境问题会让调用方（repaint 门禁）停止重画。
        ok = bool(snap.get("acceptable"))

    if as_json:
        print(json.dumps(snap, ensure_ascii=False))
    elif not quiet:
        mark = "✓" if ok else "✗"
        if ok and snap.get("probe_degraded"):
            mark = "⚠"
        print("%s %s" % (mark, al.explain(snap)))
        if not ok:
            if snap.get("probe_degraded"):
                # 探针降级时别打 主进程=False —— 那不是观测结果，是探不到。
                print("  （进程判据不可用，上面那两个 False 不代表 App 没跑）")
                print("  HTTP=%s 环境污染=%s"
                      % (snap["http_detail"], al.poisoned() or "无"))
            else:
                print("  主进程=%s 渲染进程=%s HTTP=%s 环境污染=%s"
                      % (snap["main"], snap["renderer"], snap["http_detail"],
                         al.poisoned() or "无"))
    elif not ok:
        # --quiet 也要把原因留在 stderr：静默失败是最难查的一类。
        print(al.explain(snap), file=sys.stderr)

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))