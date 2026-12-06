#!/usr/bin/env python3
"""n4-calibrate — 往 N4 底排横屏推一张「四段拼接」的校准图

为什么需要它
------------
底排到底是"一整块 110mm 的屏"还是"4 块 22mm 的小屏"，一直缺一张能直接
用眼睛判定的图。任何一段的尺寸、顺序、接缝、纵向裁切不对，下面这张图都会
当场露馅：

  · 主标题 `704 x 112` 是**横跨四段**画的 —— 只要段与段之间有缝、有错位、
    或顺序反了，字就会被切断；
  · 每 88px 一条灰竖线 + 下方数字 0…704，用来读"我到底看到多少个像素"；
  · 段边界（176/352/528）画品红竖线，跨段的那 2px 分属两段，对齐才算数；
  · y=0..2 红条、y=109..111 蓝条标出 112px 的上下边界，y=112..123 留纯黑：
    如果黑边看不见，说明屏只有 112px 高，底部 12px 被裁掉了。

写库策略
--------
不动现有任何页/控件。新建一页 `横屏校准`（默认页号 90），里面只有 row2 的
4 个 image 控件，然后把设备的 `last_page_id` 指过去。看完把页号指回 1 即可，
`python3 -m panel apply` 也不会碰它（它不在面板的页区间里）。

用法
----
    python3 tools/n4-calibrate.py --png out.png     # 只出整图，看一眼
    python3 tools/n4-calibrate.py --dry             # 打印要写什么，不写库
    python3 tools/n4-calibrate.py --apply           # 备份 + 写库 + 指页
    python3 tools/n4-calibrate.py --restore         # 把设备指回第 1 页
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

from PIL import Image, ImageDraw, ImageFont

# 启动 Companion 的方式与判活都从这里取，不再自己拼 open -a。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from panel.core import applaunch                          # noqa: E402

# ---- 尺寸账 ---------------------------------------------------------------
# 驱动给的 bitmap 是 176x124（与 stylePreset btn_176x124 一致），所以切图必须
# 是 176x124，不能是 176x112 —— 后者会被 Companion 二次缩放，接缝就对不齐了。
SEG_W, SEG_H = 176, 124
SEGS = 4
FULL_W = SEG_W * SEGS          # 704
LIVE_H = 112                   # 屏的物理高度（8px/mm * 14mm）
DEAD_H = SEG_H - LIVE_H        # 12px：探针区，正常应显示为纯黑

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")
#: The surface id contains the unit's serial number. Discover it by prefix so
#: no serial ever enters the repo (E20).
def _surface():
    conn = sqlite3.connect(DB)
    try:
        row = conn.execute("select id from surfaces where id like 'streamdock:%' "
                           "order by id limit 1").fetchone()
    finally:
        conn.close()
    return row[0] if row else ""


SURFACE = _surface()
PAGE = 90
PAGE_ID = "pg%019d" % PAGE
HOME_PAGE_ID = "pg0000000000000000001"

# ---- 配色 -----------------------------------------------------------------
BG = (8, 10, 14)
RED = (232, 48, 48)
BLUE = (48, 112, 255)
MAGENTA = (255, 0, 170)
GRID = (70, 76, 88)
DIM = (150, 158, 172)
WHITE = (245, 247, 250)


def _font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    cands = [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/SFNSMono.ttf",
    ]
    for p in cands:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def render() -> Image.Image:
    """画整幅 704x124。所有坐标都是整幅坐标，切段在 cut() 里做。"""
    img = Image.new("RGB", (FULL_W, SEG_H), BG)
    d = ImageDraw.Draw(img)

    # 上下边界：112px 的真实高度由这两条线标出
    d.rectangle([0, 0, FULL_W - 1, 2], fill=RED)
    d.rectangle([0, LIVE_H - 3, FULL_W - 1, LIVE_H - 1], fill=BLUE)

    # 渐变底带：跨四段连续，任何接缝都会出现"台阶"
    band_top, band_bot = 26, 74
    for x in range(FULL_W):
        t = x / (FULL_W - 1)
        r = int(28 + (255 - 28) * t)
        g = int(70 + (122 - 70) * t)
        b = int(220 + (24 - 220) * t)
        d.line([(x, band_top), (x, band_bot)], fill=(r, g, b))

    # 每 88px 一条灰竖线 + 刻度数字。x=704 那根就是"可寻址的最后一个像素"，
    # 单独画成黄色并**不标数字**——数字会和右端的黄线打架，而"704"标题里已有。
    f_tick = _font(11, bold=False)
    for i in range(9):
        x = min(i * 88, FULL_W - 1)
        edge = i == 8
        d.line([(x, 6), (x, LIVE_H - 6)], fill=(255, 210, 60) if edge else GRID,
               width=2 if edge else 1)
        if edge:
            continue
        label = str(i * 88)
        tw = d.textlength(label, font=f_tick)
        lx = 2 if i == 0 else min(max(x - tw / 2, 1), FULL_W - tw - 1)
        d.text((lx, 92), label, font=f_tick, fill=DIM)

    # 段边界：2px 品红，左右各占相邻一段 1px
    for k in range(1, SEGS):
        x = k * SEG_W
        d.rectangle([x - 1, 4, x, LIVE_H - 5], fill=MAGENTA)

    # 主标题：**横跨四段**，这是整张图的主判据
    f_main = _font(40)
    title = "704 x 112"
    tw = d.textlength(title, font=f_main)
    d.text(((FULL_W - tw) / 2, band_top + 2), title, font=f_main, fill=WHITE)

    # 副标题
    f_sub = _font(12, bold=False)
    sub = "4 segments  |  110mm panel  |  88mm addressable"
    sw = d.textlength(sub, font=f_sub)
    d.text(((FULL_W - sw) / 2, 76), sub, font=f_sub, fill=WHITE)

    # 右端：704 之后应该就没有像素了，斜纹标在标题行右侧（别压住刻度数字）
    for i in range(0, 12, 2):
        x0 = FULL_W - 13 + i
        d.line([(x0, band_top + 4), (x0 + 2, band_bot - 4)], fill=(255, 210, 60), width=1)

    return img


def cut(img: Image.Image):
    """切成 4 张 176x124。y 112..123 保持纯黑（探针区）。"""
    out = []
    for i in range(SEGS):
        tile = img.crop((i * SEG_W, 0, (i + 1) * SEG_W, SEG_H))
        out.append(tile)
    return out


def data_url(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/png;base64," + b64


# ---- 控件 ----------------------------------------------------------------

def _attr(v) -> dict:
    return {"isExpression": False, "value": v}


def control(cid: str, b64: str) -> dict:
    layers = [
        {
            "decoration": _attr("full"),
            "id": "canvas",
            "name": "Canvas",
            "showStatusIcons": _attr("default"),
            "type": "canvas",
            "usage": "auto",
        },
        {
            "base64Image": _attr(b64),
            "enabled": _attr(True),
            "halign": _attr("center"),
            "height": _attr(100),
            "id": "image1",
            "name": "Calibration",
            "opacity": _attr(100),
            "pinnedProperties": [],
            "rotation": _attr(0),
            "type": "image",
            "usage": "auto",
            "valign": _attr("center"),
            "width": _attr(100),
            "x": _attr(0),
            "y": _attr(0),
        },
    ]
    return {
        "type": "button-layered",
        "style": {"layers": layers},
        "options": {
            "canModifyStyleInApis": True,
            "notes": "n4-calibrate 横屏校准",
            "rotaryActions": False,
            "stepExpression": "",
            "stepProgression": "auto",
        },
        "feedbacks": [],
        "steps": {"0": {"action_sets": {"down": [], "up": []},
                        "options": {"runWhileHeld": []}}},
        "localVariables": [],
    }


def page_value() -> dict:
    return {
        "id": PAGE_ID,
        "name": "横屏校准",
        "controls": {"2": {str(c): "bank:cal.t%d" % c for c in range(SEGS)}},
    }


# ---- 写库 ----------------------------------------------------------------

def backup() -> str:
    dst = DB + ".bak-calib-%s" % time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(DB, dst)
    return dst


def write_db(tiles, dry: bool) -> None:
    conn = sqlite3.connect(DB)
    try:
        for c in range(SEGS):
            cid = "bank:cal.t%d" % c
            val = json.dumps(control(cid, data_url(tiles[c])), ensure_ascii=False)
            if dry:
                print("  控件 %-14s %5d B" % (cid, len(val)))
                continue
            conn.execute("INSERT OR REPLACE INTO controls (id, value) VALUES (?, ?)",
                         (cid, val))
        if dry:
            print("  页面 %-14s %s" % (PAGE_ID, json.dumps(page_value(), ensure_ascii=False)))
            return
        conn.execute("INSERT OR REPLACE INTO pages (id, value) VALUES (?, ?)",
                     (PAGE_ID, json.dumps(page_value(), ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()


def aim(page_id: str) -> None:
    """把设备的 last_page_id 指到某页。重启 Companion 后它会从这页开始画。"""
    conn = sqlite3.connect(DB)
    try:
        row = conn.execute("SELECT value FROM surfaces WHERE id=?", (SURFACE,)).fetchone()
        cfg = json.loads(row[0])
        cfg["groupConfig"]["last_page_id"] = page_id
        cfg["groupConfig"]["startup_page_id"] = page_id
        conn.execute("UPDATE surfaces SET value=? WHERE id=?",
                     (json.dumps(cfg, ensure_ascii=False), SURFACE))
        conn.commit()
    finally:
        conn.close()


def stop_companion() -> None:
    """必须先停进程再写库。

    踩过的坑：Companion 在**退出时**会把内存里的 surfaces/groupConfig 写回
    db.sqlite。所以"写库 → 重启"的顺序必然被覆盖 —— 写进去的 last_page_id
    在退出那一刻又变回旧值，新页永远上不了屏。顺序只能是 停 → 写 → 起。

    另一个坑：`osascript -e 'quit app "Companion"'` 在受限环境里返回
    "privilege violation (-10004)" 且**不报错**，进程其实还活着。用 killall。
    """
    subprocess.run(["killall", "Companion"], check=False, capture_output=True)
    for _ in range(60):
        if subprocess.run(["pgrep", "-x", "Companion"],
                          capture_output=True).returncode != 0:
            return
        time.sleep(0.25)


def inline_fixture(tiles, dry: bool) -> None:
    """把校准图直接压进第 1 页 row2 的 4 个条屏格。

    为什么还要这一条路：新开一页(页 90)靠 `last_page_id` 指过去并不可靠 ——
    Companion 启动后会把当前页同步回它自己的记录，实测又跳回第 1 页，校准
    图根本没上屏。而第 1 页的 row2 是设备真正的"底排横屏"，改这 4 格的样式
    是百分百会画出来的。

    只换 style、清掉 feedbacks，`steps`（按键动作）原样保留。还原用
    `python3 -m panel apply --force`（8 行前的库备份也能整库回滚）。
    """
    conn = sqlite3.connect(DB)
    try:
        page = json.loads(conn.execute(
            "SELECT value FROM pages WHERE id='1'").fetchone()[0])
        row2 = page["controls"]["2"]
        for col in range(SEGS):
            cid = row2[str(col)]
            if dry:
                print("  覆盖 %-20s ← 校准图第 %d 段" % (cid, col + 1))
                continue
            row = conn.execute("SELECT value FROM controls WHERE id=?", (cid,)).fetchone()
            old = json.loads(row[0])
            old["style"] = control(cid, data_url(tiles[col]))["style"]
            old["feedbacks"] = []
            old["options"]["notes"] = "n4-calibrate 临时覆盖"
            conn.execute("UPDATE controls SET value=? WHERE id=?",
                         (json.dumps(old, ensure_ascii=False), cid))
        conn.commit()
    finally:
        conn.close()


def start_companion() -> None:
    """用干净环境启动并确认真的以 App 模式起来了。

    裸 `open -a Companion` 会被宿主注入的 `ELECTRON_RUN_AS_NODE=1` 变成
    Node 解释器（秒退、退出码 0、无日志、屏幕黑着）。唯一出处
    `panel/core/applaunch.py`，根因见
    `docs/incident-20261121-companion-起不来.md`。
    """
    ok, snap = applaunch.restart()
    if not ok:
        print("✗ Companion 启动自检没过：%s" % applaunch.explain(snap),
              file=sys.stderr)
        print("  排查：python3 tools/companion-check.py", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", help="只导出整幅（704x124）到指定路径")
    ap.add_argument("--tiles", action="store_true", help="同时导出 4 张切图")
    ap.add_argument("--dry", action="store_true", help="打印要写什么，不写库")
    ap.add_argument("--apply", action="store_true", help="备份 + 写库 + 指页 + 重启")
    ap.add_argument("--inline", action="store_true",
                    help="直接把图压进第 1 页 row2 的 4 个条屏格（最稳）")
    ap.add_argument("--restore", action="store_true", help="把设备指回第 1 页")
    a = ap.parse_args()

    if a.restore:
        stop_companion()
        aim(HOME_PAGE_ID)
        start_companion()
        print("已停 Companion → 指回第 1 页 → 正在启动")
        return 0

    img = render()
    tiles = cut(img)

    if a.png:
        img.save(a.png)
        print("整图  %s  (%dx%d)" % (a.png, img.width, img.height))
        if a.tiles:
            for i, t in enumerate(tiles):
                p = a.png.replace(".png", "-seg%d.png" % (i + 1))
                t.save(p)
                print("切图  %s" % p)

    if a.dry:
        write_db(tiles, dry=True)
        return 0

    if a.inline:
        stop_companion()
        bak = backup()
        print("备份  %s" % bak)
        inline_fixture(tiles, dry=False)
        print("已覆盖第 1 页 row2 的 4 个条屏格")
        start_companion()
        print("Companion 启动中…")
        return 0

    if a.apply:
        stop_companion()                      # 先停：否则退出时会覆盖刚写的库
        bak = backup()
        print("备份  %s" % bak)
        write_db(tiles, dry=False)
        print("写入  页 %s + 4 个控件" % PAGE_ID)
        aim(PAGE_ID)
        print("指页  %s" % PAGE_ID)
        start_companion()
        print("Companion 启动中…")
        return 0

    if not a.png:
        print("没给动作。看 --help，或先 --png out.png 出张图看看。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
