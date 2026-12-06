"""i18n —— screen text catalog. Build-time lookup, zero runtime cost.

Why build-time, not runtime
---------------------------
Panel text is rendered into Companion control layers at `panel apply`
time. There is no runtime string table on the device — the LCD just
shows whatever bytes were baked in. So translation happens **here**,
when the panel is assembled: `t("打印中")` returns the catalog entry
for the active language, and that string is what gets baked.

Switching language = set `lang` in ~/.panel-kit/site.json (or
PANEL_KIT_LANG env) and re-apply. Same mechanism as switching themes.

Catalog format
--------------
`panel/i18n/<lang>.json`: flat `{"中文原文": "translation"}`.
Chinese is the source language (keys ARE the Chinese text), so:
  - zh (default): identity, no file needed
  - en: panel/i18n/en.json
  - missing key: fall back to the Chinese source, never crash

Why keys are the source text, not abstract ids
----------------------------------------------
254 screen strings across 7 scenes. Abstract ids (`scene.bambu.state`)
would require renaming every call site AND maintaining a mapping —
double the work, and the Chinese source is already unique enough.
gettext uses msgid-as-source for the same reason.

Width warning
-------------
English is longer than Chinese. The validator (W1) measures baked
text, so `panel build` with lang=en will flag strings that overflow
their cell. That's the intended workflow: translate, build, fix the
overflow warnings, apply.
"""
from __future__ import annotations

import json
import os

#: panel/core/i18n.py -> panel/i18n/ (sibling dir one level up)
_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CATALOGS = os.path.join(_HERE, "i18n")

_lang = None
_table = None


def _active_lang() -> str:
    global _lang
    if _lang is None:
        _lang = os.environ.get("PANEL_KIT_LANG") or ""
        if not _lang:
            try:
                from . import site
                _lang = site.get("lang", "zh") or "zh"
            except Exception:
                _lang = "zh"
    return _lang


_loaded_for = None


def _load() -> dict:
    global _table, _loaded_for
    lang = _active_lang()
    if _table is None or _loaded_for != lang:
        _loaded_for = lang
        _table = {}
        if lang and lang != "zh":
            p = os.path.join(_CATALOGS, lang + ".json")
            try:
                with open(p, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    _table = {k: v for k, v in data.items()
                              if isinstance(v, str)}
            except (OSError, ValueError):
                pass
    return _table


def t(text: str) -> str:
    """Translate one screen string. Missing key → source text."""
    if not isinstance(text, str):
        return text
    return _load().get(text, text)


def set_lang(lang: str) -> None:
    """Test / CLI hook: force a language and reload the catalog.

    Pass None/"" to clear the override and fall back to env/site.
    """
    global _lang, _table, _loaded_for
    _lang = lang or None
    _table = None
    _loaded_for = None


def lang() -> str:
    return _active_lang()
