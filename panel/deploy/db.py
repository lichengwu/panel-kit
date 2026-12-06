"""把装配好的面板写进 Companion 的数据库。

为什么必须先备份
----------------
Companion 的 `db.sqlite` 里存着**所有**页、控件、变量，没有"项目"这一层。
所以一次 apply 就是在动一个活着的库：写错了不会报错，只会让面板上有几格
变成空白，而且没有 undo。

因此这里的规矩是硬的：

  1. apply 之前一定先复制一份 `db.sqlite`，路径打在屏幕上；
  2. 只写自己命名空间里的控件（`bank:g.`）；
  3. 要覆盖的页上如果现有内容不属于自己，默认**拒绝**，除非 `--force`；
  4. 删除永远需要显式 `--prune`，因为"少了一个控件"很难和"我删错了"区分。

命名空间
--------
    pages             行 id = 页号（字符串），这套面板整体占一段连续页号
    controls          `bank:g.<场景>.<页>.<格>`   g = generated
    custom_variables  变量名本身就是全站的，不加前缀，靠 `VarDecl.namespace` 认领
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..core.build import Panel

#: 自己生成的控件 id 前缀。别的东西一律不碰。
NS = "bank:g."

#: Companion 里页 value 的 `id` 字段是 21 位 nanoid。我们不随机生成——
#: 随机会让每次部署都产生 diff，也没法靠 id 认出是哪一页。
#: 用 `pg` + 19 位补零的页号，长度 21，稳定，且肉眼能读。
def page_id(page: int) -> str:
    return "pg%019d" % page


@dataclass
class Plan:
    """一次 apply 会做什么。先算出来给人看，再决定做不做。"""

    db: str
    pages_new: List[int] = field(default_factory=list)
    pages_overwrite: List[int] = field(default_factory=list)   # 页上已有别人的内容
    pages_replace: List[int] = field(default_factory=list)     # 页上是我们，但内容变了
    pages_same: List[int] = field(default_factory=list)        # 页上是我们，且完全一致
    controls_new: List[str] = field(default_factory=list)
    controls_update: List[str] = field(default_factory=list)
    controls_same: List[str] = field(default_factory=list)
    vars_new: List[str] = field(default_factory=list)
    vars_update: List[str] = field(default_factory=list)
    vars_same: List[str] = field(default_factory=list)
    orphan_controls: List[str] = field(default_factory=list)  # 自己的、但这次没生成
    orphan_pages: List[int] = field(default_factory=list)      # 自己的、但不在本次页区间
    foreign_on_pages: Dict[int, str] = field(default_factory=dict)

    @property
    def blocking(self) -> bool:
        return bool(self.pages_overwrite)

    def report(self) -> str:
        lines = ["目标库  %s" % self.db, ""]
        lines.append("页      新增 %d / 更新 %d / 无变化 %d / 撞上别人的 %d" % (
            len(self.pages_new), len(self.pages_replace),
            len(self.pages_same), len(self.pages_overwrite)))
        if self.pages_overwrite:
            for p in self.pages_overwrite:
                lines.append("         ⚠ 页 %d 现在属于「%s」" % (p, self.foreign_on_pages.get(p, "?")))
        lines.append("控件    新增 %d / 更新 %d / 无变化 %d" % (
            len(self.controls_new), len(self.controls_update), len(self.controls_same)))
        lines.append("变量    新增 %d / 更新 %d / 无变化 %d" % (
            len(self.vars_new), len(self.vars_update), len(self.vars_same)))
        if self.orphan_controls:
            lines.append("残留    %d 个自己生成但本次没有的控件（需 --prune 才删）"
                         % len(self.orphan_controls))
        if self.orphan_pages:
            # 页数比本次构建**多**是一个强信号：库里可能住着另一套场景
            # （这台机器上就有 STOCK / 自检 / NAS 三套，是靠
            # `companion/scripts/stock-*.py` 直接写库建的，不在 panel 框架里）。
            # 那种情况下 --prune 会把它们整段删掉，而且是不可逆的。
            lines.append("残页    %d 页在本次区间之外：%s（需 --prune 才删）"
                         % (len(self.orphan_pages), self.orphan_pages))
            lines.append("        ⚠ 本次构建比库里少 %d 页。如果那些页是别的场景"
                         "（不归 panel 管），--prune 会连它们一起删掉。"
                         % len(self.orphan_pages))
        return "\n".join(lines)


def _connect(db: str) -> sqlite3.Connection:
    if not os.path.exists(db):
        raise FileNotFoundError("找不到 Companion 数据库：%s" % db)
    # 只读做 diff，写的时候再单独连——避免在 diff 阶段留下写锁。
    #
    # Do not open with the file:...?mode=ro URI form. 2026-11-22: the system
    # /usr/bin/python3 (3.9.6) fails with "unable to open database file" on the
    # URI form while Companion is stopped, and succeeds on the plain path at the
    # same moment. The path contains a space (Application Support) and percent
    # encoding does not help. The on-panel theme cell runs under the system
    # python, so "works in my terminal" (Homebrew 3.12) proves nothing. A plain
    # connection used for SELECT only modifies nothing and leaves no lock.
    return sqlite3.connect(db, timeout=5.0)


def _load(conn: sqlite3.Connection, table: str) -> Dict[str, str]:
    """读一张 id→value 表，**键统一转成字符串**。

    `pages.id` 的声明类型是 `STRING`，SQLite 不认识这个名字，按 NUMERIC
    亲和性处理，于是 `'4'` 存进去读出来是整数 `4`。如果这里不转，
    `str(page) in have` 永远为假——表现是每次 diff 都说"新增 10 页"，
    apply 时再全部重写一遍，看起来像幂等坏了。
    """
    # Table names cannot be bound as SQL parameters; the whitelist keeps the
    # interpolation closed to known literals (defense in depth).
    if table not in ("pages", "controls", "custom_variables"):
        raise ValueError(f"_load: unknown table {table!r}")
    return {str(k): v for k, v in conn.execute("SELECT id, value FROM %s" % table)}


def _json_eq(a: str, b: str) -> bool:
    """比较两个 JSON 字符串。键序无关，避免"只调了顺序"被算成改动。"""
    try:
        return json.loads(a) == json.loads(b)
    except (ValueError, TypeError):
        return a == b


def fingerprints(db: str) -> Dict[str, str]:
    """库里现存的"每个场景一个状态指纹"：`{场景: 6 位十六进制}`。

    读 `pages` 表就够了——页上引用的控件 id 里带着指纹
    （`bank:g.<版本>.<场景>.<指纹>.<槽>`），一份数据同时回答"哪一页"
    和"哪一代"。不去扫 `controls` 表，因为那里还留着历史代的孤儿控件，
    谁新谁旧得看时间戳，而时间戳不在这张表里。

    `panel repaint` 用它回答"屏上现在画的是哪一代"，对比构建期算出来的
    新指纹，决定要不要重写库。
    """
    out: Dict[str, str] = {}
    conn = _connect(db)
    try:
        rows = list(conn.execute("SELECT value FROM pages"))
    finally:
        conn.close()
    for (value,) in rows:
        try:
            body = json.loads(value)
        except (ValueError, TypeError):
            continue
        for cols in (body.get("controls") or {}).values():
            for cid in (cols or {}).values():
                parts = str(cid).split(".")
                if len(parts) == 5 and parts[0] == NS.rstrip("."):
                    out.setdefault(parts[2], parts[3])
    return out


def plan(panel: Panel, db: str) -> Plan:
    """算出这次会改什么，不写库。"""
    p = Plan(db=db)
    conn = _connect(db)
    try:
        have_pages = _load(conn, "pages")
        have_controls = _load(conn, "controls")
        have_vars = _load(conn, "custom_variables")
    finally:
        conn.close()

    mine = {cid for cid in have_controls if cid.startswith(NS)}
    wanted = panel.control_map()

    conn = _connect(db)
    try:
        ours, _ = _classify_pages(conn)
    finally:
        conn.close()
    p.orphan_pages = [x for x in ours if x not in set(panel.book.page_range)]

    for page in panel.book.page_range:
        key = str(page)
        if key not in have_pages:
            p.pages_new.append(page)
            continue
        body = json.loads(have_pages[key])
        refs = [cid for cols in (body.get("controls") or {}).values() for cid in cols.values()]
        foreign = [c for c in refs if not c.startswith(NS)]
        if foreign:
            p.pages_overwrite.append(page)
            p.foreign_on_pages[page] = body.get("name", "?")
            continue
        want = next(s for s in panel.screens if s.page == page).to_companion()
        want = dict(want, id=page_id(page))
        if body == json.loads(json.dumps(want, ensure_ascii=False)):
            p.pages_same.append(page)
        else:
            p.pages_replace.append(page)

    for cid, body in wanted.items():
        if cid not in have_controls:
            p.controls_new.append(cid)
        elif _json_eq(have_controls[cid], json.dumps(body, ensure_ascii=False)):
            p.controls_same.append(cid)
        else:
            p.controls_update.append(cid)

    p.orphan_controls = sorted(mine - set(wanted))

    for name, body in panel.var_map().items():
        if name not in have_vars:
            p.vars_new.append(name)
        elif _json_eq(have_vars[name], json.dumps(body, ensure_ascii=False)):
            p.vars_same.append(name)
        else:
            p.vars_update.append(name)
    return p


#: 留多少份 `before-apply` 备份。
#:
#: 为什么要有上限：`apply` 每次都备份一份 12MB 的库。装上 `panel repaint`
#: 定时器之前这无所谓（一天改两次），装上之后一晚上就能攒出上百份——
#: 实测一天 114 份 / 576MB，而其中 113 份是同一个下午的同一套改动。
#: 留 10 份够回溯到"最近十次改动之前"，再往前翻的时候，你要的多半是
#: 一两周前那个版本，那应该在 git 里，不在这堆同名文件里。
BACKUPS_KEPT = 10

#: 备份文件名里的时间戳（`db.sqlite.before-apply-20261109-225605`）。
_STAMP_RE = re.compile(r"(\d{8}-\d{6})")


def prune_backups(db: str, keep: int = BACKUPS_KEPT) -> List[str]:
    """只保留最近 `keep` 个备份（按备份时间），返回被删掉的文件名。

    排序键是文件名里那串 `%Y%m%d-%H%M%S`，**不是**整个文件名：备份有
    `before-apply` / `before-wipe` / `before-decoration` 几种 `note`，
    按整名排序会把 `...before-wipe-20261027` 排到 `...before-apply-20261109`
    后面（`w` > `a`），于是"清理旧备份"清掉的是新的、留下的是一个月前的。
    第一版就是这么写的，已经删错过一次。

    `-shm` / `-wal` 是一个备份的附件（SQLite 的预写日志），和主文件同生
    同死：留着孤零零一个 `-wal` 既没用，又会让下一次排序把它当成一份
    独立的备份。

    **永远不删最新一个**：即使 `keep=0` 也留一个——它是"刚才那次写库之前"
    的唯一副本，删掉等于把安全网一起剪了。
    """
    folder = os.path.dirname(os.path.abspath(db))
    prefix = os.path.basename(db) + "."
    if not os.path.isdir(folder):
        return []

    groups: Dict[str, List[str]] = {}
    for n in os.listdir(folder):
        path = os.path.join(folder, n)
        if not n.startswith(prefix) or ".before-" not in n or not os.path.isfile(path):
            continue
        m = _STAMP_RE.search(n)
        if not m:
            continue
        groups.setdefault(m.group(1), []).append(n)

    keep = max(1, keep)
    order = sorted(groups)                       # 时间戳字典序 == 时间序
    drop = [n for stamp in order[:-keep] for n in groups[stamp]] if len(order) > keep else []
    for n in drop:
        try:
            os.remove(os.path.join(folder, n))
        except OSError:
            pass
    return drop


def backup(db: str, *, note: str = "before-apply") -> str:
    """复制一份数据库。文件名带时间戳，永不覆盖旧备份。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = "%s.%s-%s" % (db, note, stamp)
    shutil.copy2(db, dst)
    # The instances table carries plaintext connection credentials; a backup
    # must not inherit a world-readable mode from the live db.
    os.chmod(dst, 0o600)
    return dst


def apply(panel: Panel, db: str, *, force: bool = False, prune: bool = False,
          dry_run: bool = False, use_last: bool = True) -> str:
    """写入数据库。返回一段给人看的操作日志。

    `force` 才允许覆盖"页上已经住着别人"的页；`prune` 才删除残留控件。
    两个都默认关——这两个操作都是不可逆的，需要人明确说要。

    `use_last` 决定写完库之后设备开屏停在哪（见 `aim_surfaces`）：
    True = 回到上次那页，False = 钉在 HOME（`--home-on-boot`）。
    """
    p = plan(panel, db)
    if p.blocking and not force:
        raise RuntimeError(
            "拒绝写入：页 %s 上已经有人家的内容。\n"
            "  想并存：用 --base 把本面板挪到后面的空页（例如 --base %d）\n"
            "  想替换：加 --force（会先备份）"
            % (", ".join(str(x) for x in p.pages_overwrite),
               max(p.pages_overwrite) + 1 if p.pages_overwrite else 1))

    log: List[str] = [p.report()]
    if dry_run:
        log.append("\n（dry-run，没有写库）")
        return "\n".join(log)

    bak = backup(db)
    log.append("\n已备份  %s" % bak)
    gone = prune_backups(db)
    if gone:
        log.append("已清理  %d 份旧备份（只留最近 %d 份）" % (len(gone), BACKUPS_KEPT))

    conn = sqlite3.connect(db)
    try:
        with conn:  # 一个事务：要么全成，要么全不入
            for page in panel.book.page_range:
                body = next(s for s in panel.screens if s.page == page).to_companion()
                body = dict(body, id=page_id(page))
                conn.execute("INSERT OR REPLACE INTO pages (id, value) VALUES (?, ?)",
                             (str(page), json.dumps(body, ensure_ascii=False)))

            for cid, body in panel.control_map().items():
                conn.execute("INSERT OR REPLACE INTO controls (id, value) VALUES (?, ?)",
                             (cid, json.dumps(body, ensure_ascii=False)))

            for name, body in panel.var_map().items():
                conn.execute("INSERT OR REPLACE INTO custom_variables (id, value) VALUES (?, ?)",
                             (name, json.dumps(body, ensure_ascii=False)))

            if prune and p.orphan_controls:
                conn.executemany("DELETE FROM controls WHERE id = ?",
                                 [(c,) for c in p.orphan_controls])
            if prune and p.orphan_pages:
                conn.executemany("DELETE FROM pages WHERE id = ?",
                                 [(str(x),) for x in p.orphan_pages])
    finally:
        conn.close()

    log.append("已写入  页 %s / 控件 %d / 变量 %d" % (
        "%d–%d" % (panel.book.base,
                   panel.book.base + panel.book.total_pages - 1),
        len(panel.controls), len(panel.vars)))
    if prune and p.orphan_controls:
        log.append("已清理  %d 个残留控件" % len(p.orphan_controls))
    if prune and p.orphan_pages:
        log.append("已清理  %d 个区间外的页：%s" % (len(p.orphan_pages), p.orphan_pages))
    # 启动页**必须跟着写**，但写什么由 use_last 定：默认让它回上次那页
    # （2026-11-22 用户要的"重启回到当前页面"），`--home-on-boot` 才钉 HOME。
    # 不写这一步的后果是"页都换了、开屏还停在旧页"，用户会直接判断"你没改"。
    for line in aim_surfaces(db, panel.book.home_page, use_last=use_last):
        log.append("启动页    %s" % line)
    # 「坐标 → 指标」这张表是运行期染色的唯一输入（见 `tint.py`）。写在这里
    # 而不是让染色器自己去翻库：翻库要解析控件 id 和场景命名规则，而那两样
    # 都是构建期的知识，交给构建期导出一次就够。
    log.append("染色表    %s" % write_tint_map(panel))
    log.append("\n下一步：重启 Companion（或菜单里 Reload），否则面板还是旧画面。")
    return "\n".join(log)


def tint_map_path() -> str:
    """染色表的落点。和主题偏好同一个缓存目录（`~/.cache/panel-kit`）。"""
    from ..core import site as _site
    return _site.cache_path("tint-map.json")


def write_tint_map(panel: Panel) -> str:
    """把「页/行/列 → 这格的颜色怎么定」导出成 JSON，给 `scripts/tint.py` 用。

    两种格子会进来：

        metric  跟一条指标走（过线淡染）——`{"metric": "net.cpu", ...}`
        switch  跟一个开关走（开 / 关整块换色）——`{"kind": "switch", ...}`

    其余（一次性的动作格、主题格、纯读数格）在这里没有条目，染色器不碰
    它们——碰了也没有判据。

    口径写的是 `status.HOME_SRC` 那种枚举：`"net.cpu"` 是单条指标，
    `"net"` 是整个源（首页领域格），`"home"` 是首页哨兵（所有源里最严重的
    那一档）。染色器按点号分长短自己判。

    用 `tmp + os.replace`：半截的 JSON 会让染色器每次启动都抛异常，
    而"染色表坏了"不该让面板黑掉——它只是不染色而已。
    """
    theme = panel.theme
    cells: Dict[str, dict] = {}
    for screen in panel.screens:
        for (row, col), cid in screen.slots.items():
            control = panel.controls.get(cid)
            if control is None:
                continue
            coord = "%d/%d/%d" % (screen.page, row, col)
            metric = getattr(control, "metric", "") or ""
            probe = getattr(control, "switch", None)
            if metric:
                cells[coord] = {
                    "metric": metric,
                    # 「正常」长什么样：染色器把档位 0 推回这两个值，
                    # 就等于"什么都没发生"，不需要它自己去查主题。
                    "wash": _layer_color(control, "wash"),
                    "label": _layer_color(control, "label"),
                }
            elif probe:
                # 开关：**关**就是构建期画的那个颜色（那层是实心的，100%），
                # **开**是一个算出来的混色。两个都落进表里，染色器只做
                # 一次字符串比较，不需要懂主题。
                cells[coord] = {
                    "kind": "switch",
                    "switch": probe,
                    "off": _layer_color(control, "wash"),
                    "on": theme.face_on(),
                }

    path = tint_map_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({
            "base": panel.book.base,
            # 三档 + "开着"的颜色也一并落下来：染色器于是完全不依赖 panel 包，
            # 系统 python 3.9 直接跑也不会因为 import 到某个新语法而崩。
            "tokens": {"warn": theme.color("warn"), "err": theme.color("err"),
                       "on": theme.face_on()},
            "cells": cells,
        }, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)
    return "%s（%d 格）" % (path, len(cells))


def _layer_color(control, layer_id: str) -> Optional[int]:
    """取某个图层当前写死的颜色。找不到（或那一层不存在）就是 None。"""
    for layer in getattr(control.style, "_layers", []):
        if layer.get("id") == layer_id:
            value = (layer.get("color") or {}).get("value")
            return value if isinstance(value, int) else None
    return None


#: 清场时**不能**删的控件前缀。触发器是数据源（net-poll 每 5 秒写 net_*），
#: 它挂在 controls 表里但和页无关，删了面板上就只剩一排 "–"。
KEEP_CONTROL_PREFIXES = ("trigger:",)


def wipe(db: str, *, note: str = "before-wipe") -> str:
    """清空所有页与页面类控件，保留触发器与变量。

    什么时候需要它：设备上住着一套旧面板，而新面板要从第 1 页开始——
    不先清场就只能在后面追加，设备启动页还停在旧的第 1 页，看起来像"没部署"。
    """
    bak = backup(db, note=note)
    conn = sqlite3.connect(db)
    try:
        rows = [str(r[0]) for r in conn.execute("SELECT id FROM controls")]
        kill = [c for c in rows if not c.startswith(KEEP_CONTROL_PREFIXES)]
        n_pages = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        with conn:
            conn.execute("DELETE FROM pages")
            conn.executemany("DELETE FROM controls WHERE id = ?",
                             [(c,) for c in kill])
    finally:
        conn.close()
    return "已清场  页 %d 页 / 控件 %d 个（触发器 %d 个保留）\n已备份  %s" % (
        n_pages, len(kill), len(rows) - len(kill), bak)


def aim_surfaces(db: str, page: int = 1, *, kinds=None,
                 use_last: bool = True) -> List[str]:
    """把设备的启动页指到指定页号，或让它"回到上次停的那页"。

    不清这一步会出现一种很像"没生效"的现象：页都在，但设备开屏还停在一个
    **已经被删掉**的 page id 上，于是什么都不显示。

    `use_last` 的两次翻转（都很重要，别再凭感觉改）
    ----------------------------------------------
    v9 定的是 **False**："下次开机回到上次停的那页"听起来贴心，实际把
    HOME 废掉了——睡前在 HA 房间页关灯，第二天开机还在房间页，"现在有没有事"
    要再按一次 K4 才看得到；首页的价值在于它总是第一个出现。

    2026-11-22 用户要求**保留当前位置**："下次重启的时候，看一下是否能回到
    我当前的页面"。于是默认翻成 True。两条实测记在这里：

      * Companion 自己回写 `last_page_id`——用虚拟面板停在页 6 再重启，
        库里 n4virtual:bench 的 `last_page_id` 从 7 变成 6，开屏就在页 6。
        所以不需要我们额外去"记页面"，只要不把它按回 HOME。
      * 真机（streamdock:*）不会因为别的 surface 翻页而跟着变，各存各的。

    代价写明白：开机不再保证落在 HOME。要回到那条老规矩，`panel apply
    --home-on-boot`（或 `panel reset`）会把 `use_last_page` 关掉并把启动页
    钉在 HOME。

    为什么 True 时还要写 `startup_page_id`
    --------------------------------------
    它是 `last_page_id` 不可用时的兜底（Companion 第一次装、页被删过）。
    而"页被删过"是真会发生的事：`panel reset` 之后页号全变，`last_page_id`
    指向一个不存在的 page，开屏就是一片黑。所以这里顺手校验一遍，
    指向不存在的页就改回 HOME——**这是本函数唯一替 Companion 兜的底**。
    """
    pid = page_id(page)
    done: List[str] = []
    conn = sqlite3.connect(db)
    try:
        rows = list(conn.execute("SELECT id, value FROM surfaces"))
        try:
            alive = {str(r[0]) for r in conn.execute("SELECT id FROM pages")}
        except sqlite3.OperationalError:
            # 老库/半截库没有 pages 表：这时"页还在不在"无从判断，
            # 唯一的正确做法是别动 last_page_id（它有值就说明设备记过）。
            alive = None
        with conn:
            for sid, value in rows:
                try:
                    body = json.loads(value)
                except (ValueError, TypeError):
                    continue
                blob = ("%s %s" % (body.get("type", ""),
                                   body.get("integrationType", ""))).lower()
                if kinds and not any(k in blob for k in kinds):
                    continue
                gc = body.setdefault("groupConfig", {})
                if use_last:
                    # 上次那页还在就留着；不在（被 reset 删过、跨面板换过）
                    # 就落回 HOME，否则开屏是黑的。
                    last = gc.get("last_page_id")
                    if alive is not None and last not in alive:
                        gc["last_page_id"] = pid
                    gc["startup_page_id"] = gc["last_page_id"]
                    gc["use_last_page"] = True
                else:
                    gc["startup_page_id"] = pid
                    gc["last_page_id"] = pid
                    gc["use_last_page"] = False
                conn.execute("UPDATE surfaces SET value = ? WHERE id = ?",
                             (json.dumps(body, ensure_ascii=False), sid))
                done.append("%s → %s" % (
                    sid, "上次那页（%s）" % gc["last_page_id"] if use_last
                    else "页 %d" % page))
    finally:
        conn.close()
    return done


def _classify_pages(conn) -> tuple:
    """把库里的页分成"我们的"和"别人的"。

    判据是页上引用的控件前缀：全是我们生成的（`bank:g.`）就算我们的，
    否则算别人的。空页（一个控件都没有）当别人的——不抢占未知页。
    """
    ours, foreign = [], []
    for pid, value in conn.execute("SELECT id, value FROM pages"):
        if not str(pid).isdigit():
            continue
        refs = []
        try:
            body = json.loads(value)
            refs = [c for cols in (body.get("controls") or {}).values()
                    for c in cols.values()]
        except (ValueError, TypeError):
            pass
        if refs and all(c.startswith(NS) for c in refs):
            ours.append(int(pid))
        else:
            foreign.append(int(pid))
    return sorted(ours), sorted(foreign)


def detect_base(db: str) -> int:
    """本面板应该从第几页开始。

    规则只有一条：**已经有自己的一块就原地复用**，没有就接在别人后面。
    上一版是"最大页号 + 1"，结果是每 apply 一次就把整套面板又多装一份
    （页 4–13 装完，第二次装到 14–23），页号越滚越多，面板上翻不到头。
    """
    conn = _connect(db)
    try:
        ours, foreign = _classify_pages(conn)
    finally:
        conn.close()
    if ours:
        return ours[0]
    return (max(foreign) + 1) if foreign else 1


#: 真实用户的家目录。**不要用 `expanduser("~")` 当唯一答案**：
#: 被 Companion 的 exec 动作拉起来的子进程里，HOME 可能被 App 沙盒/容器改写成
#: 容器路径，于是 `~/Library/Application Support/companion` 指向一个不存在的
#: 目录——表现是 `sqlite3.OperationalError: unable to open database file`。
#: 2026-11-22 实测：屏上那格「主题」按下去，后台脚本报这个错，颜色一动不动。
#: `getpwuid(getuid())` 拿的是账户真实家目录，不受 HOME 影响。
def _home() -> str:
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_dir
    except Exception:                                  # noqa: BLE001
        return os.path.expanduser("~")


def _db_roots() -> List[str]:
    """两个候选根目录：账户真实家目录优先，`~` 兜底（反过来会踩沙盒）。"""
    homes = [_home(), os.path.expanduser("~")]
    out = []
    for h in homes:
        p = os.path.join(h, "Library", "Application Support", "companion")
        if p not in out:
            out.append(p)
    return out


def default_db() -> Optional[str]:
    """在标准位置找数据库。找不到就返回 None，由 CLI 报错。"""
    root = next((r for r in _db_roots() if os.path.isdir(r)), None)
    if not root:
        return None
    cands = []
    for name in sorted(os.listdir(root)):
        f = os.path.join(root, name, "db.sqlite")
        if os.path.exists(f):
            cands.append((os.path.getmtime(f), f))
    return max(cands)[1] if cands else None
