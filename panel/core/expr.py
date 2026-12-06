"""Expression builders: all on-screen text goes through here.

Why a separate layer
--------------------
Companion expressions are JS-style strings; hand-writing them is error-prone
and errors are silent — the screen just loses a chunk of text. This repo fixed
the same class of bug three times:

* jsonpath($(custom:x), $.a) — unquoted path, whole expression dead
* jsonpath($(custom:x), "$.status") — missing $.data prefix, always empty
* 'a' + b + 'c' — + on numbers becomes addition; must use concat()

All three: "runs, no error, wrong display". So common shapes are wrapped in
functions that make the wrong shape unwritable; for special cases use raw()
and leave a trace in one place.

Verified built-in functions (from this repo's live config, not copied docs):
concat / jsonpath / join / round / floor / ceil / abs / toFixed / parseFloat.

Companion variable syntax: $(custom:name) / $(internal:name).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Union


def _quote(text: str) -> str:
    """Wrap as an expression string literal.

    Single quote is Companion's literal delimiter; embedded quotes must be
    escaped or the whole expression misparses (cell goes blank, no error).

    i18n: the single outlet for all literals; translated here at build time.
    """
    from .i18n import t as _t
    text = _t(text)
    if "\n" in text:
        # Newlines must be escape sequences; raw newline truncates into two statements.
        text = text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
    else:
        text = text.replace("\\", "\\\\").replace("'", "\\'")
    return "'%s'" % text


class Expr(str):
    """Expression source code. Subclass of str so it embeds in f-strings."""

    def __add__(self, other):  # prevent misuse of + for concatenation
        raise TypeError(
            "Expressions cannot use + (numbers add, strings become literal concat). "
            "Use E.cat(...) instead."
        )

    __radd__ = __add__


def var(name: str) -> Expr:
    """Reference a variable. var("ui_scene") -> $(custom:ui_scene).

    Prefixed names (internal:/config:) pass through for built-in vars.
    """
    if "$(" in name:
        raise ValueError(f"{name!r} already looks like a full reference, do not wrap $( ) again")
    if ":" not in name:
        name = "custom:" + name
    return Expr("$(%s)" % name)


def internal(name: str) -> Expr:
    """Built-in variable, e.g. page_number / this:page."""
    return Expr("$(internal:%s)" % name)


def s(text: str) -> Expr:
    """String literal. Use for plain on-screen text; adds quotes."""
    return Expr(_quote(text))


def n(value: Union[int, float]) -> Expr:
    """Numeric literal. Integers without decimal point — some comparisons are sensitive to 3.0 !== 3."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return Expr(str(value))


def cat(*parts) -> Expr:
    """String concatenation. Numbers join via JS implicit conversion.

    The ONLY concatenation allowed in this framework. Using + adds two
    numbers, or yields NaN when mixing string and number.
    """
    if not parts:
        return Expr("''")
    if len(parts) == 1:
        return _as(parts[0])
    return Expr("concat(%s)" % ", ".join(_src(p) for p in parts))


def lines(*parts) -> Expr:
    """按行拼接，等价于用 `\\n` 连接的 cat。三行格子的标准写法。"""
    out = []
    for i, p in enumerate(parts):
        if i:
            out.append(s("\n"))
        out.append(p)
    return cat(*out)


def jsonpath(source, path: str) -> Expr:
    """Extract a JSON field.

    path must carry the $. prefix — the bug fixed twice. Enforced here.
    """
    if not path.startswith("$.") and path != "$":
        raise ValueError(f"jsonpath 路径要以 $ 开头，收到 {path!r}")
    if '"' in path:
        raise ValueError(f"jsonpath 路径里不能有双引号，收到 {path!r}")
    return Expr('jsonpath(%s, "%s")' % (_src(source), path))


def join(source, sep: str = "") -> Expr:
    """把 JSON 字符串结果收敛成纯字符串。`join(x, '')` 是本仓库的惯用法。"""
    return Expr("join(%s, %s)" % (_src(source), _quote(sep)))


def round_(source) -> Expr:
    return Expr("round(%s)" % _src(source))


def floor(source) -> Expr:
    return Expr("floor(%s)" % _src(source))


def ceil(source) -> Expr:
    return Expr("ceil(%s)" % _src(source))


def fixed(value, digits: int = 0) -> Expr:
    """保留小数位。注意这是**方法调用**，不是函数：`(x).toFixed(1)`。"""
    return Expr("(%s).toFixed(%d)" % (_src(value), digits))


def fallback(value, default) -> Expr:
    """值为空时用默认值。等价 `value || default`。

    更复杂的条件分支（三元）本框架不提供——表达式里三元运算符的可读性
    极差，真要分支就在 Python 侧生成不同的控件，而不是让一个控件在运行时猜。
    """
    return Expr("%s || %s" % (_src(value), _src(default)))


def raw(code: str) -> Expr:
    """Escape hatch: write raw expression source.

    i18n: Chinese string literals in the source are replaced with catalog
    entries at build time — expressions evaluate at runtime, but literals
    are baked at build time and can be translated.
    """
    from .i18n import t as _t, lang as _lang
    if _lang() != "zh":
        import re
        def _sub(m):
            inner = m.group(1)
            tr = _t(inner)
            return "'" + tr.replace("'", "\\'") + "'" if tr != inner else m.group(0)
        code = re.sub(r"'([^']*[一-鿿][^']*)'", _sub, code)
    """逃生口：直接写表达式源码。

    用了它就意味着绕过上面所有检查，请在调用处写清为什么必须这么写。
    """
    return Expr(code)


# --- 内部 ---------------------------------------------------------------

def _src(value) -> str:
    """把一个 Python 值变成表达式源码片段。"""
    if isinstance(value, Expr):
        return str(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(n(value))
    if isinstance(value, str):
        # 裸字符串默认当字面量。要引用变量请用 var()。
        if "$(" in value:
            raise ValueError(
                f"字符串 {value!r} 里含 $( ，看起来想引用变量。"
                "请显式用 E.var(名字)，避免被当成字面量上屏。"
            )
        return _quote(value)
    raise TypeError(f"不认识的表达式成分：{value!r}（{type(value).__name__}）")


def _as(value) -> Expr:
    return value if isinstance(value, Expr) else Expr(_src(value))


@dataclass(frozen=True)
class Bound:
    """一段文字 + 它是不是表达式。

    Companion 的每个图层属性都是 `{isExpression, value}` 这个形状，
    `Bound` 就是它的 Python 侧代表，避免到处手搓这个 dict。
    """

    value: object
    is_expression: bool = False

    def to_companion(self) -> dict:
        return {"isExpression": self.is_expression, "value": self.value}


def text(value) -> Bound:
    """上屏文字：字符串默认当字面量，Expr 当表达式。"""
    if isinstance(value, Expr):
        return Bound(str(value), True)
    return Bound(str(value), False)


def num(value) -> Bound:
    """数值属性（尺寸、颜色、字重）：Expr 求值，其余直接给数。"""
    if isinstance(value, Expr):
        return Bound(str(value), True)
    return Bound(value, False)


def t(text: str) -> str:
    """Translate a template string (translate before build-time substitution)."""
    from .i18n import t as _t
    return _t(text)
