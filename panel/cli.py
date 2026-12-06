"""命令行入口。

    python3 -m panel build      # 只装配 + 校验，打印统计
    python3 -m panel nav        # 打印导航矩阵（四个旋钮去哪）
    python3 -m panel preview    # 画成一张 HTML 图
    python3 -m panel diff       # 和线上库比对，看会改什么
    python3 -m panel apply      # 备份 → 写库
    python3 -m panel repaint    # 状态指纹变了就重写库 + 重启（v17 新增）
    python3 -m panel doctor     # 环境自检

为什么不用 argparse 的一堆子命令
-------------------------------
七个动作、参数少，手写分发比 argparse 更好读，也能给出更具体的中文错误。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from collections.abc import Callable
from typing import TypeVar

from .core import applaunch
from .core import prefs
from .core import status as status_mod
from .core.build import Panel, assemble
from .core.theme import THEMES
from .core.validate import report as render_report
from .core.validate import validate
from . import preview as preview_mod
from .deploy import db as deploy
from .scenes import SCENES

USAGE = """\
用法: python3 -m panel <命令> [选项]

命令
  build     装配 + 校验，打印页号与控件统计（不碰数据库）
  nav       打印导航矩阵：每页四个旋钮按下去会到哪（不碰数据库）
  preview   把面板画成一张 HTML 图（不接硬件）
  diff      和线上库比对，列出会新增/更新哪些东西（不写库）
  apply     备份后写库。需要重启 Companion 才生效
  repaint   状态指纹变了才重写库 + 重启（告警变色用）
  reset     清场：删掉所有旧页，从第 1 页重装（需 --yes；触发器与变量保留）
  doctor    环境自检
  schema    输出命令/退出码/配置缺口（JSON，给 Agent 用）

选项
  --base N        本面板的首页号（默认自动接在现有页后面）
  --db PATH       指定 db.sqlite
  --theme NAME    配色：%(themes)s
                  （不写就沿用上次用过的；`panel apply` 会把它记下来）
  --live          现场拉一次真数据来决定颜色（默认全当正常）
  --status PATH   从一份 JSON 快照读状态（{net:{...}, mac:{...}}）
  --force         允许覆盖已经住着别人的页（会先备份）
  --prune         删除自己生成但本次没有的控件
  --home-on-boot  重启后开屏钉在 HOME（默认：回到上次停的那页）
  --yes           reset / repaint 的确认开关
  --out PATH      preview 的输出路径（默认 panel-preview.html）
  --json          输出 JSON（给脚本用）
"""

#: 主题列表不再手写在用法里。写过一次 5 套、加了 4 套忘了改，`--help` 就
#: 撒谎——而用户会照着它敲一个不存在的名字。唯一出处是 `theme.THEMES`。
USAGE = USAGE % {"themes": " / ".join(t.id for t in THEMES)}

T = TypeVar("T")


def _opt(argv: list[str], name: str, cast: Callable[[str], T] = str,
         default: T | None = None) -> T | None:
    if name in argv:
        i = argv.index(name)
        if i + 1 >= len(argv):
            raise SystemExit("%s 后面要跟一个值" % name)
        return cast(argv[i + 1])
    return default


def _flag(argv: list[str], name: str) -> bool:
    return name in argv


def _make_panel(argv: list[str],
                prev: dict[tuple, int] | None = None) -> Panel:
    """装配一次。`--live` 的命令一律带上上一代档位。

    为什么不只是 `repaint` 带：屏幕上那套颜色是 `repaint` 画出来的
    （带 5% 死区、带断源沿用）。手动 `apply --live` 如果不带，同一份数据
    会算出**另一组指纹**——部署完看着没问题，五分钟后定时器一比对，发现
    "状态变了"，于是又黑屏重画一次。一次手动部署换两次重启，纯属自找。
    """
    if prev is None and _flag(argv, "--live"):
        prev = _load_levels()
    db = _opt(argv, "--db") or deploy.default_db()
    base = _opt(argv, "--base", int)
    if base is None:
        # 没指定就接在现有页后面：默认不破坏别人的东西。
        base = deploy.detect_base(db) if db else 1
    # 配色：命令行明确指定 > 上次选的那套（`core/prefs.py`）> 默认霓虹。
    #
    # 中间这一档是为了两件事：① 定时 `panel repaint` 是无参调用，没有它
    # 每次状态指纹一变就把配色打回霓虹；② 手动 `apply` 忘了 `--theme`
    # 时不该静默换色——那比报错更让人困惑。
    theme = _opt(argv, "--theme") or prefs.current()
    return assemble(SCENES, theme=theme, page_base=base,
                    status=_status(argv, db, prev))


def _status(argv: list[str], db: str | None = None,
            prev: dict[tuple, int] | None = None) -> status_mod.Status:
    """这次构建用哪份状态快照决定颜色。

    `--status FILE` 优先于 `--live`：想复现"某一天的告警长什么样"时，
    现场拉一次是拉不出那一天的。都不给就全当正常——离线预览、`build`、
    `validate` 走这条，所以它们看到的永远是"一切正常"的那一屏。

    `prev` 只有 `repaint` 传：它带来死区和"断源沿用"，见 `status.Status`。
    其它命令不带，跑出来的是无状态分级——同一份数据画出来永远一样。
    """
    path = _opt(argv, "--status")
    if path:
        return status_mod.load(path, prev)
    if _flag(argv, "--live"):
        return status_mod.live(db, verbose=not _flag(argv, "--json"), prev=prev)
    return status_mod.empty()


def cmd_build(argv: list[str]) -> int:
    panel = _make_panel(argv)
    issues = validate(panel)
    if _flag(argv, "--json"):
        print(json.dumps({
            "pages": panel.book.total_pages,
            "base": panel.book.base,
            "controls": len(panel.controls),
            "vars": len(panel.vars),
            "issues": [{"level": i.level, "code": i.code, "where": i.where,
                        "message": i.message} for i in issues],
        }, ensure_ascii=False, indent=1))
    else:
        print(panel.summary())
        print()
        print(panel.book.describe())
        print()
        print(render_report(issues))
    return 0 if not [i for i in issues if i.level == "error"] else 2


def cmd_nav(argv: list[str]) -> int:
    """打印导航矩阵。改完导航先看这张表，再上真机。"""
    from .core.nav import matrix
    panel = _make_panel(argv)
    print(matrix(panel))
    return 0


def cmd_diff(argv: list[str]) -> int:
    lang = _opt(argv, "--lang")
    if lang:
        from .core import i18n, site as _site
        i18n.set_lang(lang)
        _site.set_value("lang", lang)   # 持久化到 site.json，下次构建沿用
    panel = _make_panel(argv)
    db = _opt(argv, "--db") or deploy.default_db()
    if not db:
        print("找不到 Companion 数据库，用 --db 指定", file=sys.stderr)
        return 2
    p = deploy.plan(panel, db)
    print(p.report())
    if p.blocking:
        print("\n⚠ 有页会被覆盖。并存请加 --base %d，替换请加 --force。"
              % (max(p.pages_overwrite) + 1))
    return 0


def cmd_apply(argv: list[str]) -> int:
    lang = _opt(argv, "--lang")
    if lang:
        from .core import i18n, site as _site
        i18n.set_lang(lang)
        _site.set_value("lang", lang)   # 持久化到 site.json，下次构建沿用
    panel = _make_panel(argv)
    db = _opt(argv, "--db") or deploy.default_db()
    if not db:
        print("找不到 Companion 数据库，用 --db 指定", file=sys.stderr)
        return 2
    issues = validate(panel)
    errs = [i for i in issues if i.level == "error"]
    if errs:
        print("校验没过，不写库：", file=sys.stderr)
        print(render_report(issues), file=sys.stderr)
        return 2
    if not _flag(argv, "--yes"):
        print("未加 --yes：只预演不写库。确认改动请跑 panel diff，"
              "真要写库加 --yes。", file=sys.stderr)
        return 2
    try:
        print(deploy.apply(panel, db, force=_flag(argv, "--force"),
                           prune=_flag(argv, "--prune"),
                           use_last=not _flag(argv, "--home-on-boot")))
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 3

    # **明确指定的**配色才记进偏好。`repaint` 那种无参重建不记录，
    # 否则"上次用的"会被定时任务反复覆盖成同一个值——虽然结果一样，
    # 但一旦有人给定时器加了 --theme，偏好就被它绑架了。
    chosen = _opt(argv, "--theme")
    if chosen:
        prefs.remember(panel.theme.id, dark=panel.theme.dark)
    return 0


#: `~/.cache/panel-kit/` 下几样东西的公共目录：`act.py` 的连按计时器和
#: 这里的分级记忆都放这儿。用 cache 而不是仓库目录——它是本机运行时状态，
#: 不该跟着代码走，也不该进版本库。
from .core import site as _site_mod
STATE_DIR = _site_mod.CACHE_DIR
LEVELS = os.path.join(STATE_DIR, "levels.json")

_LV = {status_mod.OK: "正常", status_mod.WARN: "告警", status_mod.ERR: "故障"}


def _load_levels() -> dict[tuple, int]:
    """读上一代的档位。坏了、丢了都当空——不影响正确性，只影响余量。"""
    try:
        with open(LEVELS, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:                                    # noqa: BLE001
        return {}
    out: dict[tuple, int] = {}
    for k, v in (raw or {}).items():
        if not isinstance(v, int):
            continue
        src, _, key = str(k).partition(".")
        if src and key:
            out[(src, key)] = v
    return out


def _save_levels(levels: dict[str, int]) -> None:
    """把这一代存下来当下一次的基准。写失败不致命，只是下次没有余量。"""
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = LEVELS + ".new"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(levels, f, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, LEVELS)
    except Exception:                                    # noqa: BLE001
        pass


def cmd_repaint(argv: list[str]) -> int:
    """指纹变了才重写库并重启——告警变色的全部实现。

    为什么需要这条命令
    ---------------
    Companion 的反馈只在渲染那一刻求值，变量后来变了它不重算（八组对照
    实验，见 docs §5.2）。所以"这一格从白变红"唯一的实现是**换控件 id
    逼它重画**（见 core/status.py）。id 里的指纹来自构建期的状态快照，
    而构建是离线的——于是需要有人周期性地问一句"现在的状态和屏上那一代
    还一样吗"，不一样就重建。这条命令就是那一句。

    谁来调它：`scripts/panel-repaint.sh`，由 launchd 或 cron 每 5 分钟跑一次
    （README 里给了那三行）。手动跑也合法，`--yes` 是为了防止手滑——
    它会重启 Companion，那两三秒屏幕是黑的。

    这里有个必须守住的区别：**改颜色要重启，改颜色不该重启。**
    前者指"换控件 id"（唯一能让 Companion 重新求值反馈的办法，见 §5.2），
    后者指"同一个 id 只是渲染参数不同"——那件事从来做不到，因为屏上的帧
    是进程启动时按库渲的。

    所以这道题的答案不是"少重启"，是**别让只有颜色变的东西进指纹**。
    2026-11-15 一整晚被这件事咬了 11 次，每次都黑屏两三秒再跳回首页：
    `mac.ct` 在 75°C 上下浮动，`net.loss_gh` 在 0%/66% 之间跳。两个都
    只是"某格染不染色"，却让整块面板重建 108 个控件。

    修法分两层：`Metric.deadband`（让阈值附近不抖）+ 把**纯装饰性**的
    指标从染色里摘出去（`loss_gh` 定 101/102，永远够不着）。指纹本身没改，
    因为指纹的语义是对的：只要真变了，就该重画。

    为什么先比指纹再写库
    -----------------
    `apply` 每跑一次就**备份一次数据库**，一天 288 次会把备份目录灌满
    （指纹一天通常只变几次）。先比再写，把"没变化"这件事挡在写库之前。

    上一代档位从哪来
    --------------
    `~/.cache/panel-kit/levels.json`。只有这条命令读写它：它同时是死区的
    记忆（5% 的退档余量要跨轮次比较）和"某个源整个没拉到"时的兜底。
    文件丢了不是问题——等于所有指标重新从"正常"起算，下次真变了照样重画。
    """
    prev = _load_levels()
    panel = _make_panel(argv, prev)
    db = _opt(argv, "--db") or deploy.default_db()
    if not db:
        print("找不到 Companion 数据库，用 --db 指定", file=sys.stderr)
        return 2

    old = deploy.fingerprints(db)
    scenes = list(panel.book.scenes) + ["home"]
    changed = {s: (old.get(s), panel.status.fingerprint(s))
               for s in scenes if old.get(s) != panel.status.fingerprint(s)}

    if not changed:
        print("指纹没变，不重画　%s" % " ".join(
            "%s:%s" % (s, panel.status.fingerprint(s)) for s in scenes))
        return 0

    print("状态变了：")
    for s, (was, now) in changed.items():
        print("  %-5s %s → %s" % (s, was or "（库里没有）", now))
    # 指纹只是六个十六进制，看日志的人要的是"哪一项从哪一档到哪一档"。
    # 第一次跑（没有上一代记录）不打这一行：那时每一项都是"正常→现在的样子"，
    # 全是噪音，真正有用的只有下面那句状态摘要。
    shifts = panel.status.shifts() if prev else {}
    if shifts:
        print("  %s" % " · ".join(
            "%s %s→%s" % (k, _LV.get(a, "?"), _LV.get(b, "?"))
            for k, (a, b) in sorted(shifts.items())))
    print("\n%s" % panel.status.summary())

    if not _flag(argv, "--yes"):
        print("\n加 --yes 才会真写库并重启 Companion（那两三秒屏幕是黑的）。")
        return 0

    issues = validate(panel)
    errs = [i for i in issues if i.level == "error"]
    if errs:
        print("校验没过，不写库：", file=sys.stderr)
        print(render_report(issues), file=sys.stderr)
        return 2
    print()
    print(deploy.apply(panel, db, prune=True))
    _save_levels(panel.status.levels())
    # 库写成功但 App 没起来 = 面板还是旧画面，那不是"成功"。退出码要分开：
    # 4 表示"写库成了、启动没确认"，调用方（panel-repaint.sh）能据此告警。
    return 0 if _restart_companion() else 4


def _restart_companion() -> bool:
    """让 Companion 重新按库渲染，**并确认它真的以 App 模式起来了**。

    返回 True 表示确认成功。失败时打印可读原因并返回 False——调用方
    （`repaint`）据此决定退出码，不再"闷着头说已重启"。

    启动方式与判活都在 `core/applaunch.py`，这里只负责编排。为什么抽出去：
    仓库里有 6 处启动 Companion 的地方，各写一遍 `env -u … open -a` 迟早
    漏一处（2026-11-21 那次就是只修了 2 处）。

    为什么必须清环境变量（那次黑屏的根因）
    --------------------------------------
    **`ELECTRON_RUN_AS_NODE=1` 会让 Companion 变成一个 Node 解释器。**
    它不启动 App，把参数当 Node 脚本跑完就退出——退出码 0、不写日志、
    不建进程组。表现是"open 返回 0 但屏幕一直黑着"，且**没有任何错误
    信息**。变量是某些 AI 工作台类 Electron 宿主注入到它派生
    的 shell 里的，所以"在宿主里跑 apply"必然踩到、"在普通终端里跑"正常。

    为什么不能只看进程存在
    ----------------------
    Node 模式下二进制也会短暂存在，`pgrep` 在那个窗口里能匹配到。所以
    判据是三层：主进程 + **渲染进程**（Node 模式永远没有）+ HTTP 200。
    详见 `applaunch._processes()` 里记的三个 pgrep 坑。

    完整排查过程：`docs/incident-20261121-companion-起不来.md`。
    回归演练：`scripts/drill-poisoned-env.sh`。
    """
    dirt = applaunch.poisoned()
    print("\n重启 Companion…")
    if dirt:
        print("  环境里有 %s —— 用干净环境启动（不改你的 shell）"
              % " / ".join(dirt))
    ok, snap = applaunch.restart()
    if ok:
        print("已重启并确认：%s" % applaunch.explain(snap))
        print("设备上几秒后就是新颜色。")
    else:
        print("✗ 重启后自检没过：%s" % applaunch.explain(snap), file=sys.stderr)
        print("  库已经写好了，但面板可能还是旧画面。手动排查："
              "python3 tools/companion-check.py", file=sys.stderr)
    return ok


def cmd_reset(argv: list[str]) -> int:
    """清场重装：旧面板一页不留，新面板从第 1 页开始。

    为什么要有这条命令而不是让人手动 --base
    --------------------------------------
    设备开屏认的是 `surfaces.groupConfig.startup_page_id`，不是"第 1 页"。
    旧面板占着 1–3 页时新面板只能挤到 4 页往后，设备开机还在第 1 页——
    人看到的就是"你没部署"。所以清场 + 重置启动页必须是同一个动作。
    """
    db = _opt(argv, "--db") or deploy.default_db()
    if not db:
        print("找不到 Companion 数据库，用 --db 指定", file=sys.stderr)
        return 2

    # 先装配+校验，面板本身有错就一个字节都不动库。
    panel = assemble(SCENES, theme=_opt(argv, "--theme") or prefs.current(),
                     page_base=1)
    issues = validate(panel)
    if [i for i in issues if i.level == "error"]:
        print("校验没过，不清场：", file=sys.stderr)
        print(render_report(issues), file=sys.stderr)
        return 2

    if not _flag(argv, "--yes"):
        print("这会删掉库里**所有**页和页面控件，然后从第 1 页重装。")
        print("触发器（net-poll 等）和自定义变量会保留。")
        print("确认请加 --yes。")
        return 2

    print(deploy.wipe(db))
    print()
    # 清场后页号全变，`last_page_id` 指向的页已经不存在 —— 这里必须钉 HOME，
    # 否则开屏是黑的（`aim_surfaces` 里那条兜底也是为这个）。
    print(deploy.apply(panel, db, force=True, prune=True, use_last=False))
    print("\n重启 Companion 后生效：osascript -e 'quit app \"Companion\"' && open -a Companion")
    return 0


def cmd_preview(argv: list[str]) -> int:
    panel = _make_panel(argv)
    out = _opt(argv, "--out") or "panel-preview.html"
    preview_mod.write(panel, out)
    print("已生成  %s" % out)
    print("用浏览器打开就能看每一页的真实排版（表达式显示成 ⟨…⟩）。")
    return 0


#: 表达式里可以不指向模块的命名空间。模块变量用**连接标签**做前缀，
#: 其余的都在这张表里（`custom:` 自定义变量、`internal:` 内置……）。
_SAFE_NAMESPACES = {"custom", "internal", "config", "local", "this"}

#: `$(前缀:变量名)`。只匹配标准形状，`$(custom:ui_x)` 也在里面，靠上面那张表放行。
_VAR_REF = re.compile(r"\$\(([A-Za-z0-9_]+):[A-Za-z0-9_]+\)")


def _connection_labels(db: str) -> set:
    """库里所有连接的标签，按 Companion 的规矩空格换成下划线。

    只用来和表达式里的前缀对账，不参与渲染——所以读库失败就返回空集合，
    让调用方按"一个都对不上"报出来，而不是让 doctor 整个挂掉。
    """
    try:
        conn = sqlite3.connect(db)
        rows = conn.execute("select value from instances").fetchall()
        conn.close()
    except Exception:                                    # noqa: BLE001
        return set()
    labels = set()
    for (raw,) in rows:
        try:
            label = json.loads(raw).get("label") or ""
        except ValueError:
            continue
        if label:
            labels.add(label.replace(" ", "_"))
    return labels


def _namespace_check(panel, db: str) -> tuple:
    """面板里用到的模块变量前缀，是不是真有对应的连接。

    **为什么值得单独查**：前缀写错（写成模块 id、写成目录名）在 Companion
    里完全合法，取出来只是空字符串——不报错、不告警，表现是"这格永远显示
    `–`"或"按下去方向永远不对"。v56 的 K1 就这么错了半轮，直到去变量页
    看引用原文才发现真名是 `$(Skydimo____:power)`。

    返回 `(用到的前缀, 对不上的前缀)`。
    """
    blob = json.dumps({"controls": panel.control_map(), "vars": panel.var_map()},
                      ensure_ascii=False)
    used = {m for m in _VAR_REF.findall(blob)} - _SAFE_NAMESPACES
    if not used:
        return used, set()
    return used, used - _connection_labels(db)


def cmd_doctor(argv: list[str]) -> int:
    ok, warn, bad = [], [], []

    db = _opt(argv, "--db") or deploy.default_db()
    if not db:
        bad.append("找不到 db.sqlite（Companion 是否装过？）")
    else:
        ok.append("数据库  %s" % db)
        try:
            base = deploy.detect_base(db)
            ours, foreign = deploy._classify_pages(deploy._connect(db))
            if ours:
                ok.append("页       本面板占 %d–%d；别人的页 %d 页 %s"
                          % (min(ours), max(ours), len(foreign),
                             foreign if len(foreign) < 8 else "…"))
            else:
                ok.append("页       还没有本面板的页，将从第 %d 页开始"
                          "（别人的页 %d 页）" % (base, len(foreign)))
        except Exception as e:                       # noqa: BLE001
            bad.append("读页号失败：%s" % e)

    # Security check: the legacy HTTP API the panel scripts use has no
    # authentication. Companion binds it to all interfaces, so any device on
    # the LAN can press a key (which runs exec / MQTT) unless the host firewall
    # blocks port 8000. We cannot fix upstream; we can tell the user.
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.6)
        lan_open = s.connect_ex(("127.0.0.1", 8000)) == 0
        s.close()
        if lan_open:
            # Companion 5.1.1 has no "require key" option for these endpoints
            # and no bind-address setting: the only gate is the http_api_enabled
            # switch, so an open port means an unauthenticated API.
            warn.append("安全  Companion 的 HTTP API（:8000）无鉴权且监听所有网卡 —— "
                        "同一局域网内的设备可以远程触发按键。"
                        "建议在系统防火墙里禁止 Companion 接受入站连接（见 "
                        "docs/SECURITY.md）")
    except Exception:                                   # noqa: BLE001
        pass

    # Fresh-machine trap: `panel apply` declares variables but does not create
    # the triggers that write them. Name the missing pollers so the fix is a
    # command away instead of "the panel is blank".
    try:
        import sqlite3 as _sq
        panel = _make_panel(argv)
        src_vars = sorted(v.name for v in panel.vars
                          if v.written_by == "trigger" and v.name.endswith("_raw"))
        if db and src_vars:
            _c = _sq.connect("file:%s?mode=ro" % db, uri=True)
            have = {r[0] for r in _c.execute(
                "select id from controls where id like 'trigger:%'")}
            _c.close()
            missing = []
            for name in src_vars:
                tid = "trigger:%s-poll" % name[:-4]
                if tid not in have and name != "tasks_raw":
                    missing.append(tid)
            if missing:
                bad.append("数据源没有触发器（%s）—— 格子会是空的。装采集器："
                           "companion/scripts/add-*-poller.py，再跑 "
                           "tools/panel-triggers.py apply（见 README「部署」）"
                           % "、".join(missing))
    except Exception:                                   # noqa: BLE001
        pass

    home = os.path.expanduser("~")
    drv = os.path.join(home, "Library", "Application Support", "companion",
                       "surfaces", "mirabox-stream-dock-1.3.0")
    if os.path.isdir(drv):
        ok.append("N4 驱动 mirabox-stream-dock 已装")
        mainjs = os.path.join(drv, "main.js")
        if os.path.exists(mainjs):
            src = open(mainjs, encoding="utf-8", errors="replace").read()
            if "BRIGHTNESS" in src or "brightness" in src:
                ok.append("  驱动支持亮度")
            else:
                warn.append("  驱动里没有 brightness —— K1 亮度只能走逻辑亮度（换图）")
    else:
        warn.append("没找到 N4 驱动目录，真机上可能不显示")

    try:
        panel = _make_panel(argv)
        issues = validate(panel)
        errs = [i for i in issues if i.level == "error"]
        warns = [i for i in issues if i.level == "warn"]
        if errs:
            bad.append("校验 %d 个错误" % len(errs))
        else:
            ok.append("校验通过（%d 警）" % len(warns))
        ok.append("装配    %s" % panel.summary())
        if db:
            used, missing = _namespace_check(panel, db)
            if missing:
                bad.append("变量前缀 %s 不对应任何连接标签——这些引用会恒为空，"
                           "屏上表现为「–」或方向算错（改标签或改代码）"
                           % "、".join("$(%s:…)" % x for x in sorted(missing)))
            elif used:
                ok.append("模块变量前缀  %s（都对得上连接标签）"
                          % "、".join(sorted(used)))
    except Exception as e:                           # noqa: BLE001
        bad.append("装配失败：%s" % e)

    for line in ok:
        print("  ✓ %s" % line)
    for line in warn:
        print("  ! %s" % line)
    for line in bad:
        print("  ✗ %s" % line)
    return 0 if not bad else 1


def cmd_schema(argv) -> int:
    """Agent 能力发现：一条命令知道全部命令/退出码/配置缺口。

    Agent 开工第一条命令跑它，不用读 README 猜。输出恒 JSON。
    """
    from .core import site as _site
    from .scenes import SCENES
    missing = [k for k in ("router.host", "nas.ssh", "ha.base")
               if not _site.configured(k)]
    out = {
        "commands": {
            "build": {"exit": {"0": "ok", "2": "validation error"}, "side_effects": False},
            "diff": {"exit": {"0": "ok"}, "side_effects": False},
            "preview": {"exit": {"0": "ok"}, "side_effects": False},
            "doctor": {"exit": {"0": "ok", "2": "env error"}, "side_effects": False},
            "nav": {"exit": {"0": "ok"}, "side_effects": False},
            "schema": {"exit": {"0": "ok"}, "side_effects": False},
            "apply": {"exit": {"0": "ok", "2": "needs --yes / precondition", "4": "written, restart unconfirmed"},
                      "side_effects": True, "note": "restarts Companion"},
            "reset": {"exit": {"0": "ok", "2": "needs --yes"}, "side_effects": True},
            "repaint": {"exit": {"0": "ok", "4": "restart unconfirmed"}, "side_effects": True},
        },
        "scenes": [sc.id for sc in SCENES],
        "config": {"file": _site.SITE_FILE, "missing_optional": missing},
        "workflow": ["build", "diff", "apply", "doctor"],
        "tests": "python3 -m unittest discover -s tests",
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


COMMANDS = {"build": cmd_build, "nav": cmd_nav, "diff": cmd_diff, "schema": cmd_schema,
            "apply": cmd_apply, "repaint": cmd_repaint, "reset": cmd_reset,
            "preview": cmd_preview, "doctor": cmd_doctor}

#: 每个命令认哪些选项。
#:
#: Options are an allowlist: an unknown option aborts instead of being
#: ignored. 2026-11-08, twice in one day: `apply --help` wrote the database
#: (--help was silently ignored and apply ran), and a mistyped `--prun` left
#: orphan controls behind while the output looked like a hint. A destructive
#: command that succeeds while ignoring a mistyped option is the hardest class
#: of bug: no error anywhere, only the expected thing not happening.
KNOWN_OPTS = {
    "build": {"--db", "--base", "--theme", "--json", "--live", "--status"},
    "nav": {"--db", "--base", "--theme", "--live", "--status"},
    "diff": {"--db", "--base", "--theme", "--live", "--status"},
    "schema": set(),
    "apply": {"--db", "--base", "--theme", "--lang", "--force", "--prune", "--yes",
              "--home-on-boot", "--live", "--status"},
    "repaint": {"--db", "--base", "--theme", "--yes", "--live", "--status"},
    "reset": {"--db", "--theme", "--yes"},
    "preview": {"--db", "--base", "--theme", "--out", "--live", "--status"},
    "doctor": {"--db", "--base", "--theme", "--live", "--status"},
}


def _check_opts(cmd: str, argv: list[str]) -> str | None:
    """返回错误说明；没问题返回 None。"""
    known = KNOWN_OPTS.get(cmd, set())
    for tok in argv:
        if not tok.startswith("--"):
            continue
        if tok not in known:
            return "%s 不认识选项 %s（认：%s）" % (
                cmd, tok, " ".join(sorted(known)))
    return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    # 帮助必须能在任何位置生效：`apply --help` 的语义是"我想看 apply 怎么用"，
    # 不是"用我上次记住的参数真的跑一遍"。
    if any(a in ("-h", "--help") for a in argv[1:]):
        cmd = argv[0]
        if cmd in KNOWN_OPTS:
            print("python3 -m panel %s 认这些选项：%s"
                  % (cmd, " ".join(sorted(KNOWN_OPTS[cmd]))))
            print()
        print(USAGE)
        return 0
    cmd = argv[0]
    if cmd not in COMMANDS:
        print("未知命令 %r\n" % cmd, file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2
    bad = _check_opts(cmd, argv[1:])
    if bad:
        print(bad, file=sys.stderr)
        print("（什么都没做。确认参数后再跑一次）", file=sys.stderr)
        return 2
    return COMMANDS[cmd](argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
