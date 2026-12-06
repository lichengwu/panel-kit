#!/usr/bin/env python3
"""最小 CDP 客户端：用无头 Chrome 打开一个页面、执行 JS、截图。

为什么不用 playwright / puppeteer：这台机器上两个都没装，而 `pip install`
要走网。CDP 的协议本身只是「WebSocket 上一问一答的 JSON」，标准库够用。

用法：
    python3 tools/cdp.py <url> <out.png> [js...]

`js` 会在页面加载完（networkidle 之后 + 1.5 秒）执行，用来关弹窗、点按钮。

窗口默认 1500×1000，**截图只截视口、不截整页**（实测 `Page.captureScreenshot`
没有把 `captureBeyondViewport` 打开，2226px 宽的页面出来只有 1500px）。
要整页就用环境变量改窗口：

    CDP_SIZE=2300x900 python3 tools/cdp.py ...

窗口高度会被系统夹住（2700x1100 进去、2700x900 出来），所以比 900 还高的
页面得用整页模式：

    CDP_FULL=1 python3 tools/cdp.py ...      # 按 scrollWidth/Height 截全
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
import urllib.request

_CHROME_CANDIDATES = (
    os.path.expanduser("~/Library/Caches/ms-playwright/chromium-1248/") +
    "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/"
    "Google Chrome for Testing",
    # playwright 的浏览器会被 mac-clean --playwright 清掉（2026-12-05 实测）。
    # 系统装的 Chrome 一样能跑 CDP，回退到它，别为一个截图工具重下几百 MB。
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
CHROME = next((p for p in _CHROME_CANDIDATES if os.path.exists(p)),
              _CHROME_CANDIDATES[0])
PORT = 9333


class WS:
    """只实现「发一条文本帧、读一条文本帧」的 WebSocket 客户端。

    CDP 的每条命令都能用 id 对上响应，但同一个 id 之前会先来一堆事件通知，
    所以这里按 id 收，收到别的就丢掉。
    """

    def __init__(self, url: str) -> None:
        rest = url.split("://", 1)[1]
        hostport, path = rest.split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=20)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key))
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        if b"101" not in buf.split(b"\r\n")[0]:
            raise RuntimeError("WebSocket 握手失败：%r" % buf[:120])

    def send(self, obj: dict) -> None:
        payload = json.dumps(obj).encode()
        head = bytearray([0x81])
        n = len(payload)
        if n < 126:
            head.append(0x80 | n)
        elif n < (1 << 16):
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _read(self, n: int) -> bytes:
        out = b""
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise RuntimeError("连接断了")
            out += chunk
        return out

    def recv(self) -> dict:
        while True:
            b1, b2 = self._read(2)
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            data = self._read(ln)
            if b1 & 0x0F == 0x1:
                return json.loads(data.decode())


def call(ws: WS, seq: list, method: str, **params):
    seq[0] += 1
    mid = seq[0]
    ws.send({"id": mid, "method": method, "params": params})
    while True:
        msg = ws.recv()
        if msg.get("id") == mid:
            if "error" in msg:
                raise RuntimeError("%s 失败：%s" % (method, msg["error"]))
            return msg.get("result") or {}


def main(argv: list) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    url, out = argv[1], argv[2]
    scripts = argv[3:]

    profile = "/tmp/cdpprof"
    os.makedirs(profile, exist_ok=True)
    # 视口 = 窗口（headless 下没有浏览器边框），所以这一个参数同时决定
    # 排版宽度和截图上限。
    size = os.environ.get("CDP_SIZE", "1500x1000")
    # Chrome 只认 `--window-size=2280,940`（逗号）。写 `x` 不会报错，会被
    # 静默忽略然后退回 800×600 —— 截出来一张 756×356 的图，查半天。
    size = size.replace("x", ",")
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu",
         "--hide-scrollbars", "--remote-debugging-port=%d" % PORT,
         "--user-data-dir=%s" % profile, "--window-size=%s" % size,
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    try:
        target = None
        for _ in range(60):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % PORT,
                                            timeout=1) as r:
                    items = json.load(r)
                pages = [i for i in items if i.get("type") == "page"]
                if pages:
                    target = pages[0]
                    break
            except Exception:
                pass
            time.sleep(0.25)
        if not target:
            raise RuntimeError("Chrome 没起来")

        ws = WS(target["webSocketDebuggerUrl"])
        seq = [0]
        call(ws, seq, "Page.enable")
        call(ws, seq, "Runtime.enable")
        # CDP_DPR=2：按 2 倍像素密度截。为什么要它：面板的键是 canvas 画的
        # （虚拟 N4 每格 88 CSS px），1 倍截出来再放大就是糊的，而判配色要
        # 看清边缘那道 3px 短条的色相。窗口尺寸不变，只把像素翻倍。
        dpr = float(os.environ.get("CDP_DPR", "1") or 1)
        if dpr != 1:
            call(ws, seq, "Emulation.setDeviceMetricsOverride",
                 width=int(size.split(",")[0]), height=int(size.split(",")[1]),
                 deviceScaleFactor=dpr, mobile=False)
        call(ws, seq, "Page.navigate", url=url)
        time.sleep(3.0)

        for js in scripts:
            res = call(ws, seq, "Runtime.evaluate",
                       expression=js, awaitPromise=True, returnByValue=True)
            if res.get("exceptionDetails"):
                print("JS 出错：%s" % json.dumps(res["exceptionDetails"], ensure_ascii=False)[:300])
            else:
                val = (res.get("result") or {}).get("value")
                if val is not None:
                    print("JS →", json.dumps(val, ensure_ascii=False)[:600])
            time.sleep(0.6)

        time.sleep(0.8)
        if os.environ.get("CDP_FULL"):
            # 整页截图。为什么需要它：headless 的窗口高度会被系统夹住
            # （2700x1100 进去、2700x900 出来），比这更高的页面直接截半截。
            # `captureBeyondViewport` 让 clip 超出视口也能画。
            size_js = ("[document.documentElement.scrollWidth,"
                       " document.documentElement.scrollHeight]")
            res = call(ws, seq, "Runtime.evaluate", expression=size_js,
                       returnByValue=True)
            w, h = (res.get("result") or {}).get("value") or (0, 0)
            shot = call(ws, seq, "Page.captureScreenshot", format="png",
                        captureBeyondViewport=True,
                        clip={"x": 0, "y": 0, "width": w, "height": h,
                              "scale": 1})
        else:
            shot = call(ws, seq, "Page.captureScreenshot", format="png")
        open(out, "wb").write(base64.b64decode(shot["data"]))
        print("已保存", out)
        return 0
    finally:
        proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
