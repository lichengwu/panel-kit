#!/usr/bin/env python3
"""Export Companion's SQLite state into a redacted, commit-safe snapshot.

Why this exists
---------------
`db.sqlite` cannot go into git. The `instances` table stores connection
credentials verbatim -- the Home Assistant long-lived token sits in it in
plaintext, and `api_keys` holds the REST API key material. The rest of the
database (pages, controls, custom variables) is the part actually worth
versioning: it is the panel definition, and losing it means rebuilding 54
buttons by hand.

So this script dumps the structural tables and rewrites every secret-looking
leaf to `__REDACTED__`. The result is enough to rebuild the panel and to see
what each variable/expression is, without any usable credential.

Usage
-----
    python3 export-config.py                 # -> ../export/
    python3 export-config.py --db /path/db.sqlite --out /path/out

Notes
-----
* Reads a copy, never the live file, so Companion can keep running.
* `api_keys` is skipped entirely rather than redacted -- even its shape
  (algorithm, salt) is not worth publishing.
* Anything under a key matching SECRET_KEY is redacted regardless of value
  length, so a short password does not slip through.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime

DEFAULT_DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "export")

# Tables worth keeping. api_keys / cloud / *_collections are noise or secrets.
TABLES = ["main", "pages", "controls", "custom_variables", "instances", "surfaces"]
SKIP_TABLES = {"api_keys", "cloud"}

SECRET_KEY = re.compile(
    r"(pass(word|wd)?|secret|token|api[_-]?key|apikey|bearer|authorization|"
    r"credential|private[_-]?key|access[_-]?key|refresh[_-]?token)",
    re.I,
)
# A long opaque blob is treated as a secret even when its key looks innocent.
BLOB = re.compile(r"\b[A-Za-z0-9_\-\.]{40,}\b")

REDACTED = "__REDACTED__"


def redact(node, parent_key: str = ""):
    """Recursively blank out secrets, keeping structure."""
    if isinstance(node, dict):
        return {k: redact(v, k) for k, v in node.items()}
    if isinstance(node, list):
        return [redact(v, parent_key) for v in node]
    if isinstance(node, str):
        if SECRET_KEY.search(parent_key):
            return REDACTED
        # Don't mangle long human text; only scrub standalone blob-shaped tokens.
        if len(node) >= 40 and BLOB.fullmatch(node):
            return REDACTED
        return node
    return node


def load_json(raw):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"error: database not found: {args.db}", file=sys.stderr)
        return 1

    os.makedirs(args.out, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="ck-export-")
    # Copy first: sqlite3 over a live WAL database can read a torn page.
    snap = os.path.join(tmpdir, "db.sqlite")
    shutil.copy2(args.db, snap)

    con = sqlite3.connect(snap)
    con.row_factory = sqlite3.Row

    present = {
        r[0] for r in con.execute("select name from sqlite_master where type='table'")
    }
    stats = {}

    for table in TABLES:
        if table not in present:
            continue
        rows = {}
        for row in con.execute(f"select * from {table}"):
            d = dict(row)
            key = d.get("id") or d.get("name") or f"row{len(rows)}"
            for col in ("value", "data", "config", "json"):
                if col in d:
                    d[col] = redact(load_json(d[col]))
            rows[key] = d
        path = os.path.join(args.out, f"{table}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=2, ensure_ascii=False, sort_keys=True)
        stats[table] = len(rows)

    con.close()
    shutil.rmtree(tmpdir, ignore_errors=True)

    manifest = {
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": "Companion v5.1 db.sqlite (structural snapshot, secrets redacted)",
        "tables": stats,
        "excluded_tables": sorted(SKIP_TABLES),
        "redaction": {
            "rule": "leaf values under secret-looking keys -> __REDACTED__",
            "pattern": SECRET_KEY.pattern,
            "note": "api_keys dropped entirely; modules/ and surfaces/ binaries never exported",
        },
    }
    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    for t, n in sorted(stats.items()):
        print(f"  {t:22s} {n:5d} rows")
    print(f"  -> {os.path.abspath(args.out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
