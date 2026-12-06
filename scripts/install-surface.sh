#!/usr/bin/env bash
#
# 装/重装 N4 虚拟面板（surfaces/n4-virtual）到 Companion。
#
#     ./scripts/install-surface.sh              # 装，然后告诉你重启
#     ./scripts/install-surface.sh --restart    # 装完顺手重启 Companion
#     ./scripts/install-surface.sh --uninstall  # 摘掉实例（模块目录留着）
#
# 为什么不是"把文件拷过去就行"
# ----------------------------
# Companion 认一台 surface 模块要两件事同时成立，少一件都只会在日志里留一句
# `Configured instance "n4-virtual" could not be loaded, unknown module`：
#
#   1. 目录 + manifest   ~/Library/Application Support/Companion/surfaces/<id>-<版本>/
#                        必须有 companion/manifest.json（**不是** package.json 里写），
#                        且 type:"surface"、runtime.apiVersion、usbIds（缺了会直接
#                        报 "Manifest validation failed: /usbIds Invalid input"）。
#   2. instances 表一行  没这行，模块扫得到但没人实例化它。
#
# 两件事都是纯文件操作，所以这个脚本可以在任何一台装了 Companion 的机器上重跑；
# 版本号变了就装成新目录，旧目录不删（回滚只要改 instances 里的 moduleVersionId）。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$REPO_ROOT/surfaces/n4-virtual"
SUPPORT="$HOME/Library/Application Support/Companion"
DEST_ROOT="$SUPPORT/surfaces"
DB="$HOME/Library/Application Support/companion/v5.1/db.sqlite"

INSTANCE_ID="n4v-testbench"      # instances 表主键，与 surfaceId 无关
LABEL="N4 虚拟面板"

RESTART=0
UNINSTALL=0
for arg in "$@"; do
	case "$arg" in
		--restart) RESTART=1 ;;
		--uninstall) UNINSTALL=1 ;;
		-h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
		*) echo "未知参数 $arg（-h 看用法）" >&2; exit 2 ;;
	esac
done

if [[ ! -f "$SRC/companion/manifest.json" ]]; then
	echo "✗ 找不到 $SRC/companion/manifest.json —— 脚本不在仓库里？" >&2
	exit 1
fi

VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$SRC/package.json")"
DEST="$DEST_ROOT/n4-virtual-$VERSION"

# --- 摘除 ---------------------------------------------------------------
if [[ "$UNINSTALL" == 1 ]]; then
	if [[ -f "$DB" ]]; then
		python3 - "$DB" "$INSTANCE_ID" <<-'PY'
		import sqlite3, sys
		db, iid = sys.argv[1], sys.argv[2]
		con = sqlite3.connect(db)
		n = con.execute("delete from instances where id=?", (iid,)).rowcount
		con.commit()
		print("instances 删掉 %d 行（模块目录没动，需要的话手动删）" % n)
		PY
	else
		echo "找不到 db.sqlite，跳过实例清理"
	fi
	echo "重启 Companion 后设备消失：python3 tools/companion-check.py --restart"
	exit 0
fi

# --- 1. 拷文件 ----------------------------------------------------------
# 只拷运行时要的东西。web/ 是网页，main.js 是入口，manifest 是给 ModuleScanner 的。
rm -rf "$DEST"
mkdir -p "$DEST/companion"
cp "$SRC/package.json" "$DEST/package.json"
cp "$SRC/main.js" "$DEST/main.js"
cp "$SRC/companion/manifest.json" "$DEST/companion/manifest.json"
cp -R "$SRC/web" "$DEST/web"
echo "✓ 模块   $DEST"

# --- 2. 注册实例 --------------------------------------------------------
if [[ ! -f "$DB" ]]; then
	echo "! 找不到 $DB（Companion 还没跑过？）—— 模块已就位，启动后在 Surfaces 里手动加一台" >&2
else
	python3 - "$DB" "$INSTANCE_ID" "$VERSION" "$LABEL" <<-'PY'
	import json, sqlite3, sys

	db, iid, version, label = sys.argv[1:5]
	con = sqlite3.connect(db)
	row = con.execute("select value from instances where id=?", (iid,)).fetchone()

	if row:
	    cfg = json.loads(row[0])
	    # enabled 保留原样：有人为了对比真机故意关掉过它，重装不该偷偷打开
	    cfg["moduleVersionId"] = version
	    cfg["moduleId"] = "n4-virtual"
	    cfg["moduleInstanceType"] = "surface"
	    print("instances 更新既有实例（enabled 保持 %s）" % cfg.get("enabled"))
	else:
	    cfg = {
	        "moduleInstanceType": "surface",
	        "moduleId": "n4-virtual",
	        "moduleVersionId": version,
	        "updatePolicy": "stable",
	        "sortOrder": 4,
	        "label": label,
	        "isFirstInit": True,
	        "config": {},
	        "secrets": {},
	        "lastUpgradeIndex": -1,
	        "enabled": True,
	    }
	    print("instances 新建实例")

	con.execute("insert or replace into instances(id, value) values(?,?)",
	            (iid, json.dumps(cfg, ensure_ascii=False)))
	con.commit()
	PY
	echo "✓ 实例   $INSTANCE_ID → n4-virtual@$VERSION"
fi

# --- 2.5 让虚拟面板和真机开同一个起始页 ---------------------------------
# 真机的 groupConfig 会被 `panel apply` 设成 use_last_page=0 / 起始页=HOME。
# 虚拟面板是**另一块** surface，不跟着改就会出现"模拟器开机停在昨天那页、
# 真机开机在首页"—— 这种差异在测试时最容易被当成"真机行为不对"，
# 而实际上是两边配置本来就不一样。所以这里直接抄真机的设置。
if [[ -f "$DB" ]]; then
	python3 - "$DB" <<-'PY'
	import json, sqlite3, sys

	con = sqlite3.connect(sys.argv[1])
	rows = dict(con.execute("select id, value from surfaces").fetchall())
	real = [k for k in rows if k.startswith("streamdock:")]
	if not real:
	    print("! 没有真机 surface，跳过起始页对齐")
	    raise SystemExit(0)
	src = json.loads(rows[real[0]]).get("groupConfig") or {}
	target = "n4virtual:bench"
	if target not in rows:
	    print("! 还没登记 %s，跳过起始页对齐" % target)
	    raise SystemExit(0)
	cfg = json.loads(rows[target])
	gc = cfg.setdefault("groupConfig", {})
	gc["use_last_page"] = src.get("use_last_page", False)
	gc["startup_page_id"] = src.get("startup_page_id")
	con.execute("update surfaces set value=? where id=?",
	            (json.dumps(cfg, ensure_ascii=False), target))
	con.commit()
	print("✓ 起始页   虚拟面板 → %s（与真机一致，use_last_page=%s）"
	      % (gc["startup_page_id"], gc["use_last_page"]))
	PY
fi

# --- 3. 重启 ------------------------------------------------------------
if [[ "$RESTART" == 1 ]]; then
	echo "… 重启 Companion"
	# 停 → 干净环境起 → 等"真的以 App 模式在跑"（主进程 + 渲染进程 + HTTP 200）。
	#
	# 为什么不再自己拼 killall + env -u + open：那样只保证"发过启动请求"，
	# 不保证 App 真起来了。`ELECTRON_RUN_AS_NODE=1`（某些 AI 工作台类 Electron
	# 宿主注入的）会让 Companion 变成 Node 解释器——秒退、退出码 0、不写日志，
	# 表现为"open 成功但屏幕一直黑着"。判活的唯一出处是
	# panel/core/applaunch.py，根因见 docs/incident-20261121-companion-起不来.md。
	if ! python3 "$REPO_ROOT/tools/companion-check.py" --restart; then
		echo "! Companion 启动自检没过（模块可能已装好，但 App 没起来）" >&2
		echo "  排查：python3 tools/companion-check.py" >&2
		exit 1
	fi
	# App 起来之后，虚拟面板的网页端口还要再等一会儿（模块加载）。
	for _ in $(seq 1 30); do
		if curl --noproxy '*' -sf -o /dev/null http://127.0.0.1:8765/health 2>/dev/null; then
			echo "✓ 已就绪  http://127.0.0.1:8765/"
			exit 0
		fi
		sleep 1
	done
	echo "! 30 秒内没等到网页端口，看日志里有没有 Surface/Wrapper/n4v-testbench" >&2
	exit 1
fi

cat <<EOF

下一步：重启 Companion 让模块加载
    python3 tools/companion-check.py --restart
    （别裸 open -a Companion：宿主注入的 ELECTRON_RUN_AS_NODE 会让它变成 Node）

然后打开虚拟面板
    open http://127.0.0.1:8765/

日志里该看到这些行（Companion → 设置 → 日志，或
~/Library/Application Support/Companion/logs/companion-\$(date +%F).0.log）：
    Surface/Wrapper/n4v-testbench/PluginWrapper Opening scanned device n4virtual:bench
    Surface/Wrapper/n4v-testbench Surface panel ready: n4virtual:bench
EOF
