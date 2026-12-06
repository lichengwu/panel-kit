"""Companion 启动：干净环境 + 「真的以 App 模式在跑」的自检。

为什么单独一个模块
------------------
2026-11-21 查了一整轮才找到的坑：**`ELECTRON_RUN_AS_NODE=1` 会让 Companion
的二进制变成 Node 解释器**。它不启动 App，把自己当 Node 跑完就退出——
退出码 0、不写日志、不建进程组。表现出来是「`open` 返回 0 但屏幕一直黑着」，
而且**全链路没有任何错误信息**。

那个变量不是用户设的，是某些 AI 工作台类 Electron 宿主注入到它
派生的 shell 里的（宿主用自己的 Electron 跑 Node 脚本需要它）。于是
「在这类宿主里跑 `panel apply`」必然踩到，「在普通终端里跑」一切正常。
完整排查见 `docs/incident-20261121-companion-起不来.md`。

修复本身只有一行（`env -u`），但**一行修复防不住复发**：
仓库里当时有 6 处启动 Companion 的地方，只修了 2 处；而且没有任何东西能
在下次坏掉时立刻喊出来。所以这里做两件事：

1. `clean_env()` / `open_command()` —— 启动方式的**唯一出处**。所有调用点
   都从这里取，不再各自拼 `open -a Companion`。
2. `wait_ready()` —— 判「真的起来了」，而不是「进程存在」。

为什么「进程存在」不够
----------------------
Node 模式下二进制也会短暂存在（几百毫秒），`pgrep` 在那个窗口里能匹配到。
更麻烦的是反过来：App 模式下有一堆 Helper 进程，光数个数会被 Helper 的
启动时序骗到。所以判据分三层，从弱到强：

    进程       主进程在（`MacOS/Companion`，不能用 pgrep -x）
    渲染进程   有 `Companion Helper (Renderer)` —— **Node 模式永远不会有**
    HTTP       `127.0.0.1:<port>/` 返回 200 —— 服务真的在监听

第二层是这个模块的核心：渲染进程是「App 模式」的**充分信号**。实测
（2026-11-21）App 模式下的进程构成：

    MacOS/Companion                              主进程
    Frameworks/Companion Helper.app/…            gpu-process / network
    Frameworks/Companion Helper (Renderer).app/… 渲染进程  ← 判据
    Resources/node-runtimes/node26/bin/node      模块运行时（别误判成 Node 模式）

最后那行是个陷阱：Companion **自己**会起 node 子进程跑模块，所以
「命令行里有 node」不能用来判断它是不是变成了 Node 解释器。

谁能 import 它
--------------
只依赖标准库，且不 import `panel` 里的任何东西——`scripts/` 下的脚本按
文件路径直接加载它（和 `core/spark.py` 同一条约定），不该为此背起整个
`panel/__init__.py`（那会拉起六个场景）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Tuple

#: App 的安装路径。判进程时用它锚定，见 `_processes()` 里为什么不能用 pgrep。
APP_DIR = "/Applications/Companion.app/"

#: 主进程可执行文件的后缀（相对 APP_DIR）。
MAIN_SUFFIX = "/Contents/MacOS/Companion"

#: 渲染进程的命令行标记。**App 模式的充分信号**：Node 模式不会有渲染进程。
RENDERER_FLAG = "--type=renderer"

#: 会让 Electron 二进制变成 Node 解释器的环境变量。
#:
#: `NODE_OPTIONS` 一起清：宿主还会塞一个
#: `--require=…/node-language-shim.cjs` 进去，那是给宿主自己的 Node 用的，
#: Companion 加载它没有意义（而且路径可能不存在）。
POISON_VARS = ("ELECTRON_RUN_AS_NODE", "NODE_OPTIONS")

#: Companion 的 HTTP 端口。和 `~/Library/Application Support/companion/
#: config.json` 的 `http_port` 一致；那里改了这里也要改，所以留了参数口子。
DEFAULT_PORT = 8000


def poisoned(env: Optional[Dict[str, str]] = None) -> List[str]:
    """当前环境里有哪些「会让 App 变 Node」的变量。空列表 = 干净。

    给自检和演练脚本用：先说清环境脏在哪，再去启动，失败时才好归因。
    """
    e = os.environ if env is None else env
    return [k for k in POISON_VARS if e.get(k)]


def clean_env(env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """去掉污染变量的环境副本。**不改调用者自己的环境。**

    宿主自己还需要那两个变量，所以只给「启动 Companion 这一次
    调用」用干净副本，不动 `os.environ`、不写任何配置文件。
    """
    e = dict(os.environ if env is None else env)
    for k in POISON_VARS:
        e.pop(k, None)
    return e


def open_command(app: str = "Companion") -> List[str]:
    """启动 Companion 的命令**唯一出处**。

    用 `env -u` 而不是传 `env=` 给 subprocess：`open` 是把启动请求交给
    LaunchServices，由它去创建 App 进程——`subprocess(env=...)` 只影响
    `open` 自己，管不到 App。实测过的正确姿势是让 `env -u` 清掉变量后再
    执行 `open`，这样 LaunchServices 继承到的就是干净环境。

    `env` 用绝对路径 `/usr/bin/env`：宿主的 PATH 前面塞了一串自己的
    shim 目录，那里可能有
    同名包装。启动 App 这种事不该经过任何 shim。
    """
    env_bin = shutil.which("env") or "/usr/bin/env"
    if not os.path.isabs(env_bin):
        env_bin = "/usr/bin/env"
    cmd = [env_bin]
    for k in POISON_VARS:
        cmd += ["-u", k]
    return cmd + ["open", "-a", app]


#: 上一次 `_ps_output()` 是否失败。None = 还没探过。
#: 用来把"探针坏了"和"App 没跑"分开报，见 explain()。
_ps_failed: Optional[bool] = None


def _ps_output() -> Optional[str]:
    """拿 `ps -eo pid,args` 的输出；**拿不到返回 None，不是空串**。

    为什么必须区分（2026-11-21 push 后复查踩到）
    ------------------------------------------
    某些受限 shell 里 `ps` 会被拒绝执行（实测报
    `(eval):1: operation not permitted: ps`）。原来这里 `except: return ([], [])`，
    于是自检把**探针失败**报成"主进程=False 渲染进程=False"，而同一时刻
    HTTP 是 200、`pgrep` 能数到 3 个进程 —— 看起来像"App 坏了但端口还开着"，
    完全是误导。

    **探针自己坏了要说是探针坏了。** 静默降级成"没在跑"会让人去重启一个
    本来好好跑着的 App，甚至去查根本不存在的故障。

    `ps` 拿不到时退回 `pgrep -f`：它有前面记的三个坑（正则元字符、自匹配、
    撞宿主），所以只用来判"有没有"，**不用来判渲染进程**——那需要看命令行
    参数，pgrep 做不到可靠区分。宁可少报一层，也不假报。
    """
    global _ps_failed
    try:
        r = subprocess.run(["ps", "-eo", "pid,args"],
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            _ps_failed = False
            return r.stdout
    except Exception:                                    # noqa: BLE001
        pass
    _ps_failed = True
    return None


def probe_degraded() -> bool:
    """进程探针是否降级了（`ps` 不可用）。给 explain() 和 doctor 用。"""
    return bool(_ps_failed)


def _pgrep_fallback() -> bool:
    """`ps` 不可用时的兜底：有没有 Companion 主进程。

    用 `-f` 匹配完整路径而不是 `-x`（进程名被 Electron 改过）。这条会受
    自匹配影响，所以**只在 ps 失败时用**，且结论只说"疑似在跑"。
    """
    try:
        r = subprocess.run(["pgrep", "-f", APP_DIR + "Contents/MacOS/Companion"],
                           capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:                                    # noqa: BLE001
        return False


def _processes() -> Tuple[List[int], List[int]]:
    """数一遍 Companion 的主进程和渲染进程，返回 `(主 pid, 渲染 pid)`。

    为什么不用 `pgrep -f`（三个坑，都实测踩过）
    ------------------------------------------
    1. **括号是正则元字符。** `pgrep -f "Companion Helper (Renderer)"`
       匹配不到字面括号——它把 `(Renderer)` 当分组。于是 App 明明好好在跑，
       自检却报"没有渲染进程"，**把正常状态误判成故障**。
    2. **pgrep 会匹配到自己。** `pgrep -f "…type=renderer"` 的那条命令行
       本身就含这个串，于是它总能匹配到一个 PID（它自己或它的父 shell），
       判据永远为真。
    3. **子串匹配会撞上宿主。** 宿主也是 Electron，也有
       `Helper (Renderer)`；而调用方的 shell 命令行里可能整段带着这些
       字符串（比如 heredoc 里的脚本内容）。

    所以判据锚定在**命令行的第一个 token 必须是 App 内的可执行文件路径**：
    进程真的是从 `/Applications/Companion.app/…` 起来的，而不是"命令行里
    提到过这个路径"。这一条同时解决上面三个问题。

    另外不能用 `pgrep -x Companion`：`-x` 比的是进程名，而 Electron 主进程
    的可执行文件全路径是 `.../MacOS/Companion`，Helper 们叫
    "Companion Helper" 之类，`-x` 匹配不上。
    """
    out = _ps_output()
    if out is None:
        # **探不到 ≠ 没在跑。** 见 _ps_output() 的注释。
        return ([], [])

    main: List[int] = []
    renderer: List[int] = []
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
        if exe.endswith(MAIN_SUFFIX):
            main.append(pid)
        elif RENDERER_FLAG in args:
            renderer.append(pid)
    return (main, renderer)


def has_main() -> bool:
    """主进程在不在。`ps` 被拒时退回 pgrep——**"探针坏了"不等于"没在跑"**。

    2026-11-22 踩到：`stop()` 原来只看这一条，而这个 sandbox 里 `ps` 被拒，
    于是 `stop()` 认为"没有进程"直接返回 False，一个字节都没杀。后果很隐蔽：
    `set-theme.sh` 的"先停 → 再写 → 后起"里第一步空转，`apply` 写进库的新配色
    被还活着的 Companion 用内存状态盖回去——命令全绿、库里也是新配色，
    屏上一格没变。
    """
    if _processes()[0]:
        return True
    return probe_degraded() and _pgrep_fallback()


def has_renderer() -> bool:
    """有渲染进程 = 真的以 App 模式在跑（Node 模式永远没有）。"""
    return bool(_processes()[1])


def http_ok(port: int = DEFAULT_PORT, timeout: float = 3.0) -> Tuple[bool, str]:
    """HTTP 探活。返回 `(通不通, 说明)`。

    **必须绕开代理**：宿主环境里常有 `http_proxy`，拿它去连 127.0.0.1
    会得到 502，而 502 的 body 是 HTML —— 看起来像"服务坏了"，实际是
    探针自己走错了路。用空的 ProxyHandler 显式禁用。
    """
    url = "http://127.0.0.1:%d/" % port
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as r:
            code = getattr(r, "status", None) or r.getcode()
            return (code == 200, "HTTP %s" % code)
    except urllib.error.HTTPError as e:
        return (False, "HTTP %s" % e.code)
    except Exception as e:                                # noqa: BLE001
        return (False, type(e).__name__)


def snapshot(port: int = DEFAULT_PORT) -> Dict[str, object]:
    """一次体检，三层判据 + 环境污染情况。给演练脚本和 doctor 用。"""
    ok, detail = http_ok(port)
    main, renderer = has_main(), has_renderer()
    degraded = probe_degraded()
    return {
        "main": main,
        "renderer": renderer,
        "http": ok,
        "http_detail": detail,
        "poisoned": poisoned(),
        # 探针降级时不下"App 模式正常"的结论——判据本身不完整。
        # 但给出 `acceptable`：退化判据（HTTP + pgrep）够不够让部署继续。
        "probe_degraded": degraded,
        "app_mode": (main and renderer and ok) if not degraded else False,
        "acceptable": ((main and renderer and ok) if not degraded
                       else (ok and _pgrep_fallback())),
    }


def explain(snap: Dict[str, object]) -> str:
    """把体检结果翻译成**一句人能照着做的话**。

    这里刻意区分「没起来」和「起来了但不是 App 模式」——后者就是
    ELECTRON_RUN_AS_NODE 那个坑，两者的处置完全不同，混成一句
    "启动失败"等于把查了一整轮的结论又丢掉。
    """
    if snap.get("app_mode"):
        return "App 模式正常（主进程 + 渲染进程 + %s）" % snap.get("http_detail")

    # **先说探针坏了**，别让人去查一个不存在的 App 故障。
    if snap.get("probe_degraded"):
        alive = _pgrep_fallback()
        return ("进程探针不可用（`ps` 被拒绝执行），**无法判定 App 模式**。"
                "pgrep 兜底：%s；HTTP %s。%s"
                % ("疑似在跑" if alive else "没探到进程",
                   snap.get("http_detail"),
                   "两者都在 → App 大概率正常，是探针的问题"
                   if alive and snap.get("http") else
                   "请在能用 ps 的环境里重跑 tools/companion-check.py"))

    main, renderer, http = (snap.get("main"), snap.get("renderer"),
                            snap.get("http"))
    if main and not renderer:
        return ("主进程在但**没有渲染进程**——很可能被 ELECTRON_RUN_AS_NODE "
                "变成了 Node 解释器。用 panel.core.applaunch.open_command() "
                "启动，别裸 open -a Companion")
    if not main and not http:
        return ("Companion 没在跑（无主进程、HTTP %s）。先确认 "
                "/Applications/Companion.app 存在，再看 "
                "docs/incident-20261121-companion-起不来.md"
                % snap.get("http_detail"))
    if main and renderer and not http:
        return ("App 进程齐了但 HTTP 不通（%s）——可能还在初始化，"
                "或 config.json 的 http_port 不是 %d"
                % (snap.get("http_detail"), DEFAULT_PORT))
    return "状态不明：%r" % snap


def _alive() -> bool:
    """还在跑吗——**按"真的能观察到"的那条路判断**。

    `ps` 被拒时 `has_main()` 恒为 False。拿它当"已退出"的判据，`stop()`
    会在发出 kill 的下一毫秒就返回"停好了"，而 Electron 还在关——
    它退出时会把内存里的控件表写回库，把紧接着 `apply` 写的颜色盖掉。
    2026-11-22 实测症状：`set-theme.sh blueprint-lit` 三行全绿、库里是新配色、
    屏上一格没变。
    """
    if probe_degraded():
        return _pgrep_fallback()
    return has_main()


def stop(timeout: float = 15.0) -> bool:
    """停掉 Companion，等它**真的退出**。返回是否本来在跑。

    用 `killall -TERM` 而不是 `osascript -e 'quit app …'`：后者在受限环境里
    返回 "privilege violation (-10004)" 且**不报错**，进程其实还活着
    （`tools/n4-calibrate.py` 里记过这个坑）。

    等待用 `_alive()`（探针降级时走 pgrep），**不能**用 `has_main()`：
    理由见 `_alive` 的说明。等满 `timeout` 还活着就升到 SIGKILL——
    一个"关不掉的 App"会让后面所有写库都变成白写，宁可强杀。
    """
    was = has_main() or _pgrep_fallback()
    if not was:
        return False

    for sig, budget in (("-TERM", timeout), ("-KILL", 5.0)):
        for cmd in (["killall", sig, "Companion"],
                    ["pkill", sig, "-x", "Companion"]):
            subprocess.run(cmd, capture_output=True)
        deadline = time.time() + budget
        while time.time() < deadline:
            if not _alive():
                return True
            time.sleep(0.25)
    return True


def start(app: str = "Companion") -> None:
    """用干净环境启动。不等就绪——等待交给 `wait_ready()`。"""
    subprocess.run(open_command(app), capture_output=True)


def wait_ready(port: int = DEFAULT_PORT, timeout: float = 40.0,
               poll: float = 1.0) -> Tuple[bool, Dict[str, object]]:
    """等到「真的以 App 模式在跑」，或超时。返回 `(成功?, 最后一次体检)`。

    为什么要等到 HTTP 200 而不是进程出现就算完：调用方（`panel apply` /
    `install-surface.sh`）接着就要截图或写库，进程刚起来时端口还没监听，
    那时候动手会拿到"连不上"，看起来像部署失败。

    超时给 40 秒：实测这台 Mac mini 冷启动到 HTTP 200 约 15–20 秒，
    留一倍余量。给短了会把"慢"误报成"坏"。
    """
    deadline = time.time() + timeout
    snap = snapshot(port)
    while True:
        if snap["app_mode"]:
            return (True, snap)
        # 探针降级（`ps` 不可用）时用 HTTP + pgrep 作**退化判据**。
        #
        # 为什么要有这一支：`wait_ready` 的调用方是 `panel apply` / repaint
        # 门禁。探针坏了不等于 App 坏了，若一律返回 False，退出码 4 会让
        # **launchd 从此不再重画**——一个探针的环境问题升级成面板停更。
        # 退化判据比三层弱（看不到渲染进程），所以 snap 里保留
        # `probe_degraded=True`，调用方能知道这次是打折验的。
        if snap.get("acceptable"):
            return (True, snap)
        if time.time() >= deadline:
            return (False, snap)
        time.sleep(poll)
        snap = snapshot(port)


def restart(port: int = DEFAULT_PORT, timeout: float = 40.0,
            app: str = "Companion") -> Tuple[bool, Dict[str, object]]:
    """停 → 起 → 等就绪。返回 `(成功?, 体检)`。

    顺序不能反：Companion **退出时**会把内存里的 surfaces/groupConfig 写回
    db.sqlite，所以"写库 → 重启"会被覆盖。调用方要先 stop、再写库、再 start
    ——需要那种顺序时别用这个函数，分别调 `stop()` / `start()` / `wait_ready()`。
    """
    stop()
    start(app)
    return wait_ready(port, timeout)