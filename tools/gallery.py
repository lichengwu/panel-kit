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
    """Evaluate a Companion expression against demo data.

    A real recursive-descent evaluator, not regex patches: nested ternaries,
    ||/&&, comparisons and concat/join/jsonpath all reduce to a display string,
    so gallery cells show readings instead of raw expression text.
    """
    if not isinstance(expr, str):
        return expr
    e = expr.strip()

    def var_sub(m):
        name = m.group(1).split(":")[-1]
        v = data.get(name, "")
        if not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False)
        # always a single-quoted string literal: JSON payloads stay intact for
        # jsonpath() to parse, and the tokenizer only needs one quote style
        return "'" + v.replace("'", "\\'") + "'"

    e = re.sub(r"\$\(([^)]+)\)", var_sub, e)

    toks = []
    i = 0
    while i < len(e):
        c = e[i]
        if c.isspace():
            i += 1
            continue
        if c == "'":
            j = e.index("'", i + 1)
            toks.append(("str", e[i + 1:j]))
            i = j + 1
            continue
        if c == '"':
            j = e.index('"', i + 1)
            toks.append(("str", e[i + 1:j]))
            i = j + 1
            continue
        if c in "()?:,":
            toks.append((c, c))
            i += 1
            continue
        m = re.match(r"==|!=|>=|<=|&&|\|\||[><+\-*/]", e[i:])
        if m:
            toks.append((m.group(0), m.group(0)))
            i += len(m.group(0))
            continue
        m = re.match(r"\d+(?:\.\d+)?", e[i:])
        if m:
            toks.append(("num", float(m.group(0))))
            i += len(m.group(0))
            continue
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", e[i:])
        if m:
            toks.append(("id", m.group(0)))
            i += len(m.group(0))
            continue
        raise ValueError(f"bad char {c!r}")
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else (None, None)

    def take():
        nonlocal pos
        t = toks[pos]
        pos += 1
        return t

    def truthy(v):
        if isinstance(v, str):
            return v != ""
        return bool(v)

    def as_str(v):
        if isinstance(v, str):
            return v
        if isinstance(v, float) and v == int(v):
            return str(int(v))
        return str(v)

    def call(name, args):
        if name == "jsonpath":
            try:
                cur = json.loads(args[0]) if isinstance(args[0], str) else args[0]
                for p in str(args[1]).lstrip("$.").split("."):
                    cur = cur.get(p) if isinstance(cur, dict) else None
                return "" if cur is None else cur
            except Exception:
                return ""
        if name == "join":
            v = args[0]
            sep = args[1] if len(args) > 1 else ""
            if isinstance(v, list):
                return sep.join(as_str(x) for x in v)
            return as_str(v)
        if name == "concat":
            return "".join(as_str(a) for a in args)
        raise ValueError(f"unknown fn {name}")

    def primary():
        t, v = take()
        if t in ("num", "str"):
            return v
        if t == "(":
            val = ternary()
            take()
            return val
        if t == "id":
            if v in ("true", "false"):
                return v == "true"
            if v == "null":
                return ""
            if peek()[0] == "(":
                take()
                args = []
                if peek()[0] != ")":
                    args.append(ternary())
                    while peek()[0] == ",":
                        take()
                        args.append(ternary())
                take()
                return call(v, args)
            return v
        raise ValueError(f"unexpected {(t,)!r}")

    def unary():
        if peek()[0] in ("!", "-"):
            op = take()[0]
            v = unary()
            if op == "!":
                return not truthy(v)
            return -float(v or 0)
        return primary()

    def mul():
        v = unary()
        while peek()[0] in ("*", "/"):
            op = take()[0]
            r = unary()
            if op == "*":
                v = float(v or 0) * float(r or 0)
            else:
                v = float(v or 0) / float(r or 1)
        return v

    def add():
        v = mul()
        while peek()[0] in ("+", "-"):
            op = take()[0]
            r = mul()
            if op == "+":
                v = float(v or 0) + float(r or 0)
            else:
                v = float(v or 0) - float(r or 0)
        return v

    def cmp():
        v = add()
        if peek()[0] in ("==", "!=", ">=", "<=", ">", "<"):
            op = take()[0]
            r = add()
            if op in ("==", "!="):
                ok = as_str(v) == as_str(r)
                return ok if op == "==" else not ok
            try:
                lf = float(v or 0)
                rf = float(r or 0)
            except (TypeError, ValueError):
                # non-numeric operand: ordering is false (NaN semantics),
                # e.g. a '—' placeholder compared against a threshold
                return False
            return {">=": lf >= rf, "<=": lf <= rf, ">": lf > rf, "<": lf < rf}[op]
        return v

    def and_():
        v = cmp()
        while peek()[0] == "&&":
            take()
            v = truthy(v) and truthy(cmp())
        return v

    def or_():
        v = and_()
        while peek()[0] == "||":
            take()
            r = and_()
            v = v if truthy(v) else r
        return v

    def ternary():
        v = or_()
        if peek()[0] == "?":
            take()
            a = ternary()
            take()
            b = ternary()
            return a if truthy(v) else b
        return v

    try:
        return as_str(ternary())
    except Exception:
        return expr.strip("'")


def main():
    assemble = importlib.import_module("panel.core.build").assemble
    SCENES = importlib.import_module("panel.scenes").SCENES
    render_html = importlib.import_module("panel.preview").render_html
    data = json.load(open(os.path.join(ROOT, "demo-status.json"), encoding="utf-8"))
    # demo 数据包成 *_raw 变量形状；标量（net_status / ui_bri_* 等）原样进 varmap
    varmap = {}
    for k, v in data.items():
        if isinstance(v, dict):
            varmap[k + "_raw"] = json.dumps(v, ensure_ascii=False)
        else:
            varmap[k] = v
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
    # Thumbnails: box-average downscale, re-encoded with the standard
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
