#!/usr/bin/ucode
'use strict';

/*
 * hapanel.uc - flatten Home Assistant into exactly the fields the panel draws.
 *
 * 和 netpanel / pvepanel 同一条边界：**路由器采、面板只排版**。
 *
 * 为什么不让 Companion 直接打 8123
 * -------------------------------
 * 1. HA 要 Bearer 头，Companion 的 generic-http 只能配一个静态头，把长期
 *    令牌写进面板库，换设备就得改一次；
 * 2. 真正的原因是这个：HA 的 `/api/states` 是 1311 个实体、560KB。面板
 *    要的只是其中 40 来个字段，但"40 个字段"里有"亮着几盏灯""哪个房间最
 *    热"这种**数组统计**——Companion 的表达式没有数组、没有排序、没有
 *    求和，这些必须在这里算完；
 * 3. 5 秒一跳（用户在 2026-10-31 明确要求 5 秒而不是 10 秒：开关灯要跟手），
 *    560KB × 12 次/分 对路由器不算什么，但让 Companion 每 5 秒解析一次
 *    560KB，它会先卡住。
 *
 * 聚合放在 HA 侧，不在 ucode 里
 * ----------------------------
 * 用 HA 的 `/api/template` 一次渲染：Jinja 有 `is_state` / `state_attr` /
 * `float`，写起来是一行；ucode 里解析 1311 个状态对象要写几十行，还得自己
 * 处理 unavailable / unknown。实测一次模板渲染 2.8ms（从路由器量）。
 *
 * 令牌：/etc/ha-panel.conf，600 权限，一行
 *     HA_TOKEN=<long-lived access token>
 * 不写进这个文件——.uc 进版本库，而这个令牌等于整台 HA 的读写钥匙。
 *
 * 白名单：为什么灯要写死
 * ----------------------
 * HA 里有 23 个 `light` 实体，其中 15 个是**设备指示灯**（网关灯、路由器灯、
 * 摄像头灯、插座灯、净化器灯）。按 `light` 域列灯，一多半格子会是"客厅多模
 * 网关 指示灯"。房间归属也不能靠 `area_entities()`：一个房间可能挂着七八个"灯"类实体（净化器、除湿机、插座的指示灯），
 * 按 area 数出来的"亮 8 盏"里大半不是灯。
 *
 * 所以这里维护一份**照明白名单**（12 路），房间归属也在这份表里手工标。
 * 这是唯一一处必须手写的地方，因为"哪盏是灯"是人的判断，不是数据的属性。
 */

import * as fs from 'fs';
/* i18n：读面板同一份 catalog（/etc/panel-kit-lang.json，由 set-lang.sh
 * 部署时从 panel/i18n/<lang>.json 拷过来）。缺键回落中文。 */
function tr(text) {
	let raw = fs.readfile('/etc/panel-kit-lang.json');
	if (!raw) return text;
	let cat = json(raw);
	return (cat && cat[text]) ? cat[text] : text;
}

/* 环境绑定从 /etc/panel-kit.conf 读（KEY=VALUE，600），不写死在代码里。
 * 模板见仓库 router/panel-kit.conf.example。读不到给空串，CGI 自己降级。 */
function confVal(key) {
	let s = fs.readfile('/etc/panel-kit.conf');
	if (!s) return '';
	/* Prefix match, not regex: this ucode build does not compile string
	 * patterns in match() (verified on the router: string pattern never
	 * matches, regex literal does), and the regex() ctor is absent. */
	let prefix = key + '=';
	for (let line in split(s, '\n')) {
		if (index(line, prefix) == 0)
			return trim(substr(line, length(prefix)));
	}
	return '';
}

/* Credentials never go through argv: every local process on the router can
 * read /proc/<pid>/cmdline. mktemp creates the config 0600; curl reads the
 * secret from it via -K; unlink right after the call. */
function confEsc(s) {
	return replace(replace(replace(replace('' + s, /\\/g, '\\\\'), /"/g, '\\"'), /\n/g, '\\n'), /\r/g, '\\r');
}
function curlConf(lines) {
	let t = trim(fs.popen('mktemp /tmp/pk-curl.XXXXXX').read('all') || '');
	if (!t) return null;
	/* mktemp created the file 0600; writefile truncates in place and keeps that
	 * mode (O_TRUNC does not reset permissions of an existing file). Uses only
	 * fs.writefile + popen-read, both already proven elsewhere in this repo. */
	if (fs.writefile(t, join('\n', lines) + '\n') === false) { fs.unlink(t); return null; }
	return t;
}
/* conf-derived URLs go into the shell single-quoted: a stray quote in a
 * misconfigured value must not become command injection (CGI runs as root). */
function shq(s) {
	return "'" + replace('' + s, /'/g, "'\\''") + "'";
}


/* HA 的端口是 80，不是默认的 8123（2026-10-31 实测：8123 连不上，80 上
 * 的 /api/ 返回 401、带令牌返回 "API running."）。写死端口而不是只写主机，
 * 是因为双栈环境下 curl 会先试 8123 再回落到 80，多两秒超时；而这块屏
 * 5 秒一跳，两次超时就等于没数据了。 */
const HA = confVal('HA_BASE') || '';
const CONF = '/etc/ha-panel.conf';
/* 实体表外置：设备指纹（实体 ID 含序列号）不入库。
 * /etc/ha-entities.json 形状见仓库 router/ha-entities.example.json。
 * 读不到给空表：CGI 报"未配置"而不是拿别人家的灯上屏。 */
const ENT = (() => {
	let raw = fs.readfile('/etc/ha-entities.json');
	if (!raw) return { lights: [], rooms: [], doors: [], single: {} };
	let d = json(raw);
	return d || { lights: [], rooms: [], doors: [], single: {} };
})();
const LIGHTS = ENT.lights;
const ROOMS = ENT.rooms;
const DOORS = ENT.doors;
const SINGLE = ENT.single;

const REQ = '/tmp/hapanel-req.json';

/* --------------------------------------------------------------------
 * 白名单
 * ------------------------------------------------------------------ */

/*
 * 12 路灯，顺序**就是**面板上的顺序（灯页取前 10 个）。
 *
 * 为什么同一个房间的灯连排不分散：位置记忆比均匀分布重要。同一盏灯永远在第 N 格，
 * 盲按也能按对；按"房间轮流"排，第二天换个顺序就全乱了。
 *
 * `dim: 1` = 可调亮度（HA 的 light 域，有 brightness 属性）。
 * `dim: 0` = 只有开关（switch 域的墙壁开关 / 智能开关），面板上那两格写
 * "不支持调光"而不是给一根永远 0% 或 100% 的假亮度条。
 */


/*
 * 9 个房间。温度 / 湿度取每间那台**专用的**温湿度计，不是聚合值：
 * 设备间有 8 个温度传感器（两块 NVMe、四块群晖盘、电源、3D 打印机），
 * 取"最大值"会得到 50°C 的电源温度，那是设备温度不是室温。
 */


/*
 * 11 个门窗磁。**不含** HA 里那个已经聚合好的 `binary_sensor.you_men_chuang_wei_guan`
 * ——它只有"有没有"，没有"是哪个"，而面板要回答的是后者（"4 处没关"之后
 * 下一句一定是"哪 4 处"）。
 *
 * 状态映射：on = 分离 = 开着，off = 贴合 = 关着。`unavailable` 单独算一类，
 * 因为它既不是开也不是关 —— 探头掉线时把它算成"关着"是最糟的降级。
 */


/* 单个设备/传感器。名字里的数字是面板上取用的键。 */


/* --------------------------------------------------------------------
 * 取数
 * ------------------------------------------------------------------ */

function readConf() {
	let t = fs.readfile(CONF);
	if (!t) return null;
	let out = {};
	for (let line in split(t, '\n')) {
		let m = match(line, /^([A-Z_]+)=(.*)$/);
		if (m) out[m[1]] = m[2];
	}
	return out;
}

/* JSON 字符串转义。模板里必须有双引号（它自己要产出 JSON），所以这一步
 * 不能省 —— 少了它，整个请求体就是一个非法 JSON，HA 会回 400，而面板上
 * 只会看到一屏破折号。 */
function escJson(s) {
	s = replace(s, /\\/g, '\\\\');
	s = replace(s, /"/g, '\\"');
	s = replace(s, /\n/g, '\\n');
	s = replace(s, /\r/g, '');
	s = replace(s, /\t/g, '\\t');
	return s;
}

/* Jinja 的列表字面量：`['a','b']`。ucode 的 join 比手写循环稳。 */
function jinjaList(items) {
	let ids = [];
	for (let it in items) push(ids, "'" + it.id + "'");
	return '[' + join(',', ids) + ']';
}

function render(tpl) {
	let c = readConf();
	if (!c || !c.HA_TOKEN) return null;
	fs.writefile(REQ, '{"template":"' + escJson(tpl) + '"}');
	let cf = curlConf([
		'header = "Authorization: Bearer ' + confEsc(c.HA_TOKEN) + '"',
		'header = "Content-Type: application/json"'
	]);
	if (!cf) return null;
	let p = fs.popen(sprintf(
		'curl -s -m 6 -X POST -K %s --data-binary @%s %s/api/template',
		cf, REQ, shq(HA)));
	let t = p.read('all');
	p.close();
	fs.unlink(cf);
	if (!t || length(t) < 2) return null;
	try { return json(t); } catch (e) { return null; }
}

/* 把一串实体 id 包成 Jinja 用的列表字面量。
 * 玄关没有温湿度计，那两个 id 是空的 —— 填一个必然不存在的 `sensor.none`，
 * `states()` 对它返回 'unknown'，`|float(-999)` 落到哨兵上，屏上显示 "–"。
 * 这比"少一个元素"好：少一个元素会让 9 个房间的数组和 9 个温度错位一格，
 * 而错位在屏上表现为"阳台显示的是卫生间的温度"—— 看起来完全正常。 */
function idsExpr(ids) {
	let out = [];
	for (let x in ids) push(out, "'" + x + "'");
	return '[' + join(',', out) + ']';
}

function buildTemplate() {
	let roomTemps = [], roomHums = [];
	for (let r in ROOMS) {
		push(roomTemps, r.temp || 'sensor.none');
		push(roomHums, r.hum || 'sensor.none');
	}

	/* 灯的亮度：HA 给 0-255，面板要 0-100 的整数。
	   关着的时候 `brightness` 是 null（不是 0），直接除会报错，所以先用
	   `or 255` 兜底 —— 开着但没报亮度（只有开关能力的灯）按全亮算。 */
	let lines = [];
	push(lines, '{');
	push(lines, '"ts":"{{ now().strftime(\'%H:%M\') }}",');

	push(lines, '"lights":[{% for e in ' + jinjaList(LIGHTS) + ' %}');
	push(lines, '{% if is_state(e,\'on\') %}{"on":1,"pct":{{ ((state_attr(e,\'brightness\') or 255) / 2.55) | round | int }}}');
	push(lines, '{% else %}{"on":0,"pct":0}{% endif %}');
	push(lines, '{% if not loop.last %},{% endif %}{% endfor %}],');

	push(lines, '"temps":[{% for e in ' + idsExpr(roomTemps) + ' %}');
	push(lines, '{{ states(e) | float(-999) }}{% if not loop.last %},{% endif %}{% endfor %}],');

	push(lines, '"hums":[{% for e in ' + idsExpr(roomHums) + ' %}');
	push(lines, '{{ states(e) | float(-999) }}{% if not loop.last %},{% endif %}{% endfor %}],');

	/* 门窗三态：1 开 / 0 关 / -1 掉线。 */
	push(lines, '"doors":[{% for e in ' + jinjaList(DOORS) + ' %}');
	push(lines, '{% if is_state(e,\'on\') %}1{% elif is_state(e,\'off\') %}0{% else %}-1{% endif %}');
	push(lines, '{% if not loop.last %},{% endif %}{% endfor %}],');

	push(lines, '"pm25":{{ states(\'' + SINGLE.pm25 + '\') | float(-999) }},');
	push(lines, '"filter":{{ states(\'' + SINGLE.filter + '\') | float(-999) }},');
	push(lines, '"pur_on":{% if is_state(\'' + SINGLE.purifier + '\',\'on\') %}1{% else %}0{% endif %},');
	push(lines, '"pur_pct":{{ state_attr(\'' + SINGLE.purifier + '\',\'percentage\') | float(0) | int }},');
	push(lines, '"pur_mode":"{{ state_attr(\'' + SINGLE.purifier + '\',\'preset_mode\') or \'—\' }}",');
	push(lines, '"ac1":"{{ states(\'' + SINGLE.ac1 + '\') }}",');
	push(lines, '"ac1_t":{{ state_attr(\'' + SINGLE.ac1 + '\',\'temperature\') | float(0) | int }},');
	push(lines, '"ac2":"{{ states(\'' + SINGLE.ac2 + '\') }}",');
	push(lines, '"ac2_t":{{ state_attr(\'' + SINGLE.ac2 + '\',\'temperature\') | float(0) | int }},');
	push(lines, '"gas":{{ states(\'' + SINGLE.gas + '\') | float(-999) }},');
	push(lines, '"smoke":{% if is_state(\'' + SINGLE.smoke + '\',\'unavailable\') %}-1{% else %}{{ states(\'' + SINGLE.smoke + '\') | float(-999) }}{% endif %},');
	push(lines, '"person":{% if is_state(\'' + SINGLE.person + '\',\'on\') %}1{% else %}0{% endif %},');
	push(lines, '"curtain":{{ state_attr(\'' + SINGLE.curtain + '\',\'current_position\') | float(-999) | int }},');
	push(lines, '"blast":{% if is_state(\'' + SINGLE.blast + '\',\'on\') %}1{% else %}0{% endif %}');
	push(lines, '}');
	return join('', lines);
}

/* --------------------------------------------------------------------
 * 整形
 * ------------------------------------------------------------------ */

/* 温度：一位小数，整数不带 `.0`（屏上"22"比"22.0"省一格）。-999 是哨兵。 */
function temp(v) {
	if (v == null || v <= -900) return '–';
	let t = int(+(v) * 10 + 0.5);
	if (t % 10 == 0) return sprintf('%d', int(t / 10));
	return sprintf('%d.%d', int(t / 10), t % 10);
}

function intOr(v, dash) {
	if (v == null || v <= -900) return dash || '–';
	return sprintf('%d', int(v));
}

function pctOf(on, total) {
	return total > 0 ? int(on * 100 / total) : 0;
}

function build() {
	let tpl = buildTemplate();
	let d = render(tpl);
	let out = { ok: 0 };

	/* HA 挂了也要给面板一个**完整形状**：少一个字段，面板那边就是一条
	   jsonpath 取到空串，屏上是空白 —— 而空白和"没数据"读不出区别。
	   所以失败时把每一个键都填上破折号，屏上整体读作"没采到"，而不是
	   "有几格坏了"。 */
	if (d == null) {
		out.ok = 0; out.ts = '–'; out.status = tr('离线');
		let rm = {};
		for (let R in ROOMS) rm[R.key] = R.name;
		for (let i = 0; i < length(LIGHTS); i++) {
			out['l' + i + '_name'] = LIGHTS[i].name;
			out['l' + i + '_room'] = rm[LIGHTS[i].room] || '—';
			out['l' + i + '_on'] = 0;
			out['l' + i + '_pct'] = 0;
			out['l' + i + '_dim'] = LIGHTS[i].dim;
		}
		out.lights_on = 0;
		out.lights_total = length(LIGHTS);
		/* 总灯数照算：房间页那格写"亮 0/6"才是对的，"亮 0/0"看起来像
		   这个房间没有灯。 */
		for (let i = 0; i < length(ROOMS); i++) {
			let tot = 0;
			for (let j = 0; j < length(LIGHTS); j++)
				if (LIGHTS[j].room == ROOMS[i].key) tot++;
			out['r' + i + '_name'] = ROOMS[i].name;
			out['r' + i + '_temp'] = '–';
			out['r' + i + '_hum'] = '–';
			out['r' + i + '_on'] = 0;
			out['r' + i + '_total'] = tot;
		}
		for (let k in ['temp_avg','hum_avg','temp_hi','temp_hi_n','temp_lo','temp_lo_n',
		               'hum_lo','hum_lo_n','hum_hi','hum_hi_n','pm25','filter','smoke',
		               'gas','curtain','blast','doors_name','purifier','pur_mode',
		               'ac1','ac2','person'])
			out[k] = '–';
		out.pur_on = 0; out.pur_pct = 0;
		for (let i = 0; i < length(DOORS); i++) out['d' + i] = 2;
		out.doors_open = 0; out.doors_lost = 0; out.ac_any = 0;
		return out;
	}

	out.ok = 1;
	out.ts = d.ts || '–';
	out.status = '在线';

	/* --- 灯 -------------------------------------------------------
	 * 拍平成 `l0_name` / `l0_on` …：面板的 jsonpath 取数组下标能不能用
	 * 没有验证过，而 PVE 那边拍平之后 `r("v3_cpu")` 这种写法已经跑了很久。
	 * 用同一套写法，少一个"这里为什么不一样"的疑问。 */
	let roomOf = {};
	for (let R in ROOMS) roomOf[R.key] = R.name;

	let on_cnt = 0;
	for (let i = 0; i < length(LIGHTS); i++) {
		let L = LIGHTS[i];
		let st = (d.lights && d.lights[i]) ? d.lights[i] : { on: 0, pct: 0 };
		if (st.on) on_cnt++;
		out['l' + i + '_name'] = L.name;
		out['l' + i + '_room'] = roomOf[L.room] || '—';
		out['l' + i + '_on'] = st.on ? 1 : 0;
		out['l' + i + '_pct'] = st.on ? int(st.pct) : 0;
		out['l' + i + '_dim'] = L.dim;
	}
	out.lights_on = on_cnt;
	out.lights_total = length(LIGHTS);

	/* --- 房间 ----------------------------------------------------- */
	let warmest = null, coldest = null, tsum = 0, tn = 0;
	let hsum = 0, hn = 0, driest = null, dampest = null;
	for (let i = 0; i < length(ROOMS); i++) {
		let R = ROOMS[i];
		let tv = (d.temps && d.temps[i] != null) ? d.temps[i] : -999;
		let hv = (d.hums && d.hums[i] != null) ? d.hums[i] : -999;
		let on = 0, tot = 0;
		for (let j = 0; j < length(LIGHTS); j++) {
			if (LIGHTS[j].room != R.key) continue;
			tot++;
			if (out['l' + j + '_on']) on++;
		}
		out['r' + i + '_name'] = R.name;
		out['r' + i + '_temp'] = temp(tv);
		out['r' + i + '_hum'] = temp(hv);
		out['r' + i + '_on'] = on;
		out['r' + i + '_total'] = tot;
		if (tv > -900) {
			tsum += tv; tn++;
			if (warmest == null || tv > warmest.t) warmest = { t: tv, n: R.name };
			if (coldest == null || tv < coldest.t) coldest = { t: tv, n: R.name };
		}
		if (hv > -900) {
			hsum += hv; hn++;
			if (driest == null || hv < driest.h) driest = { h: hv, n: R.name };
			if (dampest == null || hv > dampest.h) dampest = { h: hv, n: R.name };
		}
	}
	out.temp_avg = tn > 0 ? temp(tsum / tn) : '–';
	out.hum_avg = hn > 0 ? temp(hsum / hn) : '–';
	out.temp_hi = warmest ? temp(warmest.t) : '–';
	out.temp_hi_n = warmest ? warmest.n : '–';
	out.temp_lo = coldest ? temp(coldest.t) : '–';
	out.temp_lo_n = coldest ? coldest.n : '–';
	out.hum_lo = driest ? temp(driest.h) : '–';
	out.hum_lo_n = driest ? driest.n : '–';
	out.hum_hi = dampest ? temp(dampest.h) : '–';
	out.hum_hi_n = dampest ? dampest.n : '–';

	/* --- 门窗 ----------------------------------------------------- */
	let open_cnt = 0, lost_cnt = 0, open_names = [];
	for (let i = 0; i < length(DOORS); i++) {
		let v = (d.doors && d.doors[i] != null) ? d.doors[i] : -1;
		if (v == 1) { open_cnt++; push(open_names, DOORS[i].name); }
		else if (v < 0) lost_cnt++;
	}
	/* 每个门窗单独给一个键：0 关 / 1 开 / 2 掉线。门窗页要逐格显示，
	   所以不能只给汇总。2 单独一类而不是并进"关"，因为探头掉线时
	   显示"关着"是最糟的降级 —— 人会以为窗是关的。 */
	for (let i = 0; i < length(DOORS); i++) {
		let v = (d.doors && d.doors[i] != null) ? d.doors[i] : -1;
		out['d' + i] = (v == 1) ? 1 : ((v == 0) ? 0 : 2);
	}
	out.doors_open = open_cnt;
	out.doors_lost = lost_cnt;
	/* 名字只留前两个：条屏那块只剩 92px，四个门名塞进去会压到 4px，
	   而 4px 的字在屏幕上的效果是"一条灰线"，不如不写。 */
	/* 名字只留前两个：条屏副行只有 112px、12px 字号，一行约 9 个汉字。
	   "卧室门、儿童房门 等4" 是 11 个字符，会被 shrink 成 10px 以下 ——
	   而 4 这个数已经写在同一格的右上角（"4 处"），副行不必再说一遍。 */
	out.doors_name = (length(open_names) == 0)
		? '全关'
		: join('、', slice(open_names, 0, 2));

	/* --- 空气 ----------------------------------------------------- */
	out.pm25 = intOr(d.pm25, '–');
	out.filter = intOr(d.filter, '–');
	out.purifier = d.pur_on ? sprintf('开 %d%%', int(d.pur_pct)) : '关';
	out.pur_on = d.pur_on ? 1 : 0;
	out.pur_pct = int(d.pur_pct);
	out.pur_mode = d.pur_mode || '—';

	let acName = { 'off': '关', 'cool': '冷', 'heat': '暖', 'dry': '干', 'fan_only': '风', 'auto': '自动' };
	out.ac1 = sprintf('%s %d°', acName[d.ac1] || d.ac1 || '—', int(d.ac1_t));
	out.ac2 = sprintf('%s %d°', acName[d.ac2] || d.ac2 || '—', int(d.ac2_t));
	out.ac_any = (d.ac1 != 'off' || d.ac2 != 'off') ? 1 : 0;

	out.gas = intOr(d.gas, '–');
	out.smoke = (d.smoke < 0) ? '掉线' : intOr(d.smoke, '–');
	out.person = d.person ? '有人' : '无人';
	out.curtain = (d.curtain <= -900) ? '–' : sprintf('%d%%', int(d.curtain));
	out.blast = d.blast ? '吹风' : '关';

	return out;
}

printf('%J\n', build());
