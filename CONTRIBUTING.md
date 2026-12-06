# CONTRIBUTING — 共享与本地开发

人和 AI Agent 读同一份规矩（[AGENTS.md](AGENTS.md) 是铁律与命令契约）。
本文讲**怎么贡献**和**怎么只在本地玩**。

## 一、想贡献回来（共享）

1. Fork → 分支 → 改动
2. **跑测试**：`python3 -m unittest discover -s tests`（287 条，全离线，必须绿）
3. **跑校验**：`python3 -m panel build`（0 错 0 警）
4. **改了排版就出图**：`python3 tools/gen-*-cells.py` 生成前后对比截图，贴进 PR
5. PR 描述写清：改了什么、为什么、前后对比图
6. CI 会重跑测试 + 隐私扫描（E16：内网 IP / 实体 ID / 私人路径一律红）

**隐私红线**：PR 里不许出现真实内网地址、HA 实体 ID（含设备序列号）、
主机名、凭据、邮箱、你家具体有哪些房间和电器。环境绑定一律走
`site.json` / `/etc/panel-kit.conf`；文档里的"实测数据"用示例值，别照抄真机。

测试会机器扫描，不靠自觉。扫描分两层：
**结构性规则**（任何人提交都生效）拦私网地址、家目录路径、邮箱、设备序列号、
带厂商指纹的实体 ID；**私人值清单**住在仓库外
（`~/.panel-kit/private-banned.txt`，每行一个字面量），只有本机跑测试时才读。
清单本身永不入库——把它写进公开的测试文件，等于把它要拦的东西发布出去。

选题看 [IDEAS.md](IDEAS.md)。开 issue 先聊边界再动手。

## 二、只在本地用（不贡献）

**不是所有东西都适合公开。** 你家的灯表、打印机序列号、NAS 主机名、
投资账户——这些是你的环境，不是代码。框架把它们全部外置了：

| 东西 | 放哪 | 入库吗 |
|---|---|---|
| 拓扑（IP/主机名/SSH） | `~/.panel-kit/site.json` | ❌ |
| 凭据（HA/PVE token） | 路由器 `/etc/panel-kit.conf`（600） | ❌ |
| 打印机序列号 | `~/.panel-kit/printers.json` | ❌ |
| HA 灯表/房间/门窗 | 路由器 `/etc/ha-entities.json` | ❌ |
| **你自己写的场景** | `local/scenes/<name>/` | ❌（gitignore）|

### 本地插件开发调试

```bash
mkdir -p local/scenes/my-scene
# 写 local/scenes/my-scene/scene.py，导出 SCENE 对象：
```

```python
from panel.core.scene import Scene, PageSpec, Slot
from panel.widgets import spec

class MyScene(Scene):
    id = "mine"
    name = "MINE"
    icon = "◆"
    def page(self, ctx):
        return PageSpec(cells=[Slot(spec.reading("你好", "世界"))] * 10)

SCENE = MyScene()
```

框架自动发现 `local/scenes/*/scene.py` 并追加到 SCENES 末尾。
**加载失败只警告不崩**——你的插件坏了不会拖死公开场景。

调试循环：

```bash
python3 -m panel build              # 校验（含你的插件）
python3 -m panel preview            # 离线看排版
python3 -m panel diff               # 和线上库比对
python3 -m panel apply --yes        # 上屏（会重启 Companion）
```

数据源脚本放 `local/scripts/`（也 gitignore），场景里用绝对路径或
`site.json` 指它。触发器自己加（`tools/panel-triggers.py` 是范例）。

### 本地插件想转正

写好了觉得大家能用 → 把环境绑定抽进 site.json、补契约测试、
从 `local/` 挪到 `panel/scenes/`，走第一节的 PR 流程。
**IDEAS.md 里好几条就是这么来的。**

## 三、改现有插件

公开场景（net/pve/ha/mac/nas/bambu）直接改 `panel/scenes/<id>/`。
改完跑测试 + build + 出图。注意：

- 改了图层结构/动作集 → 换 `context.STAMP`（AGENTS.md 铁律 1）
- 加了指标 → 该场景 `metrics.py`，不要动内核（E17 会红）
- 环境相关的值 → site.json，不要写死（E16 会红）

## 四、哪些适合公开、哪些不适合

| 类型 | 例子 | 建议 |
|---|---|---|
| 通用能力 | 框架、校验器、主题、波形 | 公开 |
| 通用场景骨架 | BAMBU 的交互/乐观更新、NAS 的 SMART 读法 | 公开（环境绑定外置后）|
| 你的环境数据 | 灯表、实体 ID、主机名、账户数据 | **永远本地** |
| 个人化场景 | 券商账户同步、私人日程 | 本地（local/scenes）|

判断标准一句话：**换个家庭还能不能直接用？能就公开，不能就外置或本地。**

## 附：当前六个场景的公开性判定（2026-12-05 review）

| 场景 | 判定 | 说明 |
|---|---|---|
| NET | ✅ 公开 | 路由器 CGI 通用（iStoreOS），地址已外置 |
| PVE | ✅ 公开 | 节点名/地址走 site.json，任何人填自己的 |
| HA | ✅ 公开（需适配）| 灯表/房间/门窗实体 ID 外置到 /etc/ha-entities.json，用户填自己的 |
| MAC | ✅ 公开 | macstat 零私人依赖；桌面灯（Skydimo）模块口可配，没有就降级 |
| NAS | ✅ 公开（需适配）| 群晖 SSH 目标走 site.json；盘位/阵列读法通用 |
| BAMBU | ✅ 公开（需适配）| 打印机序列号走 ~/.panel-kit/printers.json；交互/乐观更新通用 |
| HOME | ✅ 公开 | 哨兵/主题/亮度，判据从场景钩子拿 |

**已排除不公开的**：券商账户同步（私人财务）、
决策清单/交付审查/OWNER-ACTIONS（私人运维记录）、
companion/export（私有库快照）、docs/shots 真数据截图
（发布前用 demo 数据重生成画廊）、10 个旧版一次性 bootstrap 脚本。

判断标准：**换个家庭还能不能直接用？能就公开，不能就外置或本地。**
