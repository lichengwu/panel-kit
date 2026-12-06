# TROUBLESHOOTING — 排查手册（Agent 优先）

症状 → 原因 → 一条命令定位。Agent 排查按这个顺序走，不要猜。

## 第一原则：先分清"哪一层"

```
数据源脚本 → 变量 → 表达式 → 控件图层 → Companion 渲染 → LCD
```

屏上不对，先问：**变量里有数吗？** 有数 → 表达式/图层问题；没数 → 脚本/触发器问题。

```bash
# 一条命令看变量当前值（替换 <name>：net_raw/host_raw/nas_raw/bambu_raw...）
curl -s --noproxy '*' http://127.0.0.1:8000/api/custom-variable/<name>/value
```

## 症状速查表

| 症状 | 先跑 | 常见原因 |
|---|---|---|
| 某页全空/全 `—` | `curl .../api/custom-variable/<src>_raw/value` | 脚本崩了（看 stderr）或触发器没跑 |
| 变量是 `{}` | 直接跑 `python3 scripts/<脚本>` | 脚本运行时错（NameError/缺 import/软链路径）|
| 变量有数但屏不对 | `python3 -m panel diff` | 控件没更新（要 apply + 重启）|
| 按了键没反应 | `python3 -m panel nav` | 动作没挂 / 页号错 |
| 颜色不变 | `cat ~/.cache/panel-kit/tint-state.json` | tint 没跑 / 指纹没换 |
| 改代码屏不变 | 看 `context.STAMP` | 没换 STAMP，Companion 用缓存旧控件 |
| apply 后还是旧画面 | `python3 tools/companion-check.py --restart` | 没重启，或重启进了 Node 模式 |
| 面板黑屏按不动 | `python3 tools/companion-check.py --restart` | Companion 没在跑（脚本崩了没起回来）|
| 英文下还有中文 | `PANEL_KIT_LANG=en python3 -m panel build` | catalog 缺词（看 W1/中文残留）|
| 格子字小到读不了 | `python3 -m panel build` 看 W1 | 文案超长，缩短或换行 |

## 脚本崩了怎么查

```bash
# 直接跑，看完整 traceback（触发器里 stderr 被吞，必须手动跑）
python3 scripts/macstat
python3 scripts/nasstat
python3 scripts/bambu stat
python3 scripts/nasact check
python3 scripts/lamp.py status
python3 scripts/bright --once
```

**三个高频坑（都踩过）**：
1. **软链路径**：脚本经 `~/.local/bin/xxx` 软链调用时，`__file__` 不解析软链。
   定位同目录模块必须用 `os.path.realpath(__file__)`，不是 abspath。
2. **定义在使用后**：批量插 loader 时 `_site = _load_site()` 插在了 `def` 之前。
   compile() 查不出，必须真跑。`tests/test_scripts_smoke.py` 守这条。
3. **缺 import**：插了用 `os.path` 的代码但文件没 `import os`。同上，真跑才暴露。

## 触发器排查

```bash
python3 tools/panel-triggers.py list          # 看启停/间隔
python3 tools/panel-triggers.py apply --dry-run  # 看会改什么
```

触发器命令里的路径必须指向**当前仓库**。换过仓库位置 → `apply` 会迁移路径。
`cwd` 字段也要对（脚本里相对路径靠它）。

## 数据库排查（只读）

```bash
# 用只读连接，绝不写
python3 - <<'PY'
import sqlite3, os
db = os.path.expanduser("~/Library/Application Support/companion/v5.1/db.sqlite")
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
print(con.execute("select count(*) from controls").fetchone())
con.close()
PY
```

**写库前必须停 Companion**（它退出时用内存覆盖库）。`panel apply` / `panel-triggers apply`
自己做了停→写→起，手动写库要自己保证顺序。

## 重启的正确姿势

```bash
python3 tools/companion-check.py --restart   # 干净环境 + App 模式自检
```

**别裸 `open -a Companion`**：宿主注入的 `ELECTRON_RUN_AS_NODE` 会让它变成 Node 进程，
面板起不来。companion-check 会清环境并验证"真的以 App 模式在跑"。

## 离线复现（不碰真机）

```bash
python3 -m panel preview --status demo-status.json --out /tmp/x.html  # 排版
python3 -m panel build                  # 校验
python3 -m unittest discover -s tests   # 287 条契约
python3 tools/gallery.py                # demo 数据渲染画廊
```

## 扩展（加场景/改场景）

见 CONTRIBUTING.md「本地插件」+ AGENTS.md「加一个场景」。
核心：场景是插件，`local/scenes/<name>/scene.py` 导出 SCENE 对象即自动加载，
不用动内核。数据源脚本放 `local/scripts/`。
