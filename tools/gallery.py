#!/usr/bin/env python3
"""画廊生成器：用 demo 数据把每页渲染成真实读数的 PNG。

preview 只显示 ⟨表达式⟩ 占位（看排版），画廊要"看起来像真机"——
这里做一个够用的表达式求值器（jsonpath/join/concat/三元/||），
把 demo-status.json 的值喂进去，再走 preview 的 HTML 渲染 + CDP 截图。

只支持 demo 数据里有的字段；求值不了的回退占位。不接真机、不写库。
"""
import importlib
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _eval(expr, data):
    """够用的表达式求值：覆盖 demo 数据用到的形状。"""
    if not isinstance(expr, str):
        return expr
    e = expr.strip()
    # $(custom:x) → 变量值
    def var_sub(m):
        name = m.group(1).split(":")[-1]
        v = data.get(name, "")
        return json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else "'" + v + "'"
    e = re.sub(r"\$\(([^)]+)\)", var_sub, e)
    # jsonpath('json', "$.k") → 值
    def jp(m):
        try:
            raw = m.group(1).strip().strip("'")
            obj = json.loads(raw)
            path = m.group(2).lstrip("$.").split(".")
            cur = obj
            for p in path:
                cur = cur.get(p) if isinstance(cur, dict) else None
            if cur is None:
                return "''"
            return json.dumps(cur, ensure_ascii=False) if not isinstance(cur, str) else "'" + cur + "'"
        except Exception:
            return "''"
    e = re.sub(r"jsonpath\((.+?),\s*\"(\$\.[^\"]+)\"\)", jp, e)
    # join(x, '') → x
    e = re.sub(r"join\((.+?),\s*''\)", r"\1", e)
    # concat(a,b,...) → 拼
    def cat(m):
        parts = [p.strip().strip("'") for p in m.group(1).split(",")]
        return "'" + "".join(parts) + "'"
    e = re.sub(r"concat\(([^()]*(?:\([^()]*\)[^()]*)*)\)", cat, e)
    # x || 'default'：x 非空取 x，空取 default
    e = re.sub(r"''\s*\|\|\s*('[^']*')", r"\1", e)
    e = re.sub(r"'([^']*)'\s*\|\|\s*'[^']*'", lambda m: "'" + m.group(1) + "'" if m.group(1) else "''", e)
    e = re.sub(r"(\d+(?:\.\d+)?)\s*\|\|\s*'[^']*'", r"\1", e)
    # 三元 cond ? a : b（cond 是 'v' == 'x' 或数字比较）
    def tern(m):
        cond, a, b = m.group(1), m.group(2), m.group(3)
        try:
            cm = re.match(r"'([^']*)'\s*(==|!=|>=|<=|>|<)\s*'?([^']*)'?", cond.strip())
            if cm:
                l, op, r = cm.groups()
                ok = {"==": l == r, "!=": l != r, ">=": float(l or 0) >= float(r or 0),
                      "<=": float(l or 0) <= float(r or 0), ">": float(l or 0) > float(r or 0),
                      "<": float(l or 0) < float(r or 0)}[op]
                return a if ok else b
        except Exception:
            pass
        return a
    e = re.sub(r"\(([^()]+)\)\s*\?\s*('[^']*')\s*:\s*('[^']*')", tern, e)
    e = e.replace("null", "").strip()
    return e.strip("'")


def main():
    assemble = importlib.import_module("panel.core.build").assemble
    SCENES = importlib.import_module("panel.scenes").SCENES
    render_html = importlib.import_module("panel.preview").render_html
    data = json.load(open(os.path.join(ROOT, "demo-status.json"), encoding="utf-8"))
    # demo 数据包成 *_raw 变量形状
    varmap = {k + "_raw": json.dumps(v, ensure_ascii=False) for k, v in data.items()}
    p = assemble(SCENES)
    # 把控件里的表达式求值成静态文本
    for cid, c in p.controls.items():
        def walk(o):
            if isinstance(o, dict):
                if o.get("isExpression") and "value" in o:
                    try:
                        val = _eval(o["value"], varmap)
                        o["isExpression"] = False
                        o["value"] = str(val)
                    except Exception:
                        pass
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        # 直接改 Style 内部图层（_layers 是 list[dict]，text 属性在其中）
        for l in c.style._layers:
            txt = l.get("text")
            if isinstance(txt, dict) and txt.get("isExpression"):
                try:
                    val = _eval(txt["value"], varmap)
                    txt["isExpression"] = False
                    txt["value"] = str(val)
                except Exception:
                    pass
    # 逐页渲染 + 截图（一页一张，README 横排缩略图点开看大图）
    Panel = importlib.import_module("panel.core.build").Panel
    gal = os.path.join(ROOT, "docs", "gallery")
    os.makedirs(gal, exist_ok=True)
    env = dict(os.environ, CDP_SIZE="860x760")
    for screen in p.screens:
        one = Panel(book=p.book, theme=p.theme, device=p.device, status=p.status)
        one.screens = [screen]
        one.controls = {cid: c for cid, c in p.controls.items()
                        if cid in {v for v in screen.slots.values()}}
        html = render_html(one)
        name = screen.name.lower()
        tmp = "/tmp/pk-gal-%s.html" % name
        open(tmp, "w", encoding="utf-8").write(html)
        out = os.path.join(gal, name + ".png")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "cdp.py"),
                            "file://" + tmp, out],
                           capture_output=True, text=True, env=env)
        ok = os.path.exists(out)
        print(("✓" if ok else "✗"), name, (r.stderr[-120:] if not ok else ""))
    # Thumbnails: nearest-neighbour downscale, re-encoded with the standard
    # library only. sips was dropped because it wrote an EXIF block into every
    # file; repo images should carry no metadata.
    import importlib.util as _il
    from importlib.machinery import SourceFileLoader as _SFL
    _ldr = _SFL("pk_thumb", os.path.join(ROOT, "tools", "thumb.py"))
    _spec = _il.spec_from_loader("pk_thumb", _ldr)
    assert _spec is not None
    _m = _il.module_from_spec(_spec)
    _ldr.exec_module(_m)
    for f in sorted(os.listdir(gal)):
        if f.endswith(".png") and not f.startswith("thumb-"):
            _m.make_thumb(os.path.join(gal, f), os.path.join(gal, "thumb-" + f), height=300)
    print("缩略图完成")


if __name__ == "__main__":
    main()
