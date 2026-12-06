"""动作构造器：按下、旋转之后发生什么，全从这里出。

动作的形状
----------
每个动作都是 `{connectionId, definitionId, type, options, id, upgradeIndex}`。
`connectionId: "internal"` 是 Companion 自带的，不需要建连接；其余指向
`instances` 表里的连接（conn-net / conn-ha / conn-pve / conn-stock）。

本框架只封装 verified 的这几个：

  internal / set_page          跳到指定页（page 支持表达式——这是关键）
  internal / set_brightness    设备背光绝对值 0-100
  internal / adjust_brightness 背光相对增减 -100..100
  internal / inc_page dec_page 相对翻页
  internal / custom_variable_set_value  写变量（值可以是表达式）
  internal / delay             等待
  internal / exec              在本机跑一条命令（需开 shell 支持）
  internal / app_restart       让 Companion 自己重启（仅被托管时存在）
  conn     / get               发 HTTP GET，把 JSON 塞进变量

`set_page` 的 page 能吃表达式这件事，是这套框架能做成"状态机"而不是
"每个旋钮硬编码目标页"的前提。上一版设计文档判断它不支持，是错的：
`main.js` 里 `set_page:{options:[k4, EVt], optionsSupportExpressions:!0}`，
而 EVt 的 `page` 字段是 `{isExpression, value}` 形状，`optionsSupportExpressions`
为真意味着这一项可以给表达式。

surface 默认 `"self"`：动作作用于"当前触发它的那块设备"。这样同一套配置
接到模拟器或第二台 N4 上都不用改。

一个容易踩的坑：`Acts` 里几条动作是**按顺序**排的，但 Companion 一个按键里
的多个动作**默认并发执行**。所以"顺序"这件事必须在序列化时补一层
`action_group{execution_mode:"sequential"}`——那一步在 `control.py` 的
`_acts()` 里统一做，这里只负责把顺序记下来。
"""
from __future__ import annotations

from typing import List, Optional

from . import expr as E


class Acts:
    """一串动作的容器。负责按顺序编号，保证 id 唯一且可重现。

    id 必须唯一且**稳定**：Companion 的"取消/中止某次执行"按 id 定位。
    用自增序号而不是随机串，是为了同一个配置每次生成结果完全一致，
    `diff` 才不会漂。
    """

    def __init__(self) -> None:
        self._items: List[dict] = []

    # --- 导航 ---------------------------------------------------------

    def set_page(self, page, *, surface: str = "self") -> "Acts":
        """跳到某一页。`page` 可以是整数页号，也可以是表达式。

        表达式形态让"当前场景 + 1"这种计算成为可能，代价是每次求值都要
        读一次变量——对面板来说完全无所谓。
        """
        self._items.append({
            "connectionId": "internal",
            "definitionId": "set_page",
            "id": self._next("page"),
            "options": {
                "surfaceId": E.Bound(surface).to_companion(),
                "page": E.num(page).to_companion(),
            },
            "type": "action",
            "upgradeIndex": None,
        })
        return self

    def set_brightness(self, level, *, surface: str = "self") -> "Acts":
        """直接设定屏幕背光。`level` 可以是整数或表达式。

        为什么这条能真用：N4 驱动 `mirabox-stream-dock` 在 `registerProps` 里
        声明了 `brightness: true`，并且 `main.js` 里有 `setBrightness(o)` →
        `sendCmdSimple([76,73,71,0,0,n])` 直发硬件，还有 `setLedBrightness`
        管旋钮灯环。所以这是**真背光**，不是给画面加一层蒙版——不需要为
        每档亮度另出一套图。

        值会被驱动按 `pow(t/100, 0.75)` 做伽马校正，所以 20% 看起来比
        数字上更亮一点，这是有意的（人眼对暗部不线性）。四档取
        20 / 45 / 70 / 100 就是按这个曲线挑的，看着接近等差。

        **0 不是关屏**（v41 才查清）：`LIG` 命令里的 0 是"最暗"，屏上照样看得到
        画面。真关屏要发 `HAN`，驱动没实现，得先打
        `scripts/patch-mirabox-screenoff.sh`——补丁把设备层的 `setBrightness`
        改成"<=0 发 HAN、>0 先 DIS 唤醒再定亮度"。这里只负责说"我要 0%"。
        """
        self._items.append({
            "connectionId": "internal",
            "definitionId": "set_brightness",
            "id": self._next("bri"),
            "options": {
                "surfaceId": E.Bound(surface).to_companion(),
                "brightness": E.num(level).to_companion(),
            },
            "type": "action",
            "upgradeIndex": None,
        })
        return self

    def inc_page(self, *, surface: str = "self") -> "Acts":
        return self._page_delta("inc_page", surface)

    def dec_page(self, *, surface: str = "self") -> "Acts":
        return self._page_delta("dec_page", surface)

    def _page_delta(self, definition: str, surface: str) -> "Acts":
        self._items.append({
            "connectionId": "internal",
            "definitionId": definition,
            "id": self._next(definition[:3]),
            "options": {"surfaceId": E.Bound(surface).to_companion()},
            "type": "action",
            "upgradeIndex": None,
        })
        return self

    # --- 变量 ---------------------------------------------------------

    def set_var(self, name: str, value, *, create: bool = True) -> "Acts":
        """写一个自定义变量。`value` 给字符串就是字面量，给 Expr 就是表达式。

        `create=True` 让 Companion 在变量不存在时顺手建一个——省掉"先建变量
        再写变量"的两步，也避免了变量表漏项导致整个触发器静默失败。
        """
        self._items.append({
            "children": {},
            "connectionId": "internal",
            "definitionId": "custom_variable_set_value",
            "id": self._next("var"),
            "options": {
                "create": E.Bound(create).to_companion(),
                "name": E.Bound(name).to_companion(),
                "value": E.text(value).to_companion(),
            },
            "type": "action",
            "upgradeIndex": None,
        })
        return self

    # --- 连接 ---------------------------------------------------------

    def http_get(self, connection: str, url, *, into: str,
                 status_into: Optional[str] = None,
                 contenttype: str = "application/json") -> "Acts":
        """发一个 GET，把返回的 JSON 放进变量。

        `status_into` 建议总是给：拿不到 body 时，状态码是唯一能判断
        "是超时还是 404"的信息。本仓库的路由端点曾经因为 502 被代理拦截
        而被误判成服务挂了，那次就是靠状态码才分清。
        """
        opts = {
            "contenttype": E.Bound(contenttype).to_companion(),
            "header": E.Bound("").to_companion(),
            "jsonResultDataVariable": E.Bound(into).to_companion(),
            "result_stringify": E.Bound(False).to_companion(),
            "url": E.text(url).to_companion(),
        }
        if status_into:
            opts["statusCodeVariable"] = E.Bound(status_into).to_companion()
        self._items.append({
            "connectionId": connection,
            "definitionId": "get",
            "id": self._next("http"),
            "options": opts,
            "type": "action",
            "upgradeIndex": None,
        })
        return self

    def delay(self, ms: int) -> "Acts":
        self._items.append({
            "children": {},
            "connectionId": "internal",
            "definitionId": "delay",
            "id": self._next("wait"),
            "options": {"delay": E.Bound(ms).to_companion()},
            "type": "action",
            "upgradeIndex": None,
        })
        return self

    # --- 本机命令 / 进程 ----------------------------------------------

    def exec_cmd(self, command: str, *, cwd: Optional[str] = None,
                 timeout_ms: int = 20000, into: Optional[str] = None) -> "Acts":
        """在本机跑一条命令（等价 `sh -c`，所以管道、&&、引号都可用）。

        这是 Companion 的「System: Run shell command (local)」，属于它自己
        标成危险的那一类：必须在设置里打开 Run shell commands（等价
        `--enable-shell-command-support`），否则执行时只往日志里写一行 warn，
        **动作静默不生效**——屏幕上没有任何异常，只有"按了没反应"。
        这台机器上 `config.json` 的 `enable_shell_command_support` 是 true。

        `cwd` 一定给绝对路径。不给就是 Companion 进程自己的工作目录，而它是
        被 LaunchServices 从 `/` 拉起来的，任何相对路径都找不到文件；这种
        失败同上，安静得很。

        `into` 把 stdout 收进一个自定义变量（2026-11-08 接出来的）。这个
        选项一直在 Companion 的动作定义里（`targetVariable`），只是之前
        本框架没接——因为当时没有"本机要采数据"的场景。Mac 场景有了：
        `macstat` 打一行 JSON，面板拿 jsonpath 取字段，和路由器上的
        `/cgi-bin/netpanel.cgi` 对 NET 做的事一模一样。
        注意 `sh -c` 的 stdout 原样进变量，所以命令**只能**输出那一行。

        超时上限 20000ms 是它写死的（`min:500,max:20000,clampValues`），
        传大了会被悄悄夹到 20 秒，所以这里直接把范围卡死，别让上层以为
        自己传进去的是个长任务。
        """
        if not 500 <= timeout_ms <= 20000:
            raise ValueError("exec 超时只能 500..20000ms（Companion 会静默夹到 20s），收到 %r"
                             % (timeout_ms,))
        self._items.append({
            "connectionId": "internal",
            "definitionId": "exec",
            "id": self._next("exec"),
            "options": {
                "path": E.text(command).to_companion(),
                "cwd": E.text(cwd or "").to_companion(),
                "timeout": E.num(timeout_ms).to_companion(),
                # 不收 stdout 时给 null（Companion 认这个），给空串会被当成
                # 一个名字是空的变量，每次执行刷一条 `Unknown name`。
                "targetVariable": (E.text(into).to_companion() if into
                                   else E.Bound(None).to_companion()),
            },
            "type": "action",
            "upgradeIndex": None,
        })
        return self

    def restart(self) -> "Acts":
        """让 Companion 自己重启（服务进程退出，桌面端把它重新拉起来）。

        这条动作只在被托管时**存在**：`getActionDefinitions` 里它包在
        `if (COMPANION_IPC_PARENT || COMPANION_IN_SYSTEMD)` 里注册。桌面版
        Electron 拉起服务端时给的是 `env:{COMPANION_IPC_PARENT:1}`，所以在这台
        Mac 上有；裸跑的 headless 部署里没有，动作会静默失效。

        它做的事是：`close()` → 给父进程发 `{messageType:"exit",restart:true}`
        → 自己退出。父进程收到 restart 才重新 spawn。所以"重启"的可靠性
        完全等于"桌面端愿不愿意把子进程拉回来"，这不是本框架能保证的。
        """
        self._items.append({
            "connectionId": "internal",
            "definitionId": "app_restart",
            "id": self._next("restart"),
            "options": {},
            "type": "action",
            "upgradeIndex": None,
        })
        return self

    def raw(self, action: dict) -> "Acts":
        """逃生口：塞一个手写的动作。"""
        action.setdefault("id", self._next("raw"))
        self._items.append(action)
        return self

    # --- 输出 ---------------------------------------------------------

    def _next(self, kind: str) -> str:
        return "act-%s-%d" % (kind, len(self._items) + 1)

    def build(self) -> List[dict]:
        return list(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __bool__(self) -> bool:
        return bool(self._items)


def chain(*builders: "Acts") -> "Acts":
    """把几个动作组接起来。用于"先写变量再跳页"这种复合动作。

    顺序有意义：变量要先写，跳页之后页面会重绘，重绘读的就是新变量。
    反过来做，新页面会先用旧值画一帧再被纠正，肉眼能看到跳动。
    """
    out = Acts()
    for b in builders:
        for a in b.build():
            out._items.append(a)
    return out
