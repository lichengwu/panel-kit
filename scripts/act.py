#!/usr/bin/env python3
"""面板动作执行器：一次调用**起一个任务**，进度落在文件里。

    python3 scripts/act.py speed wan      # 公网测速（4 路 × 12 秒）
    python3 scripts/act.py speed lan      # 内网测速（iperf3 4 路 × 10 秒）
    python3 scripts/act.py pve check      # 两个节点的可更新包数（约 3 秒）
    python3 scripts/act.py pve upgrade    # 升级（连按两次；后台跑）
    python3 scripts/act.py pve backup     # 备份（连按两次；后台跑）
    python3 scripts/act.py clean run      # 清理（调 mac-clean 六个 SAFE 档，后台跑）

三态：按下之后屏上必须依次是「进行中 → 结果」
--------------------------------------------
`exec` 是同步的：它不返回，Companion 就没机会重绘。8 秒的测速、80 秒的清理
期间屏上原来一个字都不变，于是"按了没反应"和"这键坏了"在人眼里是同一件事。

所以每条命令都变成两段：**前台只负责起任务**（写一条 running 记录、拉起一个
脱离会话的 worker、立刻返回），**worker 负责干活并每 0.4 秒写进度**。
`trigger:task-poll` 每秒把那个文件 `cat` 进变量 `tasks_raw`，条屏三行都从
那里读——"进行中"于是成了数据，不再是某一刻的画面。细节见下面「任务」一节。

输出的唯一契约（`panel/core/feed.py` 读它）
------------------------------------------
    {"ok":"1","msg":"延迟 89 ms · 测 6 秒","big":"931","ts":"11-09 14:32"}

`ok` 三态：`"3"` 进行中（黄灯）、`"1"` 成（绿灯）、`"0"` 败（红灯）。

**stdout 只能有这一行**：`exec` 的 `targetVariable` 把 stdout 原样写进
Companion 变量，多打一行日志就会让 `jsonpath` 解析失败、整条条屏停在默认值。
所有诊断信息走 stderr，Companion 会把它丢掉，人在终端跑的时候能看见。

两个必须用文件记状态的地方
--------------------------
1. **连按两次**（升级 / 备份）。Companion 的动作没有条件分支，一颗键上
   挂不了"第一次装填、第二次执行"。所以判据放在文件里：第一次按下写一个
   时间戳，60 秒内第二次按下才真跑。这也顺带解决了"误触"——单手滑过去
   连碰到两次的概率远小于一次。

2. **慢活儿**（清理撞上 docker 啃一个大构建缓存，几十秒；而 `exec` 的超时
   上限是 20 秒，写死 `min:500,max:20000`）。所以清理丢到后台跑，结果落盘。

现在这两件事共用 `tasks.json`（第三处文件状态），见下面「任务」一节。

为什么全部绕开系统代理
----------------------
这台机器上 `http_proxy` 指向一个带宽受限的内部代理，而 `https_proxy` 会把
发往局域网的请求也转过去，返回 502 —— 症状和"目标服务挂了"
一模一样，本仓库因此误判过一次 HA 宕机。所以下载一律 `ProxyHandler({})`，
ssh 一律 `-o ProxyCommand=none`。
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

# 运行期脚本的模块加载器全仓只有一份（见 scripts/_bootstrap.py 头注）。
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import _bootstrap  # noqa: E402



HOME = os.path.expanduser("~")

_t = _bootstrap.load_i18n().t

_site = _bootstrap.load_site()
CACHE = _site.CACHE_DIR

#: 两次按下之间允许的最大间隔（秒）。
ARM_WINDOW = 60

#: PVE 两个节点：`(面板上写的名字, ssh 目标)`。名字同时也是 PVE 的节点名
#: （`/nodes/pve1/...`），所以只存一份。
#: 环境绑定全走 site.json（~/.panel-kit/，模板 site.example.json）。
#: 开源仓里不许出现真实内网地址——这是 E16 校验守的铁律。
PVE_NODES = tuple(tuple(x) for x in _site.get("pve.nodes", []))

#: 主路由。内网测速就是往它打流（它自带 iperf3 3.17，见 2026-11-10 实测）。
ROUTER = _site.get("router.ssh", "")
ROUTER_IP = _site.get("router.host", "")
IPERF_PORT = 5201

#: NAS。只在内网测速的**兜底路径**上用（本机没有 iperf3 时退到 ssh + dd）。
NAS = _site.get("nas.ssh", "")

#: 公网下行测速源：`(url, 并发路数)`。**每条源几路是量出来的，不是猜的**
#: （2026-11-10 22:20，千兆宽带，本机）：
#:
#:   中科大  1 路 939–1286 Mbps   4 路 → 3 条被 429（它按 IP 限并发）
#:   镜像 A  1 路 40 Mbps         4 路 174 Mbps（该镜像对部分 ISP 限速）
#:
#: 所以主源用镜像 B、只开 1 路；镜像 A 留作兜底、开 4 路（单路吃不到东西）。
#: 这条差异值得写下来：**并发不是万能药**，只有"每条连接被限"时才管用；
#: 碰上按 IP 限并发的站，多开只会把自己关在门外。
SPEED_SOURCES = (
    ("https://mirrors.ustc.edu.cn/ubuntu-releases/22.04/ubuntu-22.04.5-desktop-amd64.iso", 1),
    ("https://mirrors.tuna.tsinghua.edu.cn/speedtest/1000mb.bin", 4),
    ("https://mirrors.tuna.tsinghua.edu.cn/ubuntu-releases/22.04/ubuntu-22.04.5-desktop-amd64.iso", 4),
)

#: 公网测速的窗口（秒）。v22 从 6 秒拉到 12 秒：6 秒里有一半时间受 TCP
#: 慢启动支配，读数像在"爬坡"；12 秒能把前 3 秒丢掉、只看稳态那 9 秒。
#: `WAN_WARMUP` 就是被丢掉的那段（只有在**本机** `_download_many` 里用得上；
#: 路由器那条路是 curl 全程平均，口径略保守，见 `_router_download`）。
WAN_WINDOW = 12.0
WAN_WARMUP = 3.0

#: 路由器那条路上的源：`(名字, url, 并发路数)`，**按顺序试，第一个能跑的算数**。
#:
#: Primary first (2026-11-30, same 12s window, from the router):
#:     primary 4 lanes  1604 / 1673 / 1843 Mbps   8 lanes 1673 (no gain)
#:     mirror  2 lanes  1249 Mbps                 4 lanes drops to 1432 (429/TLS)
#: Primary = the ISP's official speed-test node (host taken from its own web
#: client). Official bandwidth, plain HTTP, no per-IP mirror throttle; the risk
#: is a single IP, with only the mirror as fallback. The mirror caps concurrent
#: connections per IP, hence 2 lanes. 50000.data is 50MB, gone in 0.3s at
#: 1.6Gbps, so _router_download repeats within the window; large ISOs use the
#: same code path.
ROUTER_MOBILE = _site.get("speed.mobile_node", "")
ROUTER_SOURCES = tuple(
    ([("移动", ROUTER_MOBILE, 4)] if ROUTER_MOBILE else []) +
    [("中科", "https://mirrors.ustc.edu.cn/ubuntu-releases/22.04/"
              "ubuntu-22.04.5-desktop-amd64.iso", 2)])

#: 内网测速窗口。10 秒是"够长、看得出稳定"和"按一下不用等太久"的折中；
#: 10G 链路上这 10 秒要搬 11 GB 内存数据，对端是路由器的 CPU，不心疼。
LAN_WINDOW = 10
LAN_LANES = 4

#: 老路子（ssh + dd）的窗口/块数，只在 iperf3 缺失时兜底用。
LAN_MB = 400

#: 升级命令。前台只负责**起**它：`dist-upgrade -y` 可能跑几分钟，而 exec
#: 20 秒就会被 Companion 掐掉——掐在 dpkg 中间是会让系统半装状态的，
#: 所以必须彻底脱离父进程（nohup + 重定向），让它在节点上自己跑完。
UPGRADE_CMD = (
    "nohup bash -c 'apt-get update -qq && "
    "DEBIAN_FRONTEND=noninteractive apt-get -y "
    "-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "
    "dist-upgrade' >/var/log/n4panel-upgrade.log 2>&1 </dev/null & echo started"
)


# ----------------------------------------------------------------------
# 输出
# ----------------------------------------------------------------------

#: 动作审计日志。原来 act.py 一个字都不落盘：结果只在 tasks.json 里存
#: **最后一帧**，"上周三那次测速多少 / 清理删了什么"事后无处可查（lamp 和
#: screenoff 都有自己的 log，唯独动作最多的这个没有）。每次 emit 追加一行，
#: 512KB 截半（同 panel-repaint.sh 的做法），一年也到不了上限。
ACT_LOG = os.path.join(CACHE, "act.log")
_ACT_LOG_MAX = 512 * 1024


def _act_log(body: dict) -> None:
    """写一行审计。写不进去就算了——日志不该让动作报错。"""
    try:
        os.makedirs(CACHE, exist_ok=True)
        try:
            if os.path.getsize(ACT_LOG) > _ACT_LOG_MAX:
                with open(ACT_LOG, "rb") as f:
                    f.seek(-_ACT_LOG_MAX // 2, os.SEEK_END)
                    tail = f.read()
                with open(ACT_LOG, "wb") as f:
                    f.write(tail)
        except OSError:
            pass
        with open(ACT_LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                 json.dumps(body, ensure_ascii=False)))
    except Exception:                                          # noqa: BLE001
        pass


def _tr(text):
    """运行期文案翻译：整句查 catalog，查不到按中文片段逐词。

    架构规矩（v69）：**所有上屏文案必须经过翻译出口**。
    构建期走 core/i18n.py，运行期走这里（同一份 catalog）。
    emit/emit_running 是回执唯一出口，Task.tick/done 的 msg 也过。
    """
    if not isinstance(text, str) or not text:
        return text
    whole = _t(text)
    if whole != text:
        return whole
    import re as _re
    return _re.sub(r"[\u4e00-\u9fff]+", lambda m: _t(m.group(0)), text)


def emit(ok: bool, msg: str, big="—", **extra) -> int:
    """打一行 JSON。**这是本脚本唯一的 stdout 出口**，见模块开头。

    同一行也进 `~/.cache/panel-kit/act.log`（带完整日期）——stdout 那份
    给 Companion 变量，文件那份给事后排查。
    """
    msg = _tr(msg)
    big = _tr(big) if isinstance(big, str) else big
    body = {
        "ok": "1" if ok else "0",
        "msg": msg,
        "big": str(big),
        "ts": time.strftime("%m-%d %H:%M"),
    }
    body.update(extra)
    print(json.dumps(body, ensure_ascii=False))
    _act_log(body)
    return 0


def _short(exc, limit: int = 60) -> str:
    """异常压成一句人话：条屏第二行只有 160px，长错误照样得能读。"""
    text = str(exc).strip().replace("\n", " ") or type(exc).__name__
    return text[:limit]


# ----------------------------------------------------------------------
# 通用手段
# ----------------------------------------------------------------------

def _bin(name: str, *fallbacks: str) -> str:
    """找一个可执行文件的绝对路径。

    Companion 的 `exec` 走 `sh -c` 但环境是 LaunchServices 给的，`PATH` 里
    通常**没有** `/opt/homebrew/bin`。`mole` 装在那里，所以不解析绝对路径
    的表现是"按了没反应、日志里一行 command not found"——这条坑在 macstat
    的调用上已经踩过一次（所以场景里一直写全路径）。
    """
    for cand in fallbacks:
        if cand and os.path.exists(cand):
            return cand
    for d in os.environ.get("PATH", "").split(os.pathsep) + [
            "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]:
        p = os.path.join(d, name)
        if os.path.exists(p) and os.access(p, os.X_OK):
            return p
    return name


SSH = _bin("ssh", "/usr/bin/ssh")
#: iperf3 是 2026-11-10 手工 pour 进 `/opt/homebrew/Cellar/iperf3/3.22` 的
#: （`brew install` 被 Homebrew 自己的 sandbox 拦在解包那一步）。所以这里
#: 明确给绝对路径，别指望 PATH——Companion 的 exec 环境里也没有它。
IPERF = _bin("iperf3", "/opt/homebrew/bin/iperf3")


def _run(argv, timeout: float, **kw):
    """跑一个命令，返回 `(返回码, stdout, stderr)`。超时算失败，不抛。"""
    try:
        out = subprocess.run(argv, capture_output=True, timeout=timeout, **kw)
        return (out.returncode,
                out.stdout.decode("utf-8", "replace"),
                out.stderr.decode("utf-8", "replace"))
    except subprocess.TimeoutExpired:
        return (-9, "", "超时 %.0f 秒" % timeout)
    except Exception as e:                                   # noqa: BLE001
        return (-1, "", _short(e))


def _ssh(host: str, remote: str, timeout: float = 15):
    """在远端跑一条命令。`-o ProxyCommand=none` 见模块开头。"""
    return _run([SSH, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                 "-o", "ProxyCommand=none", host, remote], timeout)


def _age_path(key: str) -> str:
    return os.path.join(CACHE, key + ".arm")


def _consume_arm(key: str, window: int = ARM_WINDOW) -> bool:
    """这次按下是不是"第二次"。是 → 吃掉标记并返回 True。

    用文件 mtime 当计时器：Companion 的变量在两次动作之间不可靠（一次动作链
    里的写入会被合并成尾帧求值），文件是这块屏上唯一能被两次独立按下共享的
    状态。`window` 撑住误触：过期的标记不会让下一次按下变成"第二次"。
    """
    path = _age_path(key)
    try:
        fresh = os.path.exists(path) and (time.time() - os.path.getmtime(path)) < window
    except OSError:
        fresh = False
    if fresh:
        try:
            os.unlink(path)
        except OSError:
            pass
        return True
    os.makedirs(CACHE, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(str(time.time()))
    return False


# ----------------------------------------------------------------------
# 任务：三态（进行中 / 成 / 败）
# ----------------------------------------------------------------------
#
# Why: a press takes 8–100s (speed test 12s, cleanup up to 100s) and exec is
# synchronous, so nothing repaints until it returns. "No reaction" and "key is
# broken" look identical. Split in two:
#   press  -> write a running record, spawn a detached worker, return at once
#   worker -> do the work, write progress to the same file every 0.4s
#   poll   -> trigger:task-poll cats the file into tasks_raw every second
# HUD rows read tasks_raw (core/feed.py task_hud), so "running" is data.
#
# File (~/.cache/panel-kit/tasks.json):
#   {"wan": {"state":"running","ok":"3","msg":"...","big":"412","ts":"3.2s",
#            "elapsed":3.2},
#    "lan": {"state":"done","ok":"1","msg":"...","big":"9.4","ts":".."}}
# ok codes: "3" running (yellow lamp), "1" ok (green), "0" failed (red). The
# lamp expression is single (widgets/hud.py LAMP), so state rides on ok rather
# than adding a field that must be kept in sync.
# File lock is required: two speed keys can run at once and both workers
# read-modify-write the same JSON; a lost update shows as progress frozen at
# one second, which is harder to debug than a crash.

TASKS_FILE = os.path.join(CACHE, "tasks.json")
TASKS_LOCK = os.path.join(CACHE, "tasks.lock")

#: 转圈的十帧。用盲文点阵而不是 `|/-\`：后者在半角宽度下只有 1px 粗，
#: 14px 的条屏上看着像没画东西。盲文在 companion-sans 里是全角，站得住。
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


@contextlib.contextmanager
def _tasks_locked():
    os.makedirs(CACHE, exist_ok=True)
    fd = os.open(TASKS_LOCK, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def tasks_read() -> dict:
    try:
        with open(TASKS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _tasks_put(name: str, fields: dict) -> None:
    with _tasks_locked():
        data = tasks_read()
        data[name] = fields
        os.makedirs(CACHE, exist_ok=True)
        tmp = TASKS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, TASKS_FILE)     # 原子：读的人永远看不到半个 JSON


class Task:
    """一个正在跑的动作。worker 拿着它写进度，条屏读它。

    `big` 一开始就是 `进行中`，不是空串：块状任务（升级、备份）没有可写
    的中间数字，空串会让大字回落到动作名，看起来和"没按过"一样——那正是
    这一层要解决的问题。

    `unit` 由**这里**拼进 `big`，不由场景拼：一次任务的三个数字（进行中的
    瞬时值、失败时的 `—`、成功时的结果）只有这里全都知道，散到场景里就会
    出现"进行中有单位、结果没单位"这种半截排版。而且 `—` 和 `进行中` 后面
    不该跟单位，这需要一次判断——表达式沙箱里判断不了。
    """

    def __init__(self, name: str, msg: str, unit: str = "",
                 big: str = "进行中"):
        self.name = name
        self.msg = msg
        self.unit = unit
        self.big = big
        self.t0 = time.time()

    def _fmt(self, value) -> str:
        """数字才带单位；`—` / `进行中` / `失败` 这些词原样上屏。"""
        text = str(value)
        try:
            float(text)
        except ValueError:
            return text
        return ("%s %s" % (text, self.unit)).strip()

    def _frame(self, **over) -> dict:
        el = time.time() - self.t0
        # 转圈按**整秒**取帧，不按调用次数：worker 每 0.4 秒写一次，按次数
        # 取会转得太快（三个字还没看清就换了一个）；屏是 1 秒刷新，按秒
        # 走正好"每次刷新都换一帧"。
        frame = {
            "state": "running",
            "ok": "3",
            "msg": self.msg,
            "big": self._fmt(self.big),
            "ts": "%s %.0fs" % (SPIN[int(el) % len(SPIN)], el),
            "started": int(self.t0),
            "elapsed": round(el, 1),
            # 心跳：这一帧是谁什么时候写的。`_beat_stale` 靠它判断"写的人
            # 还在不在"。只在 running 帧上有意义，`done()` 不写。
            "beat": int(time.time()),
        }
        frame.update(over)
        _tasks_put(self.name, frame)
        return frame

    def tick(self, big=None, msg=None) -> dict:
        if big is not None:
            self.big = str(big)
        if msg:
            self.msg = _tr(msg)
        return self._frame()

    def done(self, ok: bool, msg: str, big, ts: str = "", **extra) -> dict:
        msg = _tr(msg)
        big = _tr(big) if isinstance(big, str) else big
        el = time.time() - self.t0
        frame = {
            "state": "done",
            "ok": "1" if ok else "0",
            "msg": msg,
            "big": self._fmt(big),
            "ts": ts or time.strftime("%m-%d %H:%M"),
            "started": int(self.t0),
            "elapsed": round(el, 1),
        }
        # `extra` 是给条屏的结构化字段（clean 的 items/freed）。原来 clean
        # 在 done 之后再 task_of + _tasks_put 补写一次——同一帧读改写两遍、
        # 抢两次锁，中间还留着"done 了但 items 还没写"的半截窗口。
        frame.update(extra)
        _tasks_put(self.name, frame)
        return frame


def task_of(name: str) -> dict:
    """读出某个任务的当前帧（没有就是空 dict）。"""
    return tasks_read().get(name) or {}


def _beat_stale(name: str, limit: float) -> bool:
    """任务帧的「心跳」是不是停了。

    意义只在**一次任务还在 running** 的时候：worker 每秒 tick 一次，帧里的
    `beat` 就是那次写的时刻。`beat` 超过 `limit` 秒没动 = 写它的人已经不在了
    （崩了、被系统杀了、被沙箱收走了）。

    为什么需要它：mac-clean 还活着、worker 却死了，屏上会永远转黄灯——
    而人看到的是"这键卡住了"。有这条判据，下一次按下就能补一个 worker 接手
    （mac-clean 的 pid 还在文件里，接手的 worker 只是接着盯）。

    老帧没有 `beat` 字段时返回 True：那一定是升级前写的，同样得补一个 worker。
    """
    t = task_of(name)
    if t.get("state") != "running":
        return False
    beat = t.get("beat")
    if not beat:
        return True
    return time.time() - float(beat) > limit


def spawn(argv) -> None:
    """把 worker 拉起来，脱离当前会话。

    `start_new_session=True` 是必须的：Companion 的 `exec` 一到 20 秒就
    杀掉整棵子进程树，而这个 worker 要活 80 秒。不脱会话的话，测速会在
    第 20 秒被拦腰砍断，屏上留下一句"进行中"再也不动。
    """
    subprocess.Popen(
        [sys.executable, os.path.realpath(__file__)] + list(argv) + ["--worker"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True)


# ----------------------------------------------------------------------
# 测速
# ----------------------------------------------------------------------

def emit_running(name: str, msg: str = "") -> int:
    """「已经开始跑了」这一帧。`ok` 给 `"3"`（黄灯），见文件头。"""
    t = task_of(name)
    msg = _tr(msg or t.get("msg", ""))
    body = {"ok": "3", "msg": msg,
            "big": _tr(t.get("big", "进行中")), "ts": t.get("ts", ""),
            "state": "running"}
    print(json.dumps(body, ensure_ascii=False))
    return 0


def _download_many(url: str, seconds: float, lanes: int, warmup: float = 0.0,
                   on_tick=None):
    """`lanes` 条连接同时拉同一个文件，返回 `(稳态 Mbps, 秒, 字节, 全程 Mbps)`。

    为什么要能开多条：一条 TCP 的吞吐被"带宽×时延"卡住，跟线路有多宽没关系
    ——在限速的那个镜像上，1 路只有 40 Mbps、4 路 174 Mbps。但**并发不是万能药**：
    中科大按 IP 限并发，1 路 900+，开 4 路就有 3 条吃 429。所以每条源几路
    写在 `SPEED_SOURCES` 里，是量出来的，不是拍出来的。

    为什么要有 `warmup`：前几秒是 TCP 慢启动 + TLS 握手，速率是往上爬的，
    把它算进平均就等于"每次测速都偏低一截，且偏低多少取决于当时网速"。
    稳态值只统计 `warmup` 之后那段的字节——这也正是用户说的"看起来更均匀"。

    `on_tick(Mbps, 已用秒数)` 报的是**全程平均**（含慢启动），因为它要给
    "进行中"那一格当喘气的数字：屏上先看到 200、再 400、再 700 是对的，
    直接跳到稳态值反而像卡了一下才更新。
    """
    lock = threading.Lock()
    total = [0]
    started = time.perf_counter()
    stop_at = started + seconds
    warm = [None]          # (elapsed, bytes) 预热结束那一刻的快照

    def lane():
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers={
            "User-Agent": "n4panel/1.0", "Range": "bytes=0-",
        })
        try:
            with opener.open(req, timeout=8) as resp:
                while time.perf_counter() < stop_at:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    with lock:
                        total[0] += len(chunk)
        except Exception:                                   # noqa: BLE001
            # 单路失败不算整次失败：4 路里挂一条仍然是个可用的读数。
            pass

    threads = [threading.Thread(target=lane, daemon=True) for _ in range(lanes)]
    for t in threads:
        t.start()
    last = 0.0
    while any(t.is_alive() for t in threads):
        time.sleep(0.2)
        el = time.perf_counter() - started
        if warmup and warm[0] is None and el >= warmup:
            with lock:
                warm[0] = (el, total[0])
        if on_tick and el - last >= 0.4:
            last = el
            with lock:
                on_tick(total[0] * 8.0 / el / 1e6, el)
    for t in threads:
        t.join(timeout=2)
    dt = time.perf_counter() - started
    with lock:
        got = total[0]
    if not got:
        raise OSError("一个字节都没下来")
    avg = got * 8.0 / dt / 1e6
    if warm[0] and dt > warm[0][0] + 0.5:
        el0, b0 = warm[0]
        steady = (got - b0) * 8.0 / (dt - el0) / 1e6
    else:
        steady = avg
    return steady, dt, got, avg


class RouterDown(OSError):
    """路由器 ssh 不通。**和"宽带不通"是两件事**，调用方要分开处理：
    ssh 不通就回落到本机测，宽带不通就没必要再试一遍。"""


def _router_download(url: str, seconds: float, lanes: int, task=None):
    """让**路由器**在 `seconds` 秒内一直拉这个 URL，返回 `(Mbps, 字节数)`。

    为什么不在本机拉：本机拉的是"这台 Mac 能跑多快"——中间还夹着 macOS 的
    代理设置、防火墙、网卡协商，而且如果本机开着代理，测出来的甚至不是
    宽带的数。路由器拉的是"宽带出口能跑多快"，这是这个数字本来的意思。

    为什么不用路由器上的 `speedtest`（Ookla CLI 1.2.0，iStoreOS 自带）：
    2026-11-30 实测它在这条线路上不可用 —— 国内节点全部 `Cannot open
    socket`（国内那台 curl 直接 `000`），能连上的只有境外节点，测出下载 5 Mbps、
    ping 1047ms。**那个数不是宽带，是国际出口。**

    **窗口内反复拉，不是拉一次。** 移动那个节点上的 `50000.data` 只有 50MB，
    1.6 Gbps 下单路 0.3 秒就拉完 —— 只拉一次的话 `%{speed_download}` 量的是
    那 0.3 秒的平均值，分母小得可怜，一次 TCP 慢启动就能把它拽下去一半。
    所以每条流在自己的窗口里循环：

        while 还有剩余时间:
            left = 窗口结束 - 现在
            curl --max-time $left          # 不超窗，分母永远是真窗口
            字节累加

    分母用**窗口本身**（`seconds`）而不是各次 curl 耗时之和：`--max-time
    $left` 保证每次都在窗口内收尾，剩下的误差只是"最后一次被砍掉多少"，
    一个请求的量级（四路合计约 1.8%），方向偏保守。

    口径上和本机那条（`_download_many` 丢前 3 秒只看稳态）略有差别：这里含
    每次建连的开销，读数偏低一点。同量级下差不到 2%，不为它多跑一次 ssh。

    `rc == 255` 是 ssh 自己的失败（连不上、认证不过），抛 `RouterDown`；
    其余失败（curl 超时、站点挂了、三条流里有流一个字节都没拿到）按普通
    错误往上抛，让调用方换下一个源。
    """
    # 单条流的循环。`$left` 至少 1 秒，否则 curl 的 --max-time 0 是"不限"。
    # 占位符用 `@URL@` / `@SECS@` 而不是 `%s`：这段脚本里本来就有
    # `date +%s` 和 `%{size_download}`，`%` 格式化会把它们当成格式符
    # 一起吃掉（第一次写就是这么炸的：TypeError: not enough arguments）。
    one = (
        "      left=$(( end - $(date +%s) ))\n"
        "      [ $left -ge 1 ] || break\n"
        "      b=$(curl -s -o /dev/null --connect-timeout 4 --max-time $left "
        "-w '%{size_download}' '@URL@')\n"
        "      case \"$b\" in ''|*[!0-9]*) break ;; esac\n"
        "      [ \"$b\" -gt 0 ] || break\n"
        "      echo $b\n"
        "      ok=1\n"
    ).replace("@URL@", url)
    remote = (
        "end=$(( $(date +%s) + @SECS@ ))\n"
        "for i in 1 2 3 4 5 6 7 8; do\n"
        "  [ $i -le @LANES@ ] || break\n"
        "  (\n"
        "    ok=0\n"
        "    while :; do\n"
        "@ONE@"
        "    done\n"
        "    [ $ok -eq 1 ] && echo LANE_OK\n"
        "  ) &\n"
        "done\n"
        "wait\n"
    ).replace("@SECS@", str(int(seconds))).replace(
        "@LANES@", str(lanes)).replace("@ONE@", one)
    rc, out, err = _ssh(ROUTER, remote, timeout=seconds + 10)
    if rc == 255:
        raise RouterDown(_short(err or "ssh 不通"))
    total = 0.0
    ok_lanes = 0
    for line in out.splitlines():
        line = line.strip()
        if line == "LANE_OK":
            ok_lanes += 1
            continue
        try:
            total += float(line)
        except ValueError:
            continue
    if ok_lanes < lanes:
        # 有流一个字节都没拉到：站点 404、DNS 失败、或者 curl 压根没起来。
        # **不能拿剩下的流凑一个数**——那样报出来的是"带宽的一半"，
        # 看起来像个正常读数，比报错难查得多。
        raise OSError(_short(err or "%d/%d 条流没拉到数据"
                             % (lanes - ok_lanes, lanes), 50))
    if total <= 0:
        raise OSError("0 字节")
    return total * 8.0 / seconds / 1e6, total



def _wan_probe(task, via_router: bool):
    """按源顺序试，返回 `(Mbps, 失败原因, 是不是 ssh 不通, 用的哪个源)`。

    路由器那条走 `ROUTER_SOURCES`（移动 → 中科），本机那条走 `SPEED_SOURCES`
    （镜像 B → 镜像 A）。**两张表不是一回事**：同一个站在两台机器上的最优并发
    不同，硬合并会有一边永远吃亏。

    `task` 传进来是为了 ssh 那 12 秒里每秒 tick 一次 —— `_router_download`
    是阻塞的，不 tick 的话屏上秒数会停在 0s 直到结束（和清理那个坑一样）。
    """
    why = ""
    if via_router:
        for name, url, lanes in ROUTER_SOURCES:
            try:
                got, _n = _router_download(url, WAN_WINDOW, lanes)
                return got, "", False, name
            except RouterDown as e:
                # ssh 都不通，换源也没用 —— 立刻交回去让本机兜底。
                return None, "路由器不通：%s" % e, True, ""
            except Exception as e:                          # noqa: BLE001
                why = _short(e)
                print("router %s: %s" % (name, why), file=sys.stderr)
        return None, why, False, ""
    for url, lanes in SPEED_SOURCES:
        try:
            got, _dt, _n, _avg = _download_many(
                url, WAN_WINDOW, lanes, warmup=WAN_WARMUP,
                on_tick=lambda m, el: task.tick(big="%.0f" % m))
            return got, "", False, "本机"
        except Exception as e:                              # noqa: BLE001
            why = _short(e)
            print("%s: %s" % (url.split("/")[2], why), file=sys.stderr)
    return None, why, False, ""


def _wan_in_thread(task, via_router: bool):
    """把 `_wan_probe` 丢线程里跑，主线程每秒 tick 一次。

    为什么要线程：ssh 那 12 秒是阻塞的，而条屏的转圈和秒数靠 `Task.tick`
    写帧驱动。不 tick，屏上就是 `⠋ 0s` 然后 12 秒后突然跳到结果 ——
    和清理那次"看不出在动"是同一个毛病。
    """
    box = {}

    def run():
        box["r"] = _wan_probe(task, via_router)

    th = threading.Thread(target=run, daemon=True)
    th.start()
    while th.is_alive():
        th.join(1.0)
        if th.is_alive():
            task.tick()
    return box.get("r") or (None, "没跑起来", False, "")


def speed_wan(worker: bool = False) -> int:
    msg = "路由下行 · 12s"
    if not worker:
        Task("wan", msg, unit="Mbps").tick()
        spawn(["speed", "wan"])
        return emit_running("wan", msg)
    task = Task("wan", msg, unit="Mbps")
    # 这里原来先探一次 TCP 延迟。v22 删了：延迟在 NET 页那两格里有，
    # 条屏上只放"这次跑得多快"；而探针在断网时要白等 4–10 秒，正好拖慢
    # 唯一有意义的那一步。下载本身就能回答"通不通"。
    task.tick(big="…")

    # ① 路由器发起：测的是宽带出口，不含本机的代理 / 防火墙 / 网卡协商。
    mbps, why, ssh_down, src = _wan_in_thread(task, via_router=True)
    # ② 只有"ssh 不通"才回落到本机。路由器能连但下载不通 = 宽带真断了，
    #    本机拉同一个 URL 也一样不通，多试一遍只让人多等 12 秒。
    if mbps is None and ssh_down:
        task.tick(big="…", msg="本机兜底 · 12s")
        mbps, why, _down, src = _wan_in_thread(task, via_router=False)

    if mbps is None:
        # 错误详情只进 stderr：`_short` 默认 60 字符，塞进 139px 的第一行
        # 会被 shrink 压到 3px——条屏上要的是"不通"，不是 why。
        task.done(False, "下载不通", "—")
        return emit(False, "下载不通", "—")
    # 结果文案带上"谁测的"：主源移动和中科差着 30%，看数字的人得知道
    # 这一格是哪个节点给的。四个字替换四个字，宽度不变（都是 112.6px）。
    msg = "%s下行 · 12s" % (src or "路由")
    task.done(True, msg, "%.0f" % mbps)
    return emit(True, msg, "%.0f" % mbps)


def _ssh_throughput(host: str, seconds: float, mb: int, on_tick=None):
    """ssh 从远端 dd 出数据，边读边计时。返回 `(Gbps, 秒, 字节)`。

    **只剩兜底用途**：正常路径是 `_iperf3`（Mac → 主路由）。这条老路是
    "本机没有 iperf3 时别让 K2 完全没用"，代价是 ssh 的加密开销会压低
    结果（实测 ~1.5 Gbps vs iperf3 的 9.4 Gbps），所以调用点必须把它
    标成"ssh 吞吐"而不是"带宽"。
    """
    argv = [SSH, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "ProxyCommand=none", "-o", "Compression=no", host,
            "dd if=/dev/zero bs=1M count=%d 2>/dev/null" % mb]
    t0 = time.perf_counter()
    got = 0
    last = 0.0
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    try:
        while time.perf_counter() - t0 < seconds:
            chunk = proc.stdout.read(1 << 20)
            if not chunk:
                break
            got += len(chunk)
            if on_tick:
                el = time.perf_counter() - t0
                if el - last >= 0.4:
                    last = el
                    on_tick(got * 8.0 / el / 1e9, el)
    finally:
        proc.kill()
        proc.wait()
    dt = time.perf_counter() - t0
    if not got:
        raise OSError("ssh 没拿到数据")
    return got * 8.0 / dt / 1e9, dt, got


def _iperf3(seconds: int, lanes: int, on_tick=None):
    """Mac → 主路由，iperf3 多路。返回 `(Gbps, 秒, 对端是不是用满了)`。

    为什么让**路由器当服务端**：iperf3 默认是"客户端发、服务端收"，也就是
    用户在说的那句话——"用我这台设备去访问 iStoreOS，里面有打流的服务"。
    方向是 Mac → 路由，和 ssh 那条老路的读方向相反，这是刻意的：它测的是
    "我这台机器往局域网里推流量能推多快"。

    服务端是 `iperf3 -s -1`（跑完一次自己退），**前台跑在 ssh 会话里**，不
    丢到后台：这个路由的 busybox 既没有 `nohup`（`rc=127`）也没有 `timeout`，
    想让它绑在会话上只能这么写。会话一断，远端的 iperf3 跟着 SIGHUP 退出
    ——这正是我们要的收尸方式，`finally` 里 kill 掉 ssh 就等于把它收了。

    **就绪靠重试，不靠等信号**：iperf3 的启动横幅在管道里是块缓冲的，不到
    进程退出读不到，所以"等它打印 Server listening"会永远等不到。改成
    "连不上就隔 0.8 秒再连一次"，最多 4 次；只有 `Connection refused`
    值得重试，别的错（服务端被占、协议不匹配）立刻收手。

    `--json-stream` 每秒吐一行 JSON（`event: interval`），这就是"进行中"
    那格数字的来源；末尾一行 `event: end` 给最终值。两边 iperf3 版本
    不必一致（路由 3.17 / 本机 3.22 实测可用）。
    """
    srv = subprocess.Popen(
        [SSH, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
         "-o", "ProxyCommand=none", ROUTER,
         "iperf3 -s -1 -p %d" % IPERF_PORT],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        end = None
        err = ""
        t0 = time.perf_counter()
        for attempt in range(4):
            time.sleep(1.0 if attempt == 0 else 0.8)
            proc = subprocess.Popen(
                [IPERF, "-c", ROUTER_IP, "-p", str(IPERF_PORT),
                 "-t", str(seconds), "-P", str(lanes),
                 "-i", "1", "--json-stream"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            end, err = None, ""
            for line in proc.stdout:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                ev = d.get("event")
                if ev == "interval":
                    s = d["data"]["sum"]
                    if on_tick:
                        on_tick(s["bits_per_second"] / 1e9, s["end"])
                elif ev == "end":
                    end = d.get("data") or {}
                elif ev == "error":
                    err = str(d.get("data") or "")
            proc.wait(timeout=15)
            if end and "sum_received" in end:
                break
            if "refused" not in err:
                break
        dt = time.perf_counter() - t0
        if not end or "sum_received" not in end:
            raise OSError(_short(err or "iperf3 没有给出结果", 40))
        # 客户端发出、服务端收到多少：取 received 更接近"链路真的过去了"。
        gbps = end["sum_received"]["bits_per_second"] / 1e9
        return gbps, dt
    finally:
        srv.kill()
        srv.wait()


def speed_lan(worker: bool = False) -> int:
    msg = "内网 4 路 · 10s"
    if not worker:
        Task("lan", msg, unit="Gbps").tick()
        spawn(["speed", "lan"])
        return emit_running("lan", msg)
    task = Task("lan", msg, unit="Gbps")
    # 这里原来先对路由器/NAS 各探 3 次 TCP 延迟（最多 6 次 connect、断网时
    # 白等好几秒），但探出来的 `lat` **没有任何人用**——大屏不放延迟（那在
    # NET 页两格里），失败判定也不靠它（iperf3 自己就能回答通不通）。和
    # speed_wan v22 删探针是同一个理由：白等的时间正好拖慢唯一有意义的那步。
    task.tick(big="…")
    big, why = "—", ""
    if IPERF != "iperf3" or os.path.exists(IPERF):
        try:
            gbps, _dt = _iperf3(
                LAN_WINDOW, LAN_LANES,
                on_tick=lambda g, el: task.tick(big="%.1f" % g))
            big = "%.1f" % gbps
        except OSError as e:
            why = _short(e, 30)
            print("iperf3: " + why, file=sys.stderr)
    else:
        why = "本机没装 iperf3"
    if big == "—":
        # 兜底：iperf3 没装上或打不通时退回 ssh 读，结果会低一档，
        # 所以第一行明写"ssh 吞吐"——低就是低，不能让它看起来像带宽。
        try:
            gbps, dt, _ = _ssh_throughput(
                NAS, LAN_WINDOW / 2.0, LAN_MB,
                on_tick=lambda g, el: task.tick(big="%.1f" % g))
            big = "%.1f" % gbps
            msg = "ssh · %.0f 秒" % dt
            task.tick(msg=msg)
        except OSError as e:
            task.done(False, _t("iperf 不通"), "—")
            return emit(False, _t("iperf 不通"), "—")
    task.done(True, msg, big)
    return emit(True, msg, big)


# ----------------------------------------------------------------------
# PVE
# ----------------------------------------------------------------------

def _pve_counts() -> dict:
    """每个节点有几个包可升级。**只读**：`apt-get -s` 是模拟，不动系统。

    两个节点**并行问**（各一条 ssh 线程）：原来是串行，pve1 1.6s + pve2
    1.5s = 3.2s；两台互不依赖，并行后整轮 ≈ 慢的那台（1.6s）。这颗键
    （PVE 页 K1）是同步 exec，人在屏前等，省一半就是省一半。
    """
    out = {}
    lock = threading.Lock()

    def one(name, host):
        rc, stdout, err = _ssh(
            host,
            "apt-get -s -o Debug::NoLocking=true dist-upgrade 2>/dev/null "
            "| grep -c '^Inst' || true",
            timeout=12)
        n = None
        if rc != 0:
            print("  %s: %s" % (name, _short(err)), file=sys.stderr)
        else:
            try:
                n = int(stdout.strip() or 0)
            except ValueError:
                pass
        with lock:
            out[name] = n

    threads = [threading.Thread(target=one, args=(name, host), daemon=True)
               for name, host in PVE_NODES]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    return out


def _fmt_counts(counts: dict) -> str:
    bits = []
    for name, _ in PVE_NODES:
        n = counts.get(name)
        bits.append("%s %s" % (name, "?" if n is None else n))
    return " · ".join(bits)


def pve_check(worker: bool = False) -> int:
    counts = _pve_counts()
    known = [n for n in counts.values() if n is not None]
    if not known:
        return emit(False, "两个节点都连不上（ssh 不通）", "—")
    total = sum(known)
    msg = _fmt_counts(counts)
    return emit(True, msg + _t(" 项待更新") if total else msg + _t(" · 已是最新"), total)


def pve_upgrade(worker: bool = False) -> int:
    if not worker and not _consume_arm("pve-upgrade"):
        # 第一次按下只装填，不建任务：没装填就写 running 的话，屏上会先
        # 亮黄灯再退回"再按一次"，比不做三态更让人迷惑。
        counts = _pve_counts()
        total = sum(n for n in counts.values() if n is not None)
        return emit(True, "%s · 60 秒内再按一次" % _fmt_counts(counts), total)
    if not worker:
        Task("pve-up", "两台 · apt 更新", unit="个").tick()
        spawn(["pve", "upgrade"])
        return emit_running("pve-up", "两台 · apt 更新")
    task = Task("pve-up", "两台 · apt 更新", unit="个")
    started = []
    for i, (name, host) in enumerate(PVE_NODES):
        task.tick(msg="%d/%d · %s" % (i + 1, len(PVE_NODES), name))
        rc, _, err = _ssh(host, UPGRADE_CMD, timeout=15)
        if rc != 0:
            print("  %s: %s" % (name, _short(err)), file=sys.stderr)
            started.append("%s 失败" % name)
        else:
            started.append("%s 已起" % name)
    # 判定原来写的是 `len(started) == len(PVE_NODES)`——循环里每个节点都
    # append 一次，这个式子恒真，于是"两台都失败"也会亮绿灯。v26 顺手修掉。
    # 第一行的文案也在这时候定：`pve1 已起 · pve2 已起` 是 10.8em，
    # 在 139px 的栏里会被 shrink 压到 12px，而条屏第一行只有 7.1em 的预算
    # （见 widgets/hud.py 的 `LAMP_W` 注释）。成功时不需要点名到台。
    failed = [s.split(" ")[0] for s in started if not s.endswith("已起")]
    ok = not failed
    if ok:
        msg = "%d 台已起" % len(PVE_NODES)
    elif len(failed) == len(PVE_NODES):
        msg = "%d 台全失败" % len(PVE_NODES)
    else:
        msg = "%s 失败" % failed[0]
    task.done(ok, msg, "升级中" if ok else "失败")
    return emit(ok, msg, "升级中" if ok else "失败")


def _pvesh(host: str, node: str, path: str, method: str = "get",
           extra: str = "") -> list:
    """在节点上跑 pvesh 并解析 JSON。`pvesh` 走本地 socket，不需要 ticket。

    `node` 必须单独传：ssh 目标是 IP，而 PVE 的 API 路径要的是节点**名**
    （`/nodes/pve1/...`）。从 IP 反推名字只能靠 DNS 或集群清单，
    两者都会在改名/换网时静默失效。
    """
    cmd = "pvesh %s /nodes/%s%s --output-format json%s" % (method, node, path, extra)
    rc, stdout, err = _ssh(host, cmd, timeout=12)
    if rc != 0:
        raise OSError(_short(err or _t("pvesh 失败")))
    return json.loads(stdout or "[]")


def _dump_storage(host: str, node: str) -> str:
    """找一个能放 dump 的存储。找不到返回空串。

    PVE 8 的 `content` 是逗号串（`"iso,vztmpl,backup"`），旧版写 `dump`。
    两种都认——写死一种的结果是"备份永远报没有存储"，而原因藏在远端。
    """
    for st in _pvesh(host, node, "/storage"):
        content = str(st.get("content") or "")
        if "backup" in content or "dump" in content:
            return str(st.get("storage") or "")
    return ""


def _last_backup(host: str, node: str):
    """最近一次 vzdump 任务：`(结束时间, 状态, 台数)`，没有就 None。"""
    tasks = _pvesh(host, node, "/tasks", extra=" --typefilter vzdump --limit 1")
    if not tasks:
        return None
    t = tasks[0]
    return t.get("endtime"), (t.get("status") or "").upper(), t.get("id")


def pve_backup(worker: bool = False) -> int:
    name, host = PVE_NODES[0]
    if not worker and not _consume_arm("pve-backup"):
        try:
            last = _last_backup(host, name)
        except OSError as e:
            return emit(False, "查不到备份记录：%s" % _short(e), "—")
        if not last:
            return emit(True, "还没有一次 vzdump · 60 秒内再按一次", "没记录")
        end, status, _ = last
        try:
            age_h = (time.time() - float(end or 0)) / 3600.0
            big = "%dh" % round(age_h) if age_h < 99 else "%dd" % round(age_h / 24)
        except (TypeError, ValueError):
            big = "—"
        word = "全部成功" if status == "OK" else ("有失败" if status else "未知")
        return emit(True, "%s · %s · 60 秒内再按一次" % (name, word), big)
    if not worker:
        Task("pve-bk", "vzdump · 全部").tick()
        spawn(["pve", "backup"])
        return emit_running("pve-bk", "vzdump · 全部")
    task = Task("pve-bk", "vzdump · 全部")
    started = []
    for i, (n, h) in enumerate(PVE_NODES):
        task.tick(msg="%d/%d · %s" % (i + 1, len(PVE_NODES), n))
        try:
            storage = _dump_storage(h, n)
            if not storage:
                started.append("%s 无 dump 存储" % n)
                continue
            _pvesh(h, n, "/vzdump", method="create",
                   extra=" --all 1 --mode snapshot --compress zstd --storage %s" % storage)
            started.append("%s 已起" % n)
        except OSError as e:
            started.append("%s 失败" % n)
            print("  %s: %s" % (n, _short(e)), file=sys.stderr)
    failed = [s.split(" ")[0] for s in started if not s.endswith("已起")]
    ok = not failed
    # 同 pve_upgrade：`pve1 已起 · pve2 已起` 这种串会超出第一行 7.1em 的
    # 预算（见 widgets/hud.py 的 `LAMP_W` 注释），而它恰好是"操作结果"
    # 那一态最该看清的一句。
    if ok:
        msg = "%d 台已提交" % len(PVE_NODES)
    elif len(failed) == len(PVE_NODES):
        msg = "%d 台全失败" % len(PVE_NODES)
    else:
        msg = "%s 失败" % failed[0]
    task.done(ok, msg, "备份中" if ok else "失败")
    return emit(ok, msg, "备份中" if ok else "失败")


# ----------------------------------------------------------------------
# 清理（mac-clean）
# ----------------------------------------------------------------------
#
# Delegates to ~/.local/bin/mac-clean (allowlist model): one policy shared by
# terminal and panel. Six explicit tiers: --docker --caches --traces --logs
# --backups --purge-trash. NOT --all: the extra mole tier walks network mounts
# (~/Library/CloudStorage, nfs/smb homes) and took 171s for 136KB vs 2.3s for
# 2.1GB without it; a panel key must not carry a 5-minute tail. Run
# `mac-clean --all` in a terminal for the full version.
# -y = real delete (otherwise dry-run); --permanent = skip Trash (same volume,
# so trashing frees nothing); --json = machine-readable stdout.
# Never --docker-images / --docker-images-all / --dev-caches / --mole-purge:
# those force re-pulls or rebuilds and must be named in a terminal.
#
# Still runs as a background worker: usually 2–3s, but docker prune on a large
# cache can take tens of seconds and Companion kills exec at 20s (see Tasks).

#: 宏定义在 `~/.local/bin/mac-clean`，**不在本仓库**——它是独立工具，面板只是
#: 它的一个调用方。写绝对路径：Companion 的 exec 不经过登录 shell，`~` 不可靠。
MAC_CLEAN = os.path.join(HOME, ".local", "bin", "mac-clean")
MAC_CLEAN_ARGS = ("--docker", "--caches", "--traces", "--logs", "--backups",
                  "--purge-trash", "-y", "--permanent", "--json")

#: stdout（那段 JSON）和 stderr（失败项 `! path`）分两个文件：合在一起，
#: JSON 后面会跟着人的话，"哪一句是机器的"就得靠猜。
CLEAN_RESULT = os.path.join(CACHE, "clean-result.json")
CLEAN_ERR = os.path.join(CACHE, "clean-result.err")
CLEAN_PID = os.path.join(CACHE, "clean.pid")
CLEAN_WORKER_LOCK = os.path.join(CACHE, "clean-worker.lock")

#: 心跳断了多久算 worker 死了（秒）。worker 每 1 秒 tick 一次，8 秒足够
#: 跨过"系统忙、调度晚了几拍"，又不至于让人对着卡住的屏等半分钟。
CLEAN_BEAT_MAX = 8.0

#: 整轮上限（秒）。常见整轮 2–3 秒，慢只慢在 `docker builder prune`（缓存大时
#: 几十秒；mac-clean 内部给它 600 秒，这里不跟那么久）。300 秒足够跑完一次
#: 真正大的 prune，又不至于让"卡住了"转七分钟。**砍断 docker prune 是安全的**
#: ——它幂等，下次接着清。
CLEAN_TIMEOUT = 300


def _clean_env() -> dict:
    """mac-clean 的运行环境：干净 PATH + 剥掉沙箱注入。

    2026-11-21 实测：从某些 AI 工作台类 Electron 宿主的 shell 里调 act.py 时，PATH 前面
    塞满了宿主的沙箱 shim 目录，于是 mole 走"brokered
    program policy check"，检查不可用就只写一行错误然后退出——扫描永远跑不完。
    Companion 自己 exec 用的是 LaunchServices 环境、本来没这问题，但手动调
    act.py 会踩到。给一个只含系统目录（含 homebrew）的 PATH，两条路行为一致。
    """
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("SANDBOX_CENTER", "CODEBUDDY_SANDBOX"))
           and k not in ("NODE_OPTIONS", "ELECTRON_RUN_AS_NODE")}
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    return env


def _clean_pid() -> int:
    try:
        with open(CLEAN_PID, encoding="utf-8") as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return 0


def _clean_running() -> bool:
    """pid 文件指向的进程还活着吗。

    用 `os.kill(pid, 0)` 而不是 `pgrep mac-clean`：mac-clean 是我们
    `start_new_session` 拉起来的独立进程，pid 就写在文件里；按名字找会在
    "人正好在终端手敲了一次"的时候误判成面板任务在跑。
    """
    pid = _clean_pid()
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _clean_worker_lock():
    """worker 的单实例锁。抢不到返回 `None`。

    为什么需要：前台发现心跳断了会补一个 worker，而老的 worker 可能只是
    被挂起、还没被系统回收。两个 worker 同时 tick 会互相覆盖帧（秒数在
    两个 `t0` 之间来回跳）。这把锁让后来者直接退——反正现有的那个还在盯
    同一个 pid，谁盯都一样。

    `LOCK_NB` 不阻塞：抢不到就是"有人在看"，不是"等它看完"。
    """
    os.makedirs(CACHE, exist_ok=True)
    fd = os.open(CLEAN_WORKER_LOCK, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _clean_start() -> int:
    """起一次 mac-clean，返回它的 pid。

    `start_new_session=True` 是必须的：Companion 的 exec 一到 20 秒就杀掉整棵
    子进程树，而 mole 重扫要 80 秒。不脱会话的话，清理会在第 20 秒被拦腰砍断
    ——砍在 docker prune 中间还好，砍在删到一半的缓存目录上就是半拉子状态。

    用 `sys.executable` 而不是直接执行脚本：mac-clean 的 shebang 是
    `#!/usr/bin/env python3`，而 Companion 的环境里 `env python3` 解析到哪个
    解释器不确定（也可能是 3.9 的 /usr/bin/python3）。用当前解释器跑，两边
    版本一定一致。
    """
    os.makedirs(CACHE, exist_ok=True)
    out = open(CLEAN_RESULT, "wb")
    err = open(CLEAN_ERR, "wb")
    try:
        proc = subprocess.Popen(
            [sys.executable, MAC_CLEAN] + list(MAC_CLEAN_ARGS),
            stdout=out, stderr=err, stdin=subprocess.DEVNULL,
            start_new_session=True, env=_clean_env())
    finally:
        out.close()
        err.close()
    with open(CLEAN_PID, "w", encoding="utf-8") as f:
        f.write(str(proc.pid))
    return proc.pid


def _clean_kill(pid: int) -> None:
    """超时之后收掉它。不抛：杀不掉也要让 worker 走完、把失败写在屏上。

    **pid<=0 直接返回**：`os.kill(0, SIGTERM)` 是"发给整个进程组"，
    那会把 Companion 的 worker 一起带走——这个守卫不是防御式编程，
    是逃过一劫。
    """
    if pid <= 0:
        return
    for sig in (15, 9):
        try:
            os.kill(pid, sig)
        except OSError:
            return
        for _ in range(10):
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(0.1)


def _clean_read() -> dict:
    """读 mac-clean 的 JSON。`{}` = 没有 / 还没写完 / 根本不是 JSON。

    只取四个字段：

        freed   `total_freed_bytes`（int）—— 面板要自己算紧凑写法（`2.6G`）
        items   `results[].items` 求和 —— 条屏①的"删 N 项"
        errors  `errors`（非空 = 有项没删掉，条屏要说出来）
        ts      `timestamp` 切到"月-日 时:分"

    不取 `total_freed_human`：那是给人读的 `2.6GB`，条屏要 `2.6G`，自己算。
    `raw_decode` 而不是 `json.loads(整个文件)`：mac-clean 起手可能打一行告警，
    从第一个 `{` 开始解才是稳的（它的 `_first_json` 同一个思路）。
    """
    try:
        with open(CLEAN_RESULT, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return {}
    idx = text.find("{")
    if idx < 0:
        return {}
    try:
        data, _end = json.JSONDecoder().raw_decode(text[idx:])
    except ValueError:
        return {}
    if not isinstance(data, dict) or "total_freed_bytes" not in data:
        return {}
    rows = [r for r in (data.get("results") or []) if isinstance(r, dict)]
    raw_ts = str(data.get("timestamp") or "")
    # `2026-11-29T16:26:57` → `11-29 16:26`。取不到就给当下时间，
    # 条屏上宁可写"刚清完"也不要写一串空。
    ts = raw_ts[5:16].replace("T", " ") or time.strftime("%m-%d %H:%M")
    return {
        "freed": int(data.get("total_freed_bytes") or 0),
        "items": sum(int(r.get("items") or 0) for r in rows),
        "errors": [str(e) for e in (data.get("errors") or [])],
        "ts": ts,
    }


def _clean_err_tail(limit: int = 60) -> str:
    """stderr 最后一行非空内容，压到条屏读得下。

    mac-clean 失败时（参数错、脚本崩）不会产出 JSON，能拿到的只有这行字。
    """
    try:
        with open(CLEAN_ERR, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:limit] if lines else ""


def _clean_phase(el: float) -> str:
    """跑着的时候条屏①写什么。

    mac-clean 中途一个字都不打（报告在最后一次性打印），所以这里只能说
    "走到哪一步"，说不了"删了多少"。现在只跑六档、不含 mole，步骤顺序：

        docker builder prune → caches → traces/logs/backups → purge-trash

    后四步都是几个目录的 stat，秒级；**能慢的只有第一步**。所以 30 秒还
    没完，基本就是 docker 在面对一个大构建缓存——直接写 `docker`，比
    "清理中"更有信息。**这是估计，不是读数**：估计写错顶多文案偏一句。
    """
    if el < 6:
        return "清理中 · %ds" % el
    if el < 30:
        return "清缓存 · %ds" % el
    # `docker · 120s` 实测约 108px，可用 142px，留得住余量。
    return "docker · %ds" % el


def _human(n: int) -> str:
    """字节数 → 人看得懂的单位。**不是永远 GB。**

    2026-11-21 用户指出：`0.70 GB`、`0.01 GB` 这种读数看不出量级，小数值
    全变成 `0.01`。而条屏大字只有一行，选错单位等于白占。

    规则按"两位有效数字下能看清量级"来定：

        >= 1 GB    → `3.19 GB`
        >= 10 MB   → `776 MB`      （三位整数，一眼看到"接近 0.8 个 G"）
        >= 1 MB    → `5.8 MB`
        >= 1 KB    → `374 KB`
        < 1 KB     → `512 B`

    为什么不在 1 GB 以下也用两位小数 GB：`0.01 GB` 和 `0.00 GB` 会混在一起，
    而 `5.8 MB` 和 `512 B` 之间不会混淆。**单位的目的是区分量级，不是统一。**
    """
    if n >= 1_000_000_000:
        # 两位小数只在 <10 GB 时才有意义：`10.00 GB` 那两位是假的精度，
        # 而 `1.05 GB` 的差别是真的。
        return ("%.1f GB" if n >= 10_000_000_000 else "%.2f GB") % (n / 1e9)
    if n >= 10_000_000:
        return "%d MB" % (n / 1e6)
    if n >= 1_000_000:
        return "%.1f MB" % (n / 1e6)
    if n >= 1_000:
        return "%d KB" % (n / 1e3)
    return "%d B" % n


def _compact(n: int) -> str:
    """字节数 → **不带 `B`** 的紧凑写法，给条屏①那种窄行用。

        `3.19G` / `999M` / `189K` / `512`

    和 `_human()` 的区别只是省两个字符，但条屏①只有 142px，
    两个字符就是会不会换行的差别。同一页 `下行 1.1M` 也是这个写法。
    """
    if n <= 0:
        # `省0` 会被读成"省了 0 个什么"。加一个单位让它自解释：
        # "删3项·省0B" = 删了三个东西，但它们本来就是空的。
        return "0B"
    text = _human(n)
    if text.endswith(" B") or text.endswith("B"):
        # `512 B` → `512`；`999 MB` → `999M`；`3.19 GB` → `3.19G`
        text = text.replace(" ", "").rstrip("B")
    return text


def _clean_worker() -> int:
    """看着 mac-clean 跑完，把结果写进任务帧。

    只做三件事：每秒 tick 一次（屏上要有个东西在动）、跑超时收掉、
    结束时把 JSON 翻成人话。**删文件不是这里的事**——那是 mac-clean 的活，
    这里连文件路径都不碰。

    **单实例**：前台在"心跳断了"的时候会补一个 worker，补的这一个可能和
    老的那个（还没被系统回收的）短暂共存。抢不到 `CLEAN_WORKER_LOCK` 就
    直接退，保证同一时刻只有一个在写帧。
    """
    lock = _clean_worker_lock()
    if lock is None:
        return 0
    try:
        # 秒数接着上一次的 `started` 走：worker 被补起来的时候屏上不该从
        # 0s 重新数——那会让人以为"重来了"，而实际 mac-clean 一直在跑。
        prev = task_of("clean")
        task = Task("clean", "清理中", unit="")
        task.t0 = float(prev.get("started") or 0) or time.time()
        pid = _clean_pid()
        t0 = time.time()
        while _clean_running():
            el = time.time() - t0
            if el > CLEAN_TIMEOUT:
                _clean_kill(pid)
                task.done(False, "超时 · 已停止", "—")
                return emit(False, "清理超时", "—")
            task.tick(msg=_clean_phase(el))
            time.sleep(1.0)

        got = _clean_read()
        if not got:
            # 没 JSON 就是没跑成：参数错（rc=2）、脚本崩、或者被系统拦了。
            # 唯一能拿到的事故现场是 stderr 最后一行。
            why = _clean_err_tail() or "没拿到结果"
            task.done(False, why, "—")
            return emit(False, why, "—")

        items, freed, errors = got["items"], got["freed"], got["errors"]
        # `errors` 里是删失败的路径。全失败（items==0 且 errors 非空）要报红灯、
        # 而且文案不能写"没有可清的"——那等于把失败说成"本来就没事"。
        ok = bool(items) or not errors
        if not items and errors:
            msg = "全失败 · %d 项" % len(errors)
        elif not items:
            msg = "没有可清的"
        elif errors:
            msg = "删 %d 项 · %d 项失败" % (items, len(errors))
        else:
            msg = "已删 %d 项" % items

        # Row 1 composes "66 items · 133MB freed" from structured fields, not
        # by slicing msg: wording changes, field names do not. freed is compact
        # ("3.19G") because row 1 has 142px. items=0 and freed=0 are written as
        # "" rather than "0": the HUD tests length(items) > 0, and "0" would show
        # "0 items · 0B", displacing the free-space line with a nothing-happened
        # record. Empty string falls back to free space; the green lamp already
        # says "pressed, nothing to clean".
        task.done(ok, msg, _human(freed), ts=got["ts"],
                  items=str(items) if items and freed else "",
                  freed=_compact(freed))
        return emit(ok, msg, _human(freed))
    finally:
        os.close(lock)


def clean_run(worker: bool = False) -> int:
    """K2：跑一次 `mac-clean --all`。**真删**，不是报告。

    前台只负责起任务：`exec` 20 秒就被 Companion 掐断，而清单过期的那一轮
    要 80–100 秒。真活儿在 worker 里，进度和结果走 `tasks.json`，
    条屏从那里读（见「任务」一节）。

    重复按：第二次按**不会**再起一份。两轮 prune 撞在一起，docker 那边会报
    "resource busy"，条屏也会被两个 worker 交替写。按了只把当前那一帧念一遍。
    """
    if worker:
        return _clean_worker()

    if not os.path.exists(MAC_CLEAN):
        return emit(False, "没装 mac-clean", "—")

    if _clean_running():
        t = task_of("clean")
        if t.get("state") != "running":
            Task("clean", "清理中", unit="").tick()
        elif _beat_stale("clean", CLEAN_BEAT_MAX):
            # mac-clean 还活着，但写帧的人已经不在了（崩了、被系统杀了、
            # 沙箱把子进程收走了）。**补一个 worker 接手**：它读同一个
            # pid 文件，接着盯、接着 tick。不补的话，屏上那盏黄灯会一直
            # 转到天荒地老，而人看到的是"这键卡住了"。
            spawn(["clean", "run"])
            t = task_of("clean")
        return emit_running("clean", t.get("msg") or "清理中")

    Task("clean", "清理中", unit="").tick(msg="准备清理")
    try:
        _clean_start()
    except OSError as exc:
        # 起不来（权限、解释器没了）也必须把任务从 running 改成失败，
        # 不然屏上那盏黄灯会一直转下去。
        Task("clean", "清理中", unit="").done(False, _short(exc), "—")
        return emit(False, "起不来：%s" % _short(exc), "—")
    spawn(["clean", "run"])
    return emit_running("clean", "清理中")


# ----------------------------------------------------------------------
# 入口
# ----------------------------------------------------------------------

COMMANDS = {
    ("speed", "wan"): speed_wan,
    ("speed", "lan"): speed_lan,
    ("pve", "check"): pve_check,
    ("pve", "upgrade"): pve_upgrade,
    ("pve", "backup"): pve_backup,
    ("clean", "run"): clean_run,
}

#: 子命令 → 它写的任务名。条屏按这个名字从 `tasks_raw` 里取帧
#: （见 `panel/core/feed.py` 的 `task_hud`），**两处必须一致**。
TASK_NAMES = {
    "speed wan": "wan",
    "speed lan": "lan",
    "pve upgrade": "pve-up",
    "pve backup": "pve-bk",
    # `clean run` 以前不在这张表里，于是 worker 抛异常时没人把任务改成失败，
    # 屏上那盏黄灯会一直转。补上。
    "clean run": "clean",
}


def main(argv) -> int:
    # `--worker` 是内部开关：同一条命令、同一个入口，只是这段代码跑在
    # 脱离会话的子进程里。用参数而不是另写一套 `_worker.py`，是因为
    # worker 要用到这里全部的工具函数（_ssh / _pvsh / _download），
    # 拆文件之后第一个 import 就会把两边又粘回去。
    worker = "--worker" in argv
    args = [a for a in argv if a != "--worker"]
    if len(args) < 2 or tuple(args[:2]) not in COMMANDS:
        print("用法: act.py speed|pve|clean <wan|lan|check|upgrade|backup|run>",
              file=sys.stderr)
        print("可用: %s" % ", ".join(" ".join(k) for k in COMMANDS), file=sys.stderr)
        return emit(False, "参数不认识", "—")
    try:
        return COMMANDS[tuple(args[:2])](worker=worker)
    except Exception as e:                                   # noqa: BLE001
        # 任何没预料到的异常都要落成一行 JSON：静默失败会让条屏永远停在
        # 上一次的结果上，而人会以为"按了没反应"。
        print(_short(e), file=sys.stderr)
        # 异常时**必须**把任务从 running 改成失败：不然屏上那盏黄灯会一直
        # 转下去，而 worker 早就死了——这是三态里最容易出的一种谎。
        name = TASK_NAMES.get(" ".join(args[:2]))
        if name and worker:
            try:
                Task(name, "").done(False, "出错：%s" % _short(e), "—")
            except Exception:                                # noqa: BLE001
                pass
        return emit(False, "出错：%s" % _short(e), "—")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
