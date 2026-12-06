# AGENTS.md — AI Agent 开工必读

> 本文件同时是 CONTRIBUTING 的底稿。人和 Agent 读同一份规矩。
> 人类读者：先看 [README](README.md) 画廊，再来这里。

## 30 秒架构

```
panel/core/      内核：表达式/布局/校验/部署/主题。不含任何具体场景知识（E17 守）
panel/widgets/   格子/条屏/波形。像素常量按 N4 皮肤调（换设备要新皮肤）
panel/scenes/    场景 = 插件。一个目录一个场景，SCENES 注册表决定页序
panel/deploy/    写 Companion 数据库（备份 + 只动 bank:g. 命名空间）
scripts/         数据源与动作后端（采集脚本 + 按键执行器）
router/          路由器 CGI（ucode），环境绑定读 /etc/panel-kit.conf
```

**配置在仓外**：`~/.panel-kit/site.json`（拓扑）+ 路由器 `/etc/panel-kit.conf`（凭据，600）。
代码里不许出现真实内网地址（E16 守）。模板：`site.example.json` / `router/panel-kit.conf.example`。

## 命令与退出码（合法工作路径）

```
build  →  diff  →  apply --yes  →  doctor
验证      预演      上屏(重启)      确认
```

| 命令 | 作用 | 退出码 |
|---|---|---|
| `python3 -m panel build [--json]` | 装配+校验，不碰库 | 0 成 / 2 校验错 |
| `python3 -m panel diff [--json]` | 和线上库比对 | 0 |
| `python3 -m panel apply --yes [--prune]` | 备份后写库（**--yes 必须**） | 0 / 2 缺 --yes 或前置错 / 4 写库成但启动未确认 |
| `python3 -m panel doctor` | 环境自检 | 0 / 2 |
| `python3 -m panel preview [--status F]` | 离线渲染 HTML | 0 |
| `python3 -m unittest discover -s tests` | 320+ 条离线测试 | 0 全绿 |

**测试零外部依赖**，约 3 秒跑完。改任何代码后先跑它。

## 注释规矩（v69 定）

代码注释写**规则 + 关键证据**，用英文；叙事过程（版本演进、被否的方案、
踩坑经过）进 docs，不住在代码里。屏上文案的字符串字面量保持中文
（它们是 i18n 的源键）。加长注释前先问：删掉它，下一个改这行的人会踩坑吗？
会 -> 留一句规则；不会 -> 不写。

## 十条铁律（违反即红或即坑）

1. **STAMP 换版**：改了图层结构/动作集必须换 `context.STAMP`，否则 Companion 用缓存的旧控件。换版后 `apply --prune` 清残留。
2. **E15 第三层三选一**：一格子里 条/波形/注脚 只能有一个。
3. **表达式不能用 `+` 拼接**：用 `E.cat()`。`+` 会变成数字加法或 NaN。
4. **`||` 优先级低于三元**：`a || (b ? c : d)` 的括号不能省。
5. **apply 前停 Companion**：它退出时用内存覆盖库，不先停等于白写。
6. **增量基数信 pending 不信设备回读**：设备报表在两次写之间是旧的（亮度/速度档都踩过）。
7. **地址只从 site.json 读**：代码里写死内网 IP = E16 红。
8. **内核不含场景知识**：core/widgets/deploy 里出现场景名字面量 = E17 红。
9. **反馈只在渲染时求值**：别用 variable_value 反馈做"阈值变色"，用运行期染色（tint）。
10. **写命令回整份状态**：exec 的 `into=` 不能省，否则屏上等 10 秒轮询才翻。

## 排查 / 调试 / 扩展

**排查先分层**：数据源脚本 → 变量 → 表达式 → 控件 → 渲染。屏上不对先查变量有没有数。
完整症状速查表 + 一条命令定位：[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)。

- 变量空 `{}` → 直接跑脚本看 traceback（触发器吞 stderr）
- 脚本三高频坑：软链路径用 realpath / 定义先于使用 / 缺 import（smoke 测试守）
- 改代码屏不变 → 换 STAMP；apply 后旧画面 → companion-check --restart
- 离线复现：preview --status demo-status.json / build / unittest / gallery.py
- 扩展：local/scenes 插件自动加载，见 CONTRIBUTING「本地插件」

## 上下文地图（不要通读）

- 改场景 → `docs/场景设计-<NAME>.md` + 该场景 `scene.py` 头注
- 改框架 → `docs/框架-面板即代码.md` §2（分层）
- 查"为什么" → 同上 §5.x（按编号跳）；STAMP 逐版本史 → docs/STAMP-history.md；
  精简掉的长注释原文 → docs/决策史归档-注释精简.md
- 交互原则 → `docs/交互契约-v9.md`（开头"现状校正"节）

## i18n 架构（v69 定，强制）

**文案不许写死在代码里，必须经翻译出口。** 三层出口，一份 catalog
（panel/i18n/<lang>.json）：

| 层 | 出口 | 规矩 |
|---|---|---|
| 构建期 | spec 工厂 / E.s / _quote / Hud·Knob render | 自动过 t()，写中文源文案即可 |
| 运行期脚本 | emit / _emit 唯一 stdout 出口 | 出口 _tr_walk 递归翻译；内部状态保持中文规范形 |
| 路由器 CGI | tr() | 读 /etc/panel-kit-lang.json（set-lang 部署）|

- 内部逻辑判断（lid=="开"、busy 判断）用**中文规范形**，不受语言影响
- 用户数据（job 任务名）豁免翻译（_NO_TR）
- 新增文案：写中文源 + 往 en.json 加词条。出口兜底，不用记得包 _t()
- 防回归：TestI18nComplete（en 构建全字段无中文）+ TestI18nArchitecture

## 导航规范（v68 定）

- **场景页**：10 格全给内容，回 HOME 靠 K4 按下（全站统一，不占格子）
- **框架级页面**（HOME/SETTINGS）：最后一格固定功能位（HOME=主题，SETTINGS=返回）
- **SETTINGS 页**：c0 语言 / c1 主题 / c2 返回 / c3–c9 扩展位。
  加设置项往 c3+ 排，最多 10 格，不用改导航逻辑
- K4 转动 = 换区环路（只含 SCENES 注册的场景，HOME/SETTINGS 不在环路里）
- 加场景：SCENES 注册一行，页号/导航/HOME 领域格全自动

## 安全边界（必读）

Companion 旧版 HTTP API（:8000）**无鉴权、监听所有网卡**：局域网内任何设备
可远程按键（= 执行 exec / MQTT）。不要把面板主机暴露到不可信网络，不要转发
8000。详见 docs/SECURITY.md。`panel doctor` 会告警。

路由器写端点（`clashset.cgi` / `haact.cgi`）需共享口令 `PANEL_WRITE_KEY`
（路由器 `/etc/panel-kit.conf` ↔ 面板机 `site.json` `router.write_key`，
`openssl rand -hex 16` 生成）；未配置则拒绝。CGI 不带 CORS 通配，凭据经
curl `-K`（0600）传、不进 argv/URL。可选虚拟面板 :8765 默认仅 loopback。

### 隐私与敏感信息（提交红线）

**真实隐私/敏感信息一律不进代码、不进提交。** 包括但不限于：真实内网/公网
IP、主机名、设备序列号、HA 实体 ID（含厂商指纹）、房间×灯位/门窗映射、打印
任务名、个人路径/邮箱/账号、任何凭据与口令。环境绑定一律走仓外
`~/.panel-kit/site.json` / 路由器 `/etc/*.conf`（600），代码只读配置不写死值。

- 示例与文档用**虚构值**：IP 用 `10.0.0.x` 示例段或 RFC5737 文档段，房间/灯用
  `room-1/lamp-1`，打印任务用 `benchy.gcode` 等通用名。
- 画廊/截图用**合成 demo 数据**渲染（`demo-status.json`），不用真机实时画面；
  入库图片不得带 EXIF/tEXt 等元数据。
- 提交前必跑隐私门禁 `tests/test_secret_hygiene.py`（全仓扫 IP/实体 ID/序列号/
  凭据/私人路径），并**人工 review** 注释与文档叙事里的真实事件细节、日志样例、
  图片元数据——门禁扫不到的推断层泄露（户型/作息/地理）靠人看。
- review 他人 PR 时同样按这条红线检查；发现真实值要求作者外置或虚构化后再合。

## 危险动作分级

| 级 | 命令 | 说明 |
|---|---|---|
| 只读 | build / diff / preview / doctor / unittest | 随便跑 |
| 写库 | apply / reset | 都要 --yes；apply 后需重启 Companion 生效 |
| **改变现实** | scripts/bambu speed/pause/light、scripts/lamp、screenoff | 真发 MQTT/HTTP 到设备。跑之前确认目标设备 |

## 本地插件（不入库）

`local/scenes/<name>/scene.py` 导出 `SCENE` 对象，框架自动发现追加。
gitignore 挡着，不贡献不上传。加载失败只警告不崩。
数据源脚本放 `local/scripts/`。详见 CONTRIBUTING.md「本地插件」。

## 加一个场景

1. `panel/scenes/<id>/scene.py`：继承 Scene，实现 page()/vars()
2. 有指标要染色 → 同目录 `metrics.py` + 覆盖 metrics()/sources()
3. 首页状态形状特殊 → 覆盖 home_status_expr()
4. `scenes/__init__.py` SCENES 加一行
5. `tests/test_<id>_scene.py` 契约测试
6. build + unittest 全绿再 apply
