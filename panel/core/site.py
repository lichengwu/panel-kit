"""site — environment bindings: IPs / hostnames / SSH targets / device ports.

Why a separate layer
--------------------
An open-source repo must NEVER contain real LAN addresses. The router,
NAS, PVE and printers a scene talks to differ per household — they are
*deployment config*, not code. Code only knows keys like
`site.get("router.host")`; real values live outside the repo in
`~/.panel-kit/site.json` (mode 600, gitignored).

Loading rules (same pattern as scripts/bambu printers.json)
-----------------------------------------------------------
* Override chain: `PANEL_KIT_CONFIG` env > `~/.panel-kit/`.
  Tests point the former at a temp dir.
* Missing file / bad JSON / missing section: NEVER crash.
  `get(key, default)` returns the default; scenes show "not configured".
  A user without PVE or a Bambu printer sees "not configured", not an error.
* `require(key)` is for actions that truly cannot proceed: raises SiteError,
  caller turns it into a human-readable receipt (same contract as act.py emit).

**Stdlib only** — scripts/ load this by file path without the panel package
(same constraint as n4http.py).
"""
from __future__ import annotations

import json
import os

#: Config dir. Dot-dir is the pattern git/ssh/docker proved: visible, backupable.
CONFIG_DIR = os.environ.get("PANEL_KIT_CONFIG") or os.path.expanduser(
    "~/.panel-kit")
SITE_FILE = os.path.join(CONFIG_DIR, "site.json")

#: Runtime cache (machine-written, disposable) is separate from config
#: (human-written, must be backed up).
CACHE_DIR = os.environ.get("PANEL_KIT_CACHE") or os.path.expanduser(
    "~/.cache/panel-kit")


class SiteError(KeyError):
    """A required config section is missing. Caller translates to plain words."""


_cache = None


def _load() -> dict:
    global _cache
    if _cache is None:
        try:
            with open(SITE_FILE, encoding="utf-8") as f:
                data = json.load(f)
            _cache = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _cache = {}
    return _cache


def reload() -> None:
    """Test hook: drop cache and re-read."""
    global _cache
    _cache = None


def get(key: str, default=None):
    """Dotted-path lookup: `get("router.host")`. Missing -> default, no crash."""
    cur = _load()
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def require(key: str):
    v = get(key)
    if v is None or v == "":
        raise SiteError(
            "site.json missing %s (template: site.example.json, place at %s)"
            % (key, SITE_FILE))
    return v


def configured(key: str) -> bool:
    """Is this section configured? Scenes use it to show 'not configured'."""
    return get(key) is not None


def cache_path(*parts: str) -> str:
    """Cache file path (creates dir)."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    return os.path.join(CACHE_DIR, *parts)


def set_value(key: str, value) -> None:
    """Write one top-level key back to site.json (keeps the rest).

    Used by `panel apply --lang`: language is a deployment preference and
    lives in the same config as topology.
    """
    global _cache
    data = dict(_load())
    data[key] = value
    os.makedirs(os.path.dirname(SITE_FILE), exist_ok=True)
    with open(SITE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    try:
        os.chmod(SITE_FILE, 0o600)
    except OSError:
        pass
    _cache = data
