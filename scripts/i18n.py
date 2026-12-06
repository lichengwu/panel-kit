"""脚本侧 i18n：读 panel/i18n/<lang>.json，和面板构建期同一份 catalog。

为什么脚本也要翻译
------------------
屏上文案有两个来源：构建期烤进去的（spec 工厂，core/i18n.py 管），
和运行期脚本输出的（bambu 状态词、act 回执、CGI 判词）。后者每秒
刷新，不能靠重建——所以脚本自己查同一份 catalog。

**单一 catalog 是唯一真相**：不另立词表。脚本按文件路径加载本模块
（同 n4http.py 模式），不背 panel 框架。

用法：
    from i18n import t          # 同目录
    t("打印中")                  # lang=en 时 → "Printing"，缺键回落中文
"""
from __future__ import annotations

import json
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
_lang = None
_table = None


def _resolve():
    global _lang, _table
    lang = os.environ.get("PANEL_KIT_LANG")
    if not lang:
        cfg = os.environ.get("PANEL_KIT_CONFIG") or os.path.expanduser("~/.panel-kit")
        try:
            with open(os.path.join(cfg, "site.json"), encoding="utf-8") as f:
                lang = (json.load(f) or {}).get("lang", "zh")
        except (OSError, ValueError):
            lang = "zh"
    if lang != _lang:
        _lang = lang
        _table = {}
        if lang and lang != "zh":
            try:
                with open(os.path.join(_ROOT, "panel", "i18n", lang + ".json"),
                          encoding="utf-8") as f:
                    _table = json.load(f) or {}
            except (OSError, ValueError):
                pass


def t(text):
    """翻译一个词/短语。缺键回落原文，永不崩。"""
    if not isinstance(text, str):
        return text
    _resolve()
    return _table.get(text, text)
