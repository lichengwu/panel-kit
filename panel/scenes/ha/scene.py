"""HA —— 家居场景。一页十格 + 回家 / 睡觉两颗键。

数据从哪来
----------
路由器上的 `hapanel.cgi` 用一次 `/api/template` 渲染，把 HA 里 40 来个
字段压成一份扁平 JSON，`trigger:ha-poll` 每 5 秒把它读进 `ha_raw`。
场景这边一条 `r("字段")` 取一个值。

5 秒不是 10 秒（2026-10-31 用户定的）：开关灯要跟手。10 秒的问题是
"按完盯着屏幕等它变"，而这块屏最常做的事恰恰是开关灯。

一页装十格（v13）
-----------------
旧版六页：总览 / 模式 / 房间 / 灯光 / 环境 / 安全。合并的取舍很硬，值得写下：

    留下的   亮灯数、门窗、温湿、PM2.5、净化器、空调、有人、窗帘、全关灯
    丢掉的   10 个 script 的清单（改成 K1/K2 两颗键）
             9 个房间的逐间关灯（回到"去哪间就手动关"）
             12 路灯逐盏开关（HA 自己的 App 比这块屏快十倍）
             10 个门窗磁逐个状态（只留"几处开着 + 是哪几处"）

判据是**这块屏能做的、别处做不了的事**：不是"能控制"，是"一眼看出该不该
动手"。逐盏开关灯，手机掏出来 3 秒就做完了；而"家里现在有没有事"这件事，
只有挂在墙上一直亮着的那块屏能做到。

为什么 K1 是"回家"而不是"工作模式"
--------------------------------
v13 的设计稿写的是「工作模式（开电脑桌灯 + 落地灯）」，但 HA 里**没有这个
scripts** — a dozen of them, each a household routine (arrive, sleep,
leave, movie, lights off, kids, purifier, security, humidify...).
dehumidify / stop_humidity / announce。挂一个不存在的 `script.work_mode`
不会报错，只会"按下去什么都不发生"，那是最难查的一类失效。

所以 K1 先用现成的 `script.arrive_home`（回家：开客厅灯）。等
`script.work_mode` 在 HA 里建好，把 `SCRIPT_HOME` 那一行指向它就行——
**只需要改这一处**，`label` 和条屏文案跟着改。
"""
from __future__ import annotations

from panel.core import expr as E
from panel.core.actions import Acts
from panel.core.levels import judge
from panel.core.scene import Action, PageSpec, Scene, Slot, VarDecl
from panel.core import site
from panel.widgets import spec

# ----------------------------------------------------------------------
# 取数
# ----------------------------------------------------------------------

def r(path: str, default: str = "–") -> E.Expr:
    """从 `ha_raw` 里取一个字段。口径与 NET / PVE 的 `r()` 一致。"""
    return E.fallback(E.join(E.jsonpath(E.var("ha_raw"), "$." + path), ""), default)


#: 首页（以及本页 K1）要的那条 script。见模块末尾「为什么 K1 是回家」。
#: HA scripts to run. Override per household in site.json under "ha.scripts"
#: (keys: home / sleep / movie / kids / all_off); the defaults are the generic
#: names the example config documents.
_HA_SCRIPTS = site.get("ha.scripts", {}) or {}
SCRIPT_HOME = _HA_SCRIPTS.get("home", "script.arrive_home")
#: K2：全屋关灯 + 关净化。这是"睡前"这个动作在 HA 里的实现。
SCRIPT_SLEEP = _HA_SCRIPTS.get("sleep", "script.sleep_mode")
#: 全关灯，页面上最后一格。
SCRIPT_OFF = "script.all_lights_off"

#: 两颗键各自的"最后一次按下"时刻。条屏第三行和右上角的灯读它们。
#:
#: 为什么一人一个变量而不是共用一个：两条条屏并排，共用一个的话按了「回家」，
#: 旁边「睡觉」那条也会变成"23:10 已发出"——那句话对它是假的。
RAW = "ha_raw"          # data source, written by trigger:ha-poll
RAW_HOME = "ha_home_ts"
RAW_SLEEP = "ha_sleep_ts"

#: PM2.5 判词。用中国 AQI 的 24h 浓度分级，不是"越高越红"这种自造标准 ——
#: 读的人心里有一把尺子（35 以下是优），换成别的口径反而要重新学。
#:
#: 这一条留在 `levels.judge` 里而不是搬进 `status.py`：它是**四档文字**，
#: 而 status 只管"正常 / 警告 / 故障"三档颜色。硬塞进去要么丢两档，要么
#: 给一个从不染色的指标编两级颜色。
PM_TIERS = ((36, "良"), (76, "轻度"), (116, "中度"), (151, "重度"))


# ----------------------------------------------------------------------
# 动作
# ----------------------------------------------------------------------

#: 动作发出后等多久再重拉快照。700ms 是实测值：HA 的 state_changed 事件
#: 到模板重新渲染通常在 200–500ms 之间，700 留了一点余量，又不至于让
#: 用户盯着屏幕等。
ACK_DELAY_MS = 700


def _def(definition_id: str, entities, state: str = None) -> dict:
    """HA 模块的**专用**动作（`set_light_on` / `set_switch` / `execute_script`）。

    这里**没有** `call_service` 的封装：它不是"能力更全但麻烦一点"，而是
    在这套配置里静默失效。需要模块没提供专用动作的服务（比如
    `climate.set_temperature`），做法是在 HA 里写一个 script，再走
    `execute_script` —— 不要退回 `call_service`。

    为什么从 `call_service` 换过来
    ----------------------------
    `call_service` 的实现里有一句 `let p = services[domain][service]`，随后
    用 `p.fields.entity_id` / `p.target` 决定 entity_id 塞进 `service_data`
    还是 `target`。而 `services` 是 `Se()` 在**动作定义构建那一刻**拍下的
    快照。只要这份快照是空的，`i["homeassistant"]` 就是 undefined，
    `p.fields` 立刻抛 TypeError —— 而这个异常被
    `catch(l) { console.debug("Call service failed: " + l) }` 吞掉了，
    `console.debug` 又不进 Companion 日志。所以表现是：动作库里存的东西
    完全正确（JSON 逐字段核对过），点下去**什么都不发生，也不报错**。

    专用动作的实现是这样一行：

        callback: async o => {
          let l = {on:"turn_on", off:"turn_off", toggle:"toggle"}[o.state];
          await w(c, "homeassistant", l, { entity_id: o.options.entity_id })
        }

    —— 不查服务表、不校验域、不拼 target，entity_id 数组直接交给 HA。
    """
    options = {"entity_id": E.Bound(list(entities)).to_companion()}
    if state is not None:
        # `state` 是 dropdown，且 `disableAutoExpression: true` —— 只能给字面量
        # "on" / "off" / "toggle"，给表达式会被当成非法值。
        options["state"] = E.Bound(state).to_companion()
    return {
        "connectionId": "conn-ha",
        "definitionId": definition_id,
        "options": options,
        "type": "action",
        "upgradeIndex": None,
    }


def run_script(entity_id: str) -> Acts:
    """跑一个 script。`execute_script` 内部就是 `homeassistant.turn_on`。"""
    return Acts().raw(_def("execute_script", [entity_id]))


def _acked(acts: Acts) -> Acts:
    """动作 + **回执**：发完等一拍，立刻重拉 `ha_raw`。

    这就是这块屏的回执机制，没有别的：灯关了，那一格的数字就变了；
    脚本跑了，总览的亮灯数就变了。做不了"执行中/成功/失败"三种**反馈**
    （feedback），因为 Companion 的反馈只在渲染那一刻求值——那样做出来的
    "执行中"会永远停在"执行中"。

    能用的是**变量**：写一个变量会真的触发重绘。所以 K1/K2 那两条条屏
    的"已发出"靠的是时间戳变量，而且它写在动作组的**第一位**，
    按下那一帧就上屏（见 `_knob`）。

    等一拍再拉，是因为 HA 处理完到模板能读到新状态有个几百毫秒的窗口。
    立刻拉会拿到旧状态，屏幕上表现为"按了没反应，5 秒后自己变了"。
    """
    return (acts.delay(ACK_DELAY_MS)
            .http_get("conn-ha-api", "/cgi-bin/hapanel.cgi",
                      into="ha_raw", status_into="ha_api_code"))


# ----------------------------------------------------------------------
# 场景
# ----------------------------------------------------------------------

class Ha(Scene):
    id = "ha"
    name = "HA"
    icon = "⌂"

    # ------------------------------------------------------------------
    # 给 HOME 的钩子
    # ------------------------------------------------------------------
    def home_status_expr(self):
        from panel.core import expr as E
        st = E.join(E.jsonpath(E.var("ha_raw"), "$.status"), "")
        return st, "((%s) == '离线')"

    def home_label(self):
        return "家居"

    def home_knobs(self):
        return True   # 首页 K1/K2 借 HA 的回家/睡觉

    def metrics(self):
        from . import metrics as _m
        return _m.METRICS

    def sources(self):
        from . import metrics as _m
        return getattr(_m, "SOURCE", {})

    def home_value(self):
        """首页那格：亮着几盏；端点不通就直说"离线"（而不是"0 盏亮"）。"""
        s = r("status", "")
        return E.raw("(%s) == '离线' ? '离线' : concat(%s, ' 盏亮')"
                     % (s, r("lights_on")))

    def home_sub(self):
        return E.cat("门窗 ", r("doors_open"), " 处 · ", r("temp_avg"), "°C")

    def quick_actions(self):
        """首页摆的高频动作。借 HA 的 script，不在首页另写一套。

        只借四条：**回家、观影、儿童房、全关灯**。睡前和外出现在是 K1/K2
        （首页和本页同一个位置），再在格子里摆一遍等于一块屏上两个入口
        干同一件事，而格子是稀缺的。

        **这四条里只有前两条能上首页**（v37 加 NAS 后是三条，v50 加
        BAMBU 后是两条）。动作位 = 10 格 − 1 哨兵 − 领域数 − 1 设置，
        四个领域时是 4、五个领域时是 3、六个领域时是 2，而首页是
        `actions[:n_act]` 截断——「儿童房」和「全关灯」就这么被静默切掉了。
        这里的顺序因此变成了优先级：写在前面的先上屏。

        这两个动作没有从面板上消失，它们还在 HA 页自己的动作格里；只是
        睡前要多翻一页。想把它抢回首页，要么少一个领域（不行，那一家的
        告警就看不到了），要么把「主题」那格让出来（4→3 领域时它就是这么
        来的）。
        """
        return [
            ("回家", _acked(run_script(SCRIPT_HOME)), "开客厅灯"),
            ("观影", _acked(run_script(_HA_SCRIPTS.get("movie", "script.movie_mode"))), "客厅调暗"),
            ("儿童房", _acked(run_script(_HA_SCRIPTS.get("kids", "script.kids_room"))), "开儿童房"),
            ("全关灯", _acked(run_script(SCRIPT_OFF)), "12 路一起"),
        ]

    def knob_actions(self):
        """首页借的那两颗键，定义在这里（HOME 一行动作都不写）。"""
        return self._knobs()

    def vars(self):
        """两颗键的"上次按下"时刻。

        默认值是**空串**不是"–"：条屏用 `||` 判断有没有值，而"–"是真值，
        会让开机第一眼就显示"– 已发出"、灯也亮着——一次还没跑过，不该
        看起来像跑过了。
        """
        return [
            # Data source variable, written by trigger:ha-poll. Must be declared
            # here or it does not exist on a fresh machine (E18).
            VarDecl(RAW, "HA 数据源（trigger:ha-poll 写入的一行 JSON）", "{}",
                    written_by="trigger"),
            VarDecl(RAW_HOME, "回家 · 最后一次按下的时刻", ""),
            VarDecl(RAW_SLEEP, "睡觉 · 最后一次按下的时刻", ""),
        ]


    def _knobs(self):
        """K1 / K2 两颗键 + 它们条屏上的文案。本页和首页共用这一份。

        两处读同一个方法而不是各写一遍：条屏上写着"睡觉"，按下去跑的必须是
        `script.sleep_mode`——分成两份，早晚有一天一边改了另一边没改，
        而屏幕上没有任何东西会告诉你。
        """
        return (
            self._knob(RAW_HOME, "回家", "客厅灯 · 玄关灯", SCRIPT_HOME),
            self._knob(RAW_SLEEP, "睡觉", "关灯 · 关净化 · 关窗帘", SCRIPT_SLEEP),
        )

    def _knob(self, var: str, label: str, scope: str, script: str) -> Action:
        """一颗 script 键。

        大字写动作名（`回家`）而不是"执行"：这个动作没有返回值，一辈子
        就这一件事，它就该占满那一行。执行前 / 执行后的区别由第三行和
        右上角的灯说：`按一下生效` + 空心圆 → `23:10:37 已发出` + 紫灯。

        三态（v21）——**时间戳要写在最前面**
        ------------------------------------
        v20 之前是 `_acked(run_script(script)).set_var(...)`：写时间戳排在
        `delay(700) + http_get` **之后**，于是按下到灯变色之间有 0.8 秒
        屏上什么都不动。用户的原话是"按下去要有三种状态"，而那 0.8 秒恰好
        长得跟"键坏了"一样。

        现在把 `set_var` 提到动作组第一位。动作组是 sequential（见
        `control.py` 的 `_acts()`），所以顺序是：写时间戳 → 发 script →
        等 700ms → 重拉 `ha_raw`。紫灯和 `已发出` 在**按下那一帧**就亮，
        script 在同一次执行的下一拍发出去。

        为什么这颗键没有黄灯转圈（和测速/清理不同）：那个 script 在
        HA 里 200–500ms 就跑完了，中间没有可报的数字，也没必要为半秒
        造一个"进行中"。开关类键的第三态是**数据格变了**——灯亮了，
        `亮灯` 那格的数字就跟着变，那才是结果。
        """
        v = E.var(var)
        return Action(
            label=label,
            top=scope,
            bottom=E.raw("(%s) ? concat(%s, ' 已发出') : '按一下生效'" % (v, v)),
            state=E.raw("(%s) ? '2' : ''" % v),
            acts=(Acts()
                  .set_var(var, E.var("internal:time_hms"))
                  .raw(_def("execute_script", [script]))
                  .delay(ACK_DELAY_MS)
                  .http_get("conn-ha-api", "/cgi-bin/hapanel.cgi",
                            into="ha_raw", status_into="ha_api_code")),
        )

    # ------------------------------------------------------------------
    # 那一页
    # ------------------------------------------------------------------
    def page(self, ctx) -> PageSpec:
        pm = r("pm25")
        doors = r("doors_open")
        return PageSpec(
            note="家居",
            cells=[
                Slot(spec.reading("亮灯", r("lights_on"), unit="盏",
                                  sub=E.cat("共 ", r("lights_total"), " 路"))),
                # 门窗：0 处时主值写"全关"而不是"0"。"0 处"要读一遍才知道
                # 是好事，"全关"不用读。
                Slot(spec.reading("门窗",
                                  E.raw("(%s) <= 0 ? '全关' : %s" % (doors, doors)),
                                  unit="处", sub=r("doors_name"),
                                  tone=ctx.tone("ha", "doors_open"),
                                  tint=ctx.tint("ha", "doors_open"),
                                  metric="ha.doors_open")),
                Slot(spec.reading("室温", r("temp_avg"), unit="°C",
                                  sub=E.cat("最热 ", r("temp_hi_n"), " ", r("temp_hi")))),
                Slot(spec.reading("湿度", r("hum_avg"), unit="%",
                                  sub=E.cat("最干 ", r("hum_lo_n"), " ", r("hum_lo")))),
                # PM2.5：数字留主值，判词放标签带右端。"37" 和 "37 良" 是
                # 两种读法，前者是数、后者是判断，两个都要。
                Slot(spec.reading("PM2.5", pm,
                                  unit=E.raw("(%s) == '–' ? '–' : (%s)" % (
                                      pm, judge(pm, PM_TIERS, "优"))),
                                  sub=E.cat("滤芯 ", r("filter"), "%"),
                                  tone=ctx.tone("ha", "pm25"),
                                  tint=ctx.tint("ha", "pm25"),
                                  metric="ha.pm25")),
                Slot(spec.reading("净化器",
                                  E.raw("(%s) == 1 ? concat(%s, '%%') : '关'"
                                        % (r("pur_on"), r("pur_pct"))),
                                  unit=E.raw("(%s) == 1 ? '开' : ''" % r("pur_on")),
                                  sub=r("pur_mode"))),
                Slot(spec.reading("空调",
                                  E.raw("(%s) == 1 ? '开着' : '关着'" % r("ac_any")),
                                  sub=E.cat(r("ac1"), " / ", r("ac2")))),
                Slot(spec.reading("有人", r("person"), sub="人体存在")),
                Slot(spec.reading("窗帘", r("curtain"), sub="开合度")),
                # 最后一格是动作：离家/睡前最常用的一条，指尖最后落在这里。
                Slot(spec.action("执行", "全关灯", sub="12 路一起"),
                     down=_acked(run_script(SCRIPT_OFF)),
                     notes="script.all_lights_off"),
            ],
            actions=self._knobs(),
        )


HA = Ha()
