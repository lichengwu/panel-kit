#!/usr/bin/env python3
"""K3 息屏之后，把桌上那几盏灯也关掉。

它解决什么问题
--------------
K3 按下第三个模式是「关屏」：面板自己发 `set_brightness 0`，驱动补丁
（`scripts/patch-mirabox-screenoff.sh`）把它翻成 `HAN` —— 背光和旋钮灯环
一起灭，整块设备看起来像断电。但**房间不会跟着黑**：显示器背后那条灯、
几盏灯还亮着。它们分属两个系统（Skydimo 在本机串口上，
另外两盏在 HA 里），息屏这个动作却只按一次。

所以 K3 的按下序列最后多一条 `exec python3 scripts/screenoff.py`。

为什么不是在 Companion 里直接排三条动作，而要先读一次模式
--------------------------------------------------------
一条动作改不了"看情况"：K3 的按下是 自动 → 手动 → 关屏 → 自动 的循环，
只有第三步该关灯。Companion 的动作组没有条件分支（`action_group` 只有
`sequential` / `parallel`），所以判断只能落在脚本里。

读的是 Companion 自己的变量 `ui_bri_mode`（0 自动 / 1 手动 / 2 关屏），
走它自己的 REST 口，**不经过任何外部系统**——这也是这条脚本能在"K3 按下
之后立刻"知道答案的原因：变量在同一个进程里已经写完了。

为什么不直接用 HA 关 Skydimo 那盏
-------------------------------
HA 里确实有 that desk-strip `light` entity（模板灯，轮询 Companion 模块）。
但那条链是 Mac → Companion 模块 → HA 模板 → Skydimo 云 → 本机 core，
一次息屏要绕三台机器。本机模块自己有 HTTP 口，直接叫它就行：

    GET http://127.0.0.1:8000/instance/conn-skydimo/power?value=off

HA 那两盏没有本地口，只能走 HA。而 HA 的令牌**只存在路由器**
（`/etc/ha-panel.conf`，600 权限；`hapanel.uc` 头注写了为什么不下发到
Mac：那等于把整台 HA 的读写钥匙复制一份到面板机上）。所以这两盏走
路由器上新加的 `haact.cgi`：

    GET <router>/cgi-bin/haact.cgi?act=screenoff&k=<write_key>
    （URL 来自 site.json devices.lamp.router_off_url；口令来自
    site.json router.write_key，与路由器 PANEL_WRITE_KEY 一致）

`haact.uc` 里是**白名单**：这个动作写死了关哪两盏，不接受外部传实体名。
一个只做一件事的端点，调错了也只是把那两盏关掉。

失败怎么办
---------
**什么都不做，只写一行日志。** 息屏本身已经成功了（屏黑了），灯没关是
"少做了一件好事"，不该反过来让 K3 变成"按了没反应"。日志落在
`~/.cache/panel-kit/screenoff.log`，一行一次，方便事后查"那天为什么没关灯"。

返回码始终 0：exec 动作不读返回码，非 0 只会在 Companion 日志里多一条
红色警告，反而盖住真正的信息。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time

# 运行期脚本的模块加载器全仓只有一份（见 scripts/_bootstrap.py 头注）。
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import _bootstrap  # noqa: E402



_http = _bootstrap.load_http()

#: Companion 的 admin 口。模块挂载点和自定义变量接口都在它下面。


COMPANION = "http://127.0.0.1:8000"
_site = _bootstrap.load_site()

#: Skydimo 模块的本地口（见模块 HELP.md 的「HTTP API」）。
SKY = COMPANION + "/instance/" + _site.get("devices.lamp.module", "conn-skydimo")

#: 路由器关灯口（可选）。没配的人 K3 只关本机灯——降级不崩。
ROUTER = _site.get("devices.lamp.router_off_url", "")

#: 写端点共享口令（路由器 /etc/panel-kit.conf 的 PANEL_WRITE_KEY）。
WRITE_KEY = _site.get("router.write_key", "")


def _router_url() -> str:
    """给关灯 URL 附上 ?k= 口令。口令住在 site.json，不嵌在配置 URL 里；
    URL 已带 k= 就不重复附。没配口令时原样返回（服务端会拒绝，
    日志里能看到原因）。"""
    if not ROUTER or not WRITE_KEY:
        return ROUTER
    if "?k=" in ROUTER or "&k=" in ROUTER:
        return ROUTER
    return ROUTER + ("&" if "?" in ROUTER else "?") + "k=" + WRITE_KEY

#: 息屏模式在 `panel/core/context.py` 里的取值（V_BRI_MODE）。
MODE_SCREEN_OFF = "2"

LOG = _site.cache_path("screenoff.log")


def _get(url: str, timeout: float) -> tuple:
    """GET 一个 URL，返回 `(状态码, 正文前 200 字)`。异常不外抛。

    绕代理的实现共享自 `scripts/n4http.py`——那条 502 坑（2026-10-22
    误判 HA 宕机）全仓库只写一份。
    """
    return _http.get(url, timeout=timeout, limit=200)


def screen_off_mode() -> str:
    """K3 现在是不是「关屏」模式。

    读不到返回空串。**读不到不等于关屏**——那会变成"网络抖一下就关灯"，
    而关灯是看得见后果的动作，宁可少做。

    多试一次的代价是 120ms，只在按 K3 时发生：`set_var` 与 `exec` 在同一个
    动作组里是顺序执行的，正常情况下第一次就能读到新值；留这次重试是为了
    "顺序"这件事哪天被谁改成并发时不至于静默失效。
    """
    url = COMPANION + "/api/custom-variable/ui_bri_mode/value"
    value = ""
    for attempt in (1, 2):
        code, text = _get(url, 1.5)
        value = text.strip().strip('"')
        if code == 200 and value == MODE_SCREEN_OFF:
            return value
        if attempt == 1:
            time.sleep(0.12)
    return value if code == 200 else ""


def log(line: str) -> None:
    """写一行日志。写不进去就算了——这条脚本不值得让面板报错。"""
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), line))
    except Exception:                                          # noqa: BLE001
        pass


def main() -> int:
    mode = screen_off_mode()
    if mode != MODE_SCREEN_OFF:
        # 自动/手动这两档不动灯——**尤其不能在"手动"时关灯**，
        # 那样按 K3 调亮度会顺手把桌子弄黑。
        log("skip mode=%s" % (mode or "?"))
        return 0

    results = []
    # ① 显示器背后那条（本机串口，走模块的本地口，十几毫秒）
    code, body = _get(SKY + "/power?value=off", 2.0)
    results.append("sky=%s" % (code or body))

    # ② HA 侧的灯（名单在路由器上，不在仓库里）。
    # 没配 router_off_url 的人只有本机灯——跳过，不是失败。
    router_url = _router_url()
    if router_url:
        code, body = _get(router_url, 8.0)
        try:
            detail = json.loads(body)
            results.append("ha=%s/%s" % (code, "ok" if detail.get("ok") else detail.get("error", "?")))
        except ValueError:
            results.append("ha=%s/%s" % (code, body[:60]))
    else:
        results.append("ha=未配置")

    log("screenoff %s" % " ".join(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
