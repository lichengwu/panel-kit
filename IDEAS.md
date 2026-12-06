# IDEAS.md — 想看到别人基于这套做什么

开源的目的不只是共享，是激发二次开发。下面每条都写清"为什么没做 +
从哪下手"。挑一条开 PR，或者开 issue 聊你的想法。

## 设备与皮肤

1. **Stream Deck / 其他 LCD 面板的皮肤**
   内核设备无关（`Device`/`Zone` 抽象），但排版皮肤目前只有 N4 一套
   （112×112 格子 / 176×124 条屏）。给你的设备做一套行框常量 + 校验
   适配，就是第一个外部设备支持。下手点：`panel/core/geometry.py` +
   `panel/widgets/cell.py` 的 ROW_* 常量。

2. **纯键阵设备（无条屏/旋钮）**
   Zone 定义里 huds/knobs 给空区域即可，但要先验证 Companion 模组对
   空区域的行为。下手点：`geometry.py` + `deploy/db.py` 的 surface 处理。

## 场景

3. **AMS 四槽耗材页**
   被否掉的原因：112×112 放不下 4 槽的"类型+颜色+余量"。但单独一页
   （4 格各一槽）放得下。下手点：`scripts/bambu` 的 ams 解析已有，
   加一个 scene 目录。

4. **音乐/媒体控制场景**
   播放/暂停/音量/曲目，数据源可以是 macOS MediaRemote 或 MPD。
   下手点：抄 `scenes/mac` 的骨架 + 一个新采集脚本。

5. **Agent 状态灯**
   把 AI Agent 的运行状态（思考中/等确认/完成）映射到格子颜色。
   数据源：任意能写 JSON 的进程。下手点：`scripts/` 加采集器 +
   一个 3 格场景。

6. **番茄钟 / 计时器**
   旋钮调时长、按下开始/暂停、条屏倒计时。下手点：`scenes/` 新目录 +
   `Action.rotate_left/right`（BAMBU 的速度档是现成范例）。

## 框架

7. **i18n**
   屏上文案目前全中文。抽一层字符串表就能支持多语言，但要保持
   "字数决定排版"的校验（英文更长，W1 会叫）。下手点：`widgets/` 的
   文案出口 + `textfit.py`。

8. **更多宿主（不止 Companion）**
   deploy/applaunch 已抽 Host 接口的方向（见开源方案），Companion 是
   第一个实现。下手点：`panel/deploy/db.py`。

## 怎么提

开 issue 说你想做哪条（或全新的），我们聊清楚边界再动手。
PR 请带前后对比截图（`tools/gen-*-cells.py` 出图）——这是 CONTRIBUTING
的标准动作。
