#!/usr/bin/env python3
"""启用 Companion 5.1 的官方 REST API 并创建一个 API key。

必须做事前：killall Companion（否则内存缓存会覆盖 DB 改动）。
"""
import json
import os
import secrets
import shutil
import sqlite3
import string
import time

DB = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")
KEY_PATH = os.path.expanduser("~/.config/companion/rest-api-key")
ALPHABET = string.ascii_letters + string.digits + "_-"
ACCOUNT_SCOPES = ["read", "write", "connections"]
KEY_NAME = "panel-kit"


def rand(n: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def main() -> None:
    shutil.copy2(DB, DB + ".bak8")
    print("备份: db.sqlite.bak8")

    con = sqlite3.connect(DB)
    cur = con.cursor()

    # 1) 打开开关
    cur.execute("select value from main where id='userconfig'")
    cfg = json.loads(cur.fetchone()[0])
    before = cfg.get("rest_api_enabled")
    cfg["rest_api_enabled"] = True
    cur.execute("update main set value=? where id='userconfig'", (json.dumps(cfg, ensure_ascii=False),))
    print(f"rest_api_enabled: {before} -> True")

    # 2) 创建 key（只存 SHA-256 哈希，明文写进本地文件）
    token = "cpn_" + rand(40)
    key_id = rand(21)
    record = {
        "id": key_id,
        "name": KEY_NAME,
        "api": "rest-v2",
        "scopes": ACCOUNT_SCOPES,
        "tokenHash": __import__("hashlib").sha256(token.encode()).hexdigest(),
        "tokenPrefix": token[:10],
        "createdAt": int(time.time() * 1000),
        "lastUsedAt": None,
    }
    cur.execute("insert into api_keys (id, value) values (?, ?)", (key_id, json.dumps(record)))
    print(f"已建 key: {KEY_NAME} id={key_id} scopes={','.join(ACCOUNT_SCOPES)}")

    con.commit()
    con.close()

    os.makedirs(os.path.dirname(KEY_PATH), exist_ok=True)
    with open(KEY_PATH, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    os.chmod(KEY_PATH, 0o600)
    print(f"token 已写入 {KEY_PATH} (chmod 600)，前缀 {token[:10]}…")


if __name__ == "__main__":
    main()
