# 开源就绪度整体 Review（2026-12-05 17:10）

结论先说：**核心已达到可发布水准，还差 4 件发布前必做的小事**。
五个维度逐个评，满分 5。

## 一、系统设计 ★★★★☆（4.5）

**好的**：
- 分层干净：core（内核，零场景知识，E17 机器守）/ scenes（插件）/
  widgets / deploy / scripts（数据源）/ router（边缘聚合）
- 三个"唯一出口"架构：stdout 出口（emit）、表达式字面量出口
  （_quote）、i18n 出口（_tr_walk）——新增代码自动被约束覆盖
- 配置全外置（site.json/conf/printers.json），缺段降级不崩
- 场景钩子化（metrics/sources/home_label/in_sentinel/home_knobs），
  加场景零内核改动；本地插件区 local/scenes 自动发现
- 导航一条规则（K4），框架页末格固定功能位

**扣分**：router CGI 的 i18n（tr()）依赖 set-lang scp catalog 到
路由器，这条链没有测试覆盖（路由器不在 CI 里）；Host 接口（换宿主）
还停留在方案里没抽。

## 二、价值/成本设计（"价格"）★★★★☆（4）

开源 MIT，无收费。对用户真实的"价格"是三项成本，都压得很低：
- **金钱**：N4 硬件（~¥400）+ 已有 Companion（免费）。无订阅、无云依赖
- **时间**：零配置 3 条命令上手（tests/build/preview），不用硬件就能
  看全部效果；上真机填一份 site.json
- **心智**：AGENTS.md 30 秒架构 + 命令契约，AI Agent 可直接操作；
  4881 行中文决策史是差异化资产（每个坑有"为什么"）

**扣分**：英文用户读不了决策史（注释/文档中文）。README/AGENTS 英文
够用，但"深度资产"对国际贡献者有语言门槛——这是刻意取舍（保语气），
要在 README 里明说。

## 三、安全稳定性 ★★★★★（5）

- 隐私三层门禁：.gitignore / hygiene 测试（E16 全仓扫口令/IP/实体ID/
  私人路径）/ 发布前终扫 0 命中；防回归测试固化
- 写库必有备份（留 10 份）+ --yes 闸 + prune 显式
- 脚本 trap _rescue：任何一行崩掉都把 Companion 起回来（变砖防护）
- 重启后 App 模式自检（ELECTRON_RUN_AS_NODE 坑的机器防线）
- 危险动作分级（side_effects 标记）+ 暂停两道确认 + 乐观更新对账
- 277 测试全离线 0.3s，含架构守卫/隐私守卫/i18n 完整性守卫

**唯一注意**：git 历史还没建（单提交起步已定），发布时确认
`git log` 只有一条、无历史泄漏。

## 四、性能 ★★★★★（5）

- build 0.13s / 277 测试 1.5s / 零第三方依赖（纯标准库，3.9+ 可跑）
- 运行期：tint 增量写（只写变了的格）、触发器分级限频（1s~30s）、
  采集并行（bambu 两台并行 0.88s）、乐观更新（按键 0.7s 上屏）
- 死区防抖（阈值附近不反复重建）、指纹重建（状态不变不重启）
- 仓库 16MB（删了真数据截图后），clone 秒级

## 五、产品完整度 ★★★★☆（4）

**有的**：LICENSE/README(双语)/AGENTS/CONTRIBUTING/IDEAS/
site.example/router conf 模板/demo-status/schema --json/本地插件机制/
设置页（语言+主题）/9 主题/6 场景

**发布前必做（4 件）**：
1. ✓ **CI**：.github/workflows/tests.yml（Python 3.9/3.12 矩阵，
   测试+build+en构建+hygiene）+ Issue/PR 模板
2. ✓ **画廊**：tools/gallery.py（demo 数据求值渲染）→
   docs/gallery/all-pages.png，README 双语已挂
3. ✓ **版本号 + CHANGELOG**：__version__=0.1.0 + CHANGELOG.md
4. **git init 单提交**：待owner 最终确认后执行（署名去邮箱）

**额外补的（review 时发现的真实缺口）**：
- ✓ 脚本冒烟测试 tests/test_scripts_smoke.py（6 条）——今天 macstat/
  nasact/bright 连崩三个的教训：compile 查不出运行时 NameError，
  必须真跑。这条进 CI 后同类回归会被拦住

**发布后尽快（不阻塞）**：
- 英文 quickstart 补进 README（现在偏简）
- router tr() 链路的集成测试（需要路由器 mock）
- PyPI 打包（可选，git clone 够用）

## 总评

**4.5/5，核心已完善，差的是"发布包装"不是"产品本体"**。
系统设计/安全/性能三项满分或接近，产品完整度扣的 1 分全是
发布前 4 件小事（CI/画廊/版本号/git），半天能补完。
补完即可发布。


---

# 深度 Review 二轮（2026-12-05 19:10）：安全架构 / 目录 / 分工 / 模块 / 插件

一轮给的是"发布包装"分。这一轮按五个维度逐项对账代码，**每个结论都用
命令验证过**，发现的问题当场修并写成门禁（E18–E21）。

## 1. 安全架构设计 —— 发现 1 个高危（上游）+ 3 处隐私残留

| 发现 | 证据 | 处置 |
|---|---|---|
| **Companion 旧版 HTTP API 无鉴权、监听所有网卡** | 从本机 LAN 地址、无凭据 `POST /api/location/6/0/1/press` → 200，**真实改了打印机速度档**（已复原到标准档）。上游文档自述该 API "accepts requests from anyone who can reach them"；v2 API 需要 key（无 key 401），但面板染色/写变量依赖旧端点 | panel-kit 无法替上游修。新增 `docs/SECURITY.md`（威胁模型+缓解）、`panel doctor` 告警、README/AGENTS 写明"不要暴露到不可信网络" |
| 私人财务链路残留在路由器侧 | 一个已下线场景的路由器 CGI、它的 conf 模板，deploy.sh/syspanel 仍在部署和探测它，且引用一个已不存在的场景目录 | 整条链路删除 |
| 设备序列号 | `streamdock:<serial>` 写死在 3 个文件 | 改为按前缀发现；文档中性化 |
| `env.example` 是死文件 | 没有任何代码读它；凭据实际在路由器 conf | 删除，文档改指向真模板 |

凭据流核对：HA/PVE token 只在路由器 `/etc/panel-kit.conf`（600）；仓库
内零凭据（hygiene 门禁 0 命中）。exec 动作的命令串全部是构建期常量，
无用户可控输入拼接。panel-kit 自身不开任何监听端口。

## 2. 目录组织 —— 合理，但有两份文档在描述"旧世界"

- `devices/n4/README` 还在讲 v5 时代的手工 20 键布局、股票页、设备序列号
- `companion/README` 在讲已删除的 stage 脚本 → **两份重写**为当前事实
- `companion/scripts/`（首次装连接/触发器的 bootstrap）保留：与
  `tools/panel-triggers.py`（管已存在的触发器）职责不同，不是重复
- `.gitignore`：`local/` 整目录被忽略导致 README 进不了库 → 改为只忽略内容

## 3. 功能分工 —— 发现"两处真相"漂移

bootstrap 脚本各写一份轮询间隔，`panel-triggers.py` 另有一份，**已经漂移**
（PVE 触发器创建时写 15 秒，实际运行 1 秒）。修：bootstrap 一律引用
`panel-triggers.INTERVALS`（单一真相），门禁 E21 禁止再写死。
bootstrap 还残留改名前的 `mac-poll`/`mac_raw` → 同步为 host。

## 4. 模块划分 —— 发现 2 个真缺口

**缺口 A（会直接影响新用户）：面板读了 10 个没人声明的变量。**
NET 页读 `net_status` 等 8 个字段、HA/PVE 读 `ha_raw`/`pve_raw`，但这些
变量只存在于作者机器上（旧 bootstrap 建的）。零配置 `panel apply` 不会
创建它们 → 新机器上整页是 `–`，且无任何报错。修：三个场景在自己的
`vars()` 里声明（`written_by="trigger"`）。门禁 **E18**。

**缺口 B：内核反向依赖框架页。** `core/build.py` 直接
`import panel.scenes.home.scene / settings.scene`，import 图里有两条从内核
指向页面的边。修：框架页改为 `FRAMEWORK_PAGES` 按名发现；`home`/`settings`
两个 id 收敛为 `pagebook` 里的协议常量。门禁 **E19**。

依赖方向（AST 核对）：scenes → widgets → core 单向；core 不再指向 scenes。

## 5. 插件机制 —— 契约可用，加载器太宽松

- Scene 提供 13 个可覆盖钩子（page/vars/metrics/sources/home_*/in_sentinel/
  home_knobs/home_status_expr/quick_actions/knob_actions），加场景无需改内核
- 本地插件 `local/scenes/` 自动发现，坏了只告警不拖垮公开场景
- **问题**：加载器不校验导出对象——导错东西（非 Scene、id 冲突、id 非法）
  要到 `assemble()` 深处才炸，报错离原因很远
- 修：加载即校验（类型 / id 合法 / id 唯一），负例实测提示清晰
- 缺口：没有交互式脚手架（IDEAS/CONTRIBUTING 里是手写示例）。列为后续。

## 本轮新增门禁（均为真实 bug 换来）

| 门禁 | 守什么 |
|---|---|
| E18 | 控件读的每个变量都必须被声明 |
| E19 | 内核不得直接 import 框架页模块 |
| E20 | 设备序列号不得进仓库 |
| E21 | bootstrap 不得写死轮询间隔 |

测试 283 → 287，全绿；真机已部署，数据链路五源全部正常。
