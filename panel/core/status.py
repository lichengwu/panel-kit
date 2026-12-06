"""分级：把"这个数现在算不算有事"从表达式里搬到构建期。

为什么需要这个模块
------------------
`levels.judge` 那一套只改**文字**（`%` → `过载`），改不了**颜色**：Companion
的反馈只在渲染那一刻求值，变量后来变了它不重算（八组对照实验，见
`docs/框架-面板即代码.md` §5.2）。想把颜色交给数据，只有一条路——

    **在构建期算好，把颜色写死进控件；状态一变就换一批控件 id，让面板重画。**

也就是 `context.STAMP` 里那段说的"换 id 才行"。这个模块负责前半句：
读一次真数据、算出每个指标落在哪一档、给每个场景压出一个短指纹。

指纹怎么用
----------
    cid = bank:g.v17.net.<fp>.p0.c0
                              ↑ 状态指纹

指纹一变，整页 18 个控件的 id 全变，Companion 的渲染缓存命中不了，于是
用新配色重画一遍。`panel repaint` 就是"发现指纹变了就重新 apply + 重启"。

为什么不逐格算指纹：一格换色时另外 17 格也得跟着重建 —— 但 id 是整页
一起变的，逐格反而要在同一页里混两代 id，apply 的 diff 会碎成一地。
一页一个指纹，代价是每次状态变化多重建几个没变的格子，收益是"要么全对
要么全没变"，没有中间态。

数据从哪来
----------
三种源，都只读、都不改任何东西：

    --live       现场拉。局域网里的路由器 CGI + 本机三个脚本（默认）
    --status F   从一份 JSON 文件读（`{"net": {...}, "mac": {...}}`）
    都不用       全当正常。`build` / `preview` / `validate` 走这条，
                 所以离线预览看到的永远是"一切正常"的那一屏

为什么用 curl 而不是 urllib
--------------------------
这台机器上 Python 的 socket 直连内网会被 macOS 本地网络权限拦掉
（`OSError: [Errno 65] No route to host`），清空 `http_proxy` 也没用；
而 `curl --noproxy '*'` 一直可靠。链接内网 IP 时还必须显式
`--noproxy`，否则请求会被环境里的 `http_proxy` 转给代理，返回 502 ——
症状和"服务挂了"一模一样，本仓库因此误判过一次 HA 宕机。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
from dataclasses import dataclass
from typing import Dict, Optional

OK, WARN, ERR = 0, 1, 2

#: 三档在屏上对应的 token。`fg` 是"正常"，和别的主值同一个颜色——
#: 一屏十个格子如果正常也染色，等于没人染色。
TOKEN = {OK: "fg", WARN: "warn", ERR: "err"}

#: 首页不是数据源，它把所有源合起来看。指纹和染色都按这个特殊键取。
from .pagebook import HOME_ID as HOME_SRC  # the HOME sentinel is a pseudo-source


@dataclass(frozen=True)
class Metric:
    """一个"有安全线"的量。

    `src` 是数据源（也是指纹的分组单位），`key` 是那份 JSON 里的字段名。
    阈值按**各自的量级**定，不共用一把尺子：磁盘只涨不跌，67% 就是常态，
    用 CPU 的 85% 去量它，结果就是天天报警、然后所有人学会无视报警。

    `words` 是过线时标签带右端换上的**那句话**。默认"偏高/过载"，但温度和
    磁盘各有各的说法——同一个词用在扇区和 CPU 上，读的人要多想一步才知道
    是哪种事。这是旧版 `scene.py` 里每页各一张 `LEVELS` 表搬过来的，搬过来
    之后门槛和说法在同一个地方，不会再出现"同一个 63% 两页两种判词"。
    """

    src: str
    key: str
    warn: float
    err: float
    low_is_bad: bool = False
    words: tuple = ("偏高", "过载")
    #: 只有这些同源字段**都测到了数**，这个指标才算数；否则当作没测到。
    #:
    #: 存在的唯一理由：路由的丢包率是**单发 ICMP** 算的（`netstat.uc`
    #: 的 `pingOnce`，`-c1 -W1`，结果缓存 20 秒）。一个包没回就是
    #: `loss=100, rtt=-1`，和"网真的断了"长得一模一样。拿它报红，屏上
    #: 会因为路由器丢了一个 ICMP 包而变红二十分钟——比不报还糟。
    #: 所以：没有 RTT 样本 = 没测到，就不是"在丢包"。
    #:
    #: 代价：WAN 真断的时候这里也不会红（那时同样没有 RTT 样本）。真
    #: 断线该由 `wan_state` 报，那是另一件事，别指望丢包率兼职。
    needs: tuple = ()
    #: 字符串型指标：`(值, 档位)`。有它就按查表判，不再当数字分级。
    #:
    #: 目前只有 `wan_state` 一个：它报的是 `UP` / `DOWN`，不是百分比，
    #: 且**没有中间态**——拨号要么在要么不在，没有"70% 拨上了"。
    states: tuple = ()
    #: 同源字段落在这些值里时，整个指标不算数：`((字段, (值, ...)), ...)`。
    #:
    #: `wan_state` 需要它，因为路由的兜底对象里 `status='OFFLINE'` 和
    #: `wan_state='DOWN'` 是**同一份兜底**写出来的：ubus 一挂，屏上就会
    #: 报"WAN 断开"，而真正发生的事是"路由器没回话"。前者让人去拔光猫，
    #: 后者才是该看的。数据不可信时，不要用它下判断。
    skip_when: tuple = ()
    #: 这个指标自己的死区，覆盖全局 `DEADBAND`。`None` = 用全局值。
    #:
    #: Motivation (2026-11-15, "HOME restarts by itself every while"):
    #: mac.ct oscillated across the 75C line (71 71 71 75 76 74 76 73). The
    #: global 5% deadband leaves 3.75C, less than the thermometer's ripple. Each
    #: crossing made panel-repaint rebuild all 108 controls and restart
    #: Companion (2–3s black screen, back to HOME), four times an hour, for a
    #: CPU that got one degree warmer. 12% gives 9C: warm only above 84, normal
    #: again only below 66. Temperature moves slowly, so lag is free; an
    #: unrequested restart is not.
    deadband: float = None
    #: 这条指标要不要算进**首页哨兵**（`HOME_SRC`）的判断。
    #:
    #: Two kinds of "not right":
#:   home=True   something is wrong now (RAID degraded, backups failing, hot CPU)
#:   home=False  maintenance is due (last scrub 90 days ago)
#: The second must not recolor HOME. The sentinel answers "is anything wrong
#: now"; three months without a scrub is not an incident, and counting it keeps
#: HOME yellow until people learn to ignore yellow. It tints its own cell only.
#: source_tint for the domain cell still counts it: that cell answers "is there
#: something to look at here", a different question from the sentinel.
    home: bool = True


#: 上屏会让颜色变化的指标。没列进来的量（速率、余量、计数）一律不染，
#: 因为它们没有"安全线"，染了也只是噪音。
#: 指标注册表。**内核不再自带任何具体指标**（v65 去场景化）——
#: 各场景在自己的 metrics.py 里声明，assemble 时 register() 进来。
#: 开源用户加一个场景 = 加一份指标表，不用动内核。
METRICS = ()
CGI = {}
LOCAL = {}


def register(metrics=(), cgi=None, local=None):
    """场景装配时调用：把自己的指标/数据源并进全局表。幂等（按 src+key 去重）。

    cgi/local 是 `{源名: 路径}` / `{源名: [命令]}`。
    """
    global METRICS, CGI, LOCAL
    global _BY_KEY
    seen = {(m.src, m.key) for m in METRICS}
    METRICS = METRICS + tuple(m for m in metrics if (m.src, m.key) not in seen)
    CGI = dict(CGI, **(cgi or {}))
    LOCAL = dict(LOCAL, **(local or {}))
    _BY_KEY = {(m.src, m.key): m for m in METRICS}


def reset_registry():
    """测试用：清空注册表。"""
    global METRICS, CGI, LOCAL, _BY_KEY
    METRICS, CGI, LOCAL = (), {}, {}
    _BY_KEY = {}


#: 数据源 → 拉取方式。键和 `Metric.src` 对应。

#: 本机脚本。路径在这里就展开成绝对路径——Companion 的 `exec` 走
#: `sh -c` 但环境是 LaunchServices 给的，`~` 和 `PATH` 都不可靠。
#: 之前这里写的是 `"%s/.local/bin/macstat"` 占位串，`expanduser` 不认
#: `%s`，于是 mac 那一路永远"没输出"——而它失败时按正常处理，
#: 屏上完全看不出来，只有 `--live -v` 的一行提示会说。


class Status:
    """一次构建用的状态快照：`(src, key) -> 档位`。

    `prev` 是**上一代的档位**（`{(源, 字段): 0|1|2}`），只有 `repaint` 会传：
    它决定两件事，都是为了避免"屏自己抖"——

    1. **死区。** 换档要跨过门槛再多走 5%（往下走时）。没有死区的分级在阈值
       附近是双稳态的：交换用了 87.9% / 88.1% 交替，屏就每五分钟黑三秒重启
       一次。实测过：一次 17 秒内连着重画两回，就为了这半个百分点。
    2. **断源沿用。** 某个源整份没拉到（路由器重启、HA 升级），不再把它的
       十格一夜之间洗成"正常"，而是沿用上一代的判断。取不到不发明告警，
       也不假装没事。

    不传 `prev`（`build` / `preview` / `apply` 手动跑）就是无状态分级：
    只看这一次的数，没有死区、没有沿用——离线预览要的正是这个可复现性。
    """

    def __init__(self, snapshots: Optional[Dict[str, dict]] = None,
                 prev: Optional[Dict[tuple, int]] = None) -> None:
        self.snap = snapshots or {}
        self.prev = prev or {}
        self._cls: Dict[tuple, int] = {}
        for m in METRICS:
            key = (m.src, m.key)
            src_snap = self.snap.get(m.src)
            was = self.prev.get(key, OK)
            if src_snap is None:
                # 整个源都没拉到：沿用上一代。断网时四个源一起消失，如果
                # 这里归零，整屏会在一瞬间从"三格告警"变成"一片正常"，
                # 然后又变回来——一次断线换来两次重画。
                self._cls[key] = was
                continue
            if any(str(src_snap.get(f, "")).upper() in
                   tuple(v.upper() for v in vals)
                   for f, vals in m.skip_when):
                # 数据本身不可信（典型：路由整份兜底 JSON）：沿用上一代
                self._cls[key] = was
                continue
            if m.states:
                self._cls[key] = _classify_state(m, src_snap.get(m.key))
                continue
            if any(_num(src_snap.get(k)) is None for k in m.needs):
                self._cls[key] = was
                continue
            self._cls[key] = _classify(m, _num(src_snap.get(m.key)), was)

    # --- 查询 ---------------------------------------------------------

    def level(self, src: str, key: str) -> int:
        return self._cls.get((src, key), OK)

    def levels(self) -> Dict[str, int]:
        """拍平成 `{"mac.swp": 1}`，存盘用（`repaint` 拿它当下一代的 prev）。"""
        return {"%s.%s" % k: v for k, v in self._cls.items()}

    def shifts(self) -> Dict[str, tuple]:
        """这一代相对 `prev` 换了档的指标：`{"mac.swp": (2, 1)}`。

        `repaint` 拿它往日志里写"为什么重画"。只写指纹从 b811ba 变成
        c70000 等于没说——看日志的人要的是"交换从吃紧回到偏高"。
        """
        return {"%s.%s" % k: (self.prev.get(k, OK), v)
                for k, v in self._cls.items() if self.prev.get(k, OK) != v}

    def tone(self, src: str, key: str) -> str:
        """给 `Cell.tone` 用的 token 名。正常一律 `fg`。"""
        return TOKEN[self.level(src, key)]

    def tint(self, src: str, key: str) -> str:
        """给整格染色用的 token 名。正常返回空串（不染）。"""
        lv = self.level(src, key)
        return "" if lv == OK else TOKEN[lv]

    def dot(self, src: str, key: str) -> str:
        """状态点的 token：正常 `ok`，过线 `warn` / `err`。

        和 `tone()` 的区别只在正常那一档：文字正常时用 `fg`（正文色），
        而点正常时必须还是绿色——绿灯变白灯就没人认得它了。
        """
        return ("ok", "warn", "err")[self.level(src, key)]

    def label(self, src: str, key: str) -> str:
        """一句话判定，给标签带右端用。正常返回空串。"""
        lv = self.level(src, key)
        if lv == OK:
            return ""
        words = _metric(src, key).words
        return words[0] if lv == WARN else words[1]

    def source_level(self, src: str) -> int:
        """一个数据源里最严重的一档。首页的哨兵和领域格用它。

        `HOME_SRC` 表示"不管哪个源"，用于首页整格的染色——但它只看
        `Metric.home` 为真的那些（见那个字段的注释：首页问的是"有没有事"，
        不是"有没有该做的事"）。具体某个源的领域格则看它**全部**指标。
        """
        if src == HOME_SRC:
            ms = tuple(m for m in METRICS if m.home)
        else:
            ms = tuple(m for m in METRICS if m.src == src)
        return max((self.level(m.src, m.key) for m in ms), default=OK)

    def source_tint(self, src: str) -> str:
        """整格染色的 token：这个源完全正常时返回空串（不染）。"""
        lv = self.source_level(src)
        return "" if lv == OK else TOKEN[lv]

    def worst(self) -> int:
        """所有指标里最严重的一档。首页哨兵的染色用它。

        为什么不是"取第一个非 OK"：首页要回答的是"现在最该看的事有多急"，
        而不警告和故障同时存在时，显然该按故障算。
        """
        return self.source_level(HOME_SRC)

    # --- 指纹 ---------------------------------------------------------

    def fingerprint(self, src: str) -> str:
        """一个数据源的档位向量压成 6 位十六进制。

        只取**这个源自己的**指标：HA 的一扇窗开了不该让 PVE 那页重建。
        `HOME_SRC` 是例外——首页同时显示四个源，任何一个变了它都该重建。

        6 位是 16^6 = 1600 万，按一天变几次的频率，撞了也不影响正确性
        （撞了只是少重建一次，下次状态真变时还会重建）。
        """
        if src == HOME_SRC:
            ms = tuple(m for m in METRICS if m.home)
        else:
            ms = tuple(m for m in METRICS if m.src == src)
        vec = ",".join(str(self.level(m.src, m.key)) for m in ms)
        return hashlib.sha1(("%s|%s" % (src, vec)).encode()).hexdigest()[:6]

    def summary(self) -> str:
        """给 CLI 打一行：每个源几项在告警。"""
        bits = []
        for src in sorted({m.src for m in METRICS}):
            bad = [m.key for m in METRICS
                   if m.src == src and self.level(src, m.key) != OK]
            bits.append("%s %s" % (src, ",".join(bad) if bad else "正常"))
        return " · ".join(bits)


#: `(src, key) -> Metric`。`label()` 要按指标取判词，每次线性扫一遍这张表
#: 只有 15 项，但它在渲染每个单元格时都会被调用，做成字典更省事。
_BY_KEY = {(m.src, m.key): m for m in METRICS}


def has_source(src: str) -> bool:
    """这个源有没有登记过指标。

    首页的领域格要用：BAMBU 这一格只有一句"在打/空闲"，没有任何"安全线"
    （打印机状态不是异常量），所以它**不该**带染色口径。带了也不会变色，
    只会在染色器日志里每 5 秒留一行"指标没登记，跳过"——那种日志看两天
    就没人看了，而它本来是留给真正的拼写错误的。
    """
    return any(m.src == src for m in METRICS)


def _metric(src: str, key: str) -> Metric:
    """按 (源, 字段) 找指标定义。找不到说明调用点写错了名字。"""
    try:
        return _BY_KEY[(src, key)]
    except KeyError:
        raise KeyError(
            "没有登记指标 %s.%s（已登记：%s）"
            % (src, key, ", ".join("%s.%s" % k for k in sorted(_BY_KEY)))
        ) from None


def _num(v) -> Optional[float]:
    """CGI 的值是字符串（`'7.3'` / `'49'`），统一转成数。转不了就算没有。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().rstrip("%")
    try:
        return float(s)
    except ValueError:
        return None


#: 死区：往下走要退到门槛的 95% 才算真退。5% 是按观察到的抖动定的——
#: 交换使用率在两分钟里来回飘 1–2 个点，CPU 空闲时更碎；门槛的 5% 足以
#: 盖住这点噪声，又不会让 89% 的交换在 84% 时还赖在"吃紧"里。
DEADBAND = 0.05


def _classify_state(m: Metric, raw) -> int:
    """字符串指标：命中 `states` 就取那一档，没命中算正常。

    没命中算正常而不是算故障：`wan_state` 以后可能多出 `CONNECTING`
    这种中间态，把不认识的值画成红色等于"升级路由器之后红一片"。
    """
    val = str(raw if raw is not None else "").strip().upper()
    for name, level in m.states:
        if val == str(name).upper():
            return level
    return OK


def _level_of(m: Metric, v: float, pad: float = 0.0) -> int:
    """这个值落在哪一档。`pad` 把门槛整体推远/拉近一点（死区用）。

    `pad > 0` 门槛变严（要多走一点才算变严重），`pad < 0` 门槛变松
    （要退得够远才算变轻）。方向按指标取向自动翻转：`low_is_bad` 的指标
    （延迟、余量这类，越小越糟）门槛往下走，其余往上走。
    """
    if m.low_is_bad:
        err, warn = m.err * (1 - pad), m.warn * (1 - pad)
        if v <= err:
            return ERR
        return WARN if v <= warn else OK
    err, warn = m.err * (1 + pad), m.warn * (1 + pad)
    if v >= err:
        return ERR
    return WARN if v >= warn else OK


def _classify(m: Metric, v: Optional[float], was: int = OK) -> int:
    """这个值落在哪一档。`was` 是上一代，用来做死区。

    没有值（取不到、字段没了）**沿用上一代**，不算故障也不算正常。早先
    这里一律返回 OK，理由是"断网时别把整屏烧红"——对了一半：烧红不对，
    但洗白同样错，而且更静默（屏上什么都没发生，人以为一切正常）。沿用
    旧判断是唯一诚实的选项：它不发明告警，也不撤销已知的告警。

    死区是**双向**的（Schmitt 触发器），两个方向都要挡：

        升档  门槛往外推 5%（70% 那条线，要 73.5 才变琥珀）
        降档  门槛往里收 5%（要退回 66.5 才回白）

    只挡降档那一版（v17 初版）漏掉了更常见的一半：一台压在 69.9 / 70.1
    来回跳的机器，每跳一次都算"升档立即生效"——按定义永不触发死区。
    实测就是这台 Mac 的 CPU：`repaint` 连着两轮算出两个不同的指纹，
    中间只隔了六秒。

    为什么可以慢半拍才报警：门槛本身就是估计值，5% 是这个估计的误差范围；
    真会烧起来的东西（CPU 95%、磁盘 97%）一脚就跨过去了，不会卡在边缘。
    """
    if v is None:
        return was
    base = _level_of(m, v)
    if base == was:
        return was
    pad = DEADBAND if m.deadband is None else m.deadband
    return _level_of(m, v, pad if base > was else -pad)


# ----------------------------------------------------------------------
# 取数
# ----------------------------------------------------------------------

def _router(db: Optional[str]) -> str:
    """从 Companion 的连接表里读路由器的地址。取不到就用默认网关。"""
    from . import site as _site
    fallback = "http://" + (_site.get("router.host") or "")
    if not db or not os.path.exists(db):
        return fallback
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
        try:
            row = conn.execute(
                "SELECT value FROM instances WHERE id = 'conn-net'").fetchone()
        finally:
            conn.close()
        cfg = json.loads(row[0])["config"]
        return (cfg.get("prefix") or fallback).rstrip("/")
    except Exception:                                   # noqa: BLE001
        return fallback


def _curl(url: str, timeout: int = 6) -> Optional[dict]:
    """拉一份 JSON。失败返回 None，不抛错——构建不该因为断网而中断。"""
    try:
        out = subprocess.run(
            ["curl", "-sS", "--noproxy", "*", "-m", str(timeout), url],
            capture_output=True, timeout=timeout + 4)
        if out.returncode != 0 or not out.stdout:
            return None
        return json.loads(out.stdout.decode("utf-8", "replace"))
    except Exception:                                   # noqa: BLE001
        return None


def live(db: Optional[str] = None, *, verbose: bool = False,
         prev: Optional[Dict[tuple, int]] = None) -> Status:
    """现场拉一遍。没拉到的源在 verbose 下说一句，档位沿用 `prev`。"""
    base = _router(db)
    snap: Dict[str, dict] = {}
    for src, path in CGI.items():
        data = _curl(base + path)
        if data is None:
            if verbose:
                print("  ! %-4s 取不到 %s%s，沿用上一代档位" % (src, base, path))
            continue
        snap[src] = data
    for src, cmd in LOCAL.items():
        data = _curl_by_cmd(os.path.expanduser(cmd[0]))
        if data is None:
            if verbose:
                print("  ! %-4s %s 没输出，沿用上一代档位" % (src, cmd[0]))
            continue
        snap[src] = data
    return Status(snap, prev)


def _curl_by_cmd(cmd: str) -> Optional[dict]:
    """本机脚本：直接跑，不用 curl（它不走网络）。"""
    try:
        out = subprocess.run([cmd], capture_output=True, timeout=10)
        if out.returncode != 0 or not out.stdout:
            return None
        return json.loads(out.stdout.decode("utf-8", "replace"))
    except Exception:                                   # noqa: BLE001
        return None


def load(path: str, prev: Optional[Dict[tuple, int]] = None) -> Status:
    """从文件读一份快照。给"我想看看告警长什么样"用。"""
    with open(path, encoding="utf-8") as f:
        return Status(json.load(f), prev)


def empty() -> Status:
    """全正常。离线构建/预览走这条。"""
    return Status({})
