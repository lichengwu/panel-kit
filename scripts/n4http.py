"""HTTP 小工具：给面板脚本用的那份 urllib 封装。**只准 import 标准库。**

为什么单独一个文件
------------------
`lamp.py` / `screenoff.py` / `tint.py` / `act.py` 原来各有一份
"build_opener(ProxyHandler({})) + try/except HTTPError"——四份长得一样，
但**坑只需要踩一次就该全仓库免疫**：

    开发机的 `http_proxy` 可能指向某个 Electron 宿主的内部代理，发往 127.0.0.1 和
    内网 IP 的请求被它转出去会得到 502，症状和"目标服务挂了"一模一样。
    2026-10-22 因此误判过一次 HA 宕机（白重启两次）。

所以"绕开代理"这件事只写在这里，别的脚本 import 它。

为什么不放 `panel/core/`
------------------------
`import panel.core.X` 会先执行 `panel/__init__.py`，那里把 build /
geometry / 全部场景拉起来。这些脚本是 Companion 每秒/每键触发的，
不该背整个框架，也不该因为某个场景的语法错误连采集一起挂
（`scripts/macstat` 加载 spark 时就是按文件路径绕开包导入的，同一个理由）。
所以放 `scripts/`，按文件路径加载。

**约束**：本文件只 import 标准库；任何面板脚本都能安全加载它。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

#: 进程级共享。原来 tint.py 每次请求都 build 一个 opener——它每 5 秒跑
#: 一轮、一轮读 5 个变量，等于每 5 秒白建 5 个。opener 本身无状态，共享安全。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(url: str, data=None, timeout: float = 4.0,
            limit: int = 0, headers=None) -> tuple:
    """发一个请求，返回 `(状态码, 正文)`。**异常不外抛**，连不上给 `(0, 原因)`。

    `data` 不是 None 就是 POST，body 会被 `json.dumps`（调用方给 Python
    对象，别自己序列化——写变量那条口要求"裸值且是合法 JSON"，见 post_var）。
    `limit` > 0 时只读前 N 字节（screenoff 只看模式值，读 200 字节就够）。
    """
    body = None
    hdrs = dict(headers or {})
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read(limit) if limit else resp.read()
            return resp.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read(limit) if limit else e.read()
        return e.code, raw.decode("utf-8", "replace")
    except Exception as e:                                    # noqa: BLE001
        return 0, "%s: %s" % (type(e).__name__, e)


def get(url: str, timeout: float = 3.0, limit: int = 0) -> tuple:
    return request(url, timeout=timeout, limit=limit)


def post_var(base: str, name: str, value) -> int:
    """写一个 Companion 自定义变量，返回状态码（失败 0）。

    **必须 POST 裸值，而且得是合法的 JSON**。三条都是实测出来的
    （2026-11-29，docs/框架-面板即代码.md §5.18）：

        `GET ?value=x`        只读回显当前值，HTTP 200，一个字不写
        `-d '{"value": x}'`   存成一个**对象**，屏上显示 `[object Object]`
        `-d 'col'`            **400 Bad Request**——`col` 不是合法 JSON
        `-d '"col"'`          ✅ 存成字符串 "col"

    字符串值一定要走 `json.dumps`（`request` 已经做了），数字值本来就合法。
    这条坑的表现特别安静：灯进了配色档，屏上还写着「亮度档」。
    """
    code, _ = request(base + "/api/custom-variable/%s/value" % name,
                      data=value, timeout=2.0)
    return code
