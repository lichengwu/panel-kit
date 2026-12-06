#!/usr/bin/ucode
'use strict';

/*
 * clashpanel.uc - 把 mihomo 的 REST 接口压成面板要的字段。
 *
 * 为什么不在面板侧直接读 mihomo：
 *   1. mihomo 要 Bearer 认证，Companion 的 generic-http 连接只能配一个静态头，
 *      把密钥写进面板配置，换订阅/换设备就得改一次；
 *   2. /traffic 是 SSE 长连接，Companion 的 http 动作拿不了；
 *   3. 速率要靠两次采样差分，这个状态得存在某个地方——存在本机最省事。
 *
 * 所以这里做的是"边缘聚合"：一次 CGI 调用、一个扁平 JSON、面板直接抄。
 * 前提是 OpenClash 的 external-controller 监听在 0.0.0.0（旁路由上已经是）。
 *
 * 归零与异常
 * ----------
 * 差分的状态存在 /tmp（tmpfs，重启就没了）。第一次调用、进程重启、
 * 计数器回绕，都会让 diff 变成负数或巨大值。三种都按 0 处理，
 * 宁可少报一秒的速率，也不要突然在屏幕上打出一个 4EB/s。
 */

import * as fs from 'fs';

const API = 'http://127.0.0.1:9090';
/* Secret resolution: explicit CLASH_SECRET in /etc/panel-kit.conf wins;
 * otherwise read the config the RUNNING core uses (-f in /proc/<pid>/cmdline;
 * OpenClash installs vary: config.yaml / lite.yaml / ...), then the
 * conventional config.yaml. Empty when mihomo has no secret. */
const SECRET = (() => {
	let conf = fs.readfile('/etc/panel-kit.conf');
	if (conf) for (let line in split(conf, '\n')) {
		let m = match(line, /^CLASH_SECRET=(.*)$/);
		if (m && trim(m[1])) return trim(m[1]);
	}
	let paths = [];
	let pp = fs.popen('pidof clash');
	let pid = trim(pp.read('all') || '');
	pp.close();
	if (pid) {
		let cl = fs.readfile(sprintf('/proc/%s/cmdline', split(pid, ' ')[0]));
		if (cl) {
			let args = split(cl, '\0');
			for (let i = 0; i < length(args) - 1; i++)
				if (args[i] == '-f') push(paths, args[i + 1]);
		}
	}
	push(paths, '/etc/openclash/config.yaml');
	for (let p in paths) {
		let body = fs.readfile(p);
		if (!body) continue;
		let m = match(body, /secret:[ \t]*["']?([^"'\n]+)/);
		if (m) return m[1];
	}
	return '';
})();
const STATE = '/tmp/clashpanel.state';
const ACK = '/tmp/clashset.ack';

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

/*
 * 节点槽位数 = 面板上节点列表的格子数。
 *
 * 2026-10-30：面板上已经没有节点列表了（CLASH 并成 NET 的第 5 页，只留了
 * 总览那一页，切节点改在 OpenClash 面板里做）。这份 n00..n39 的平铺字段
 * 仍然生成，两个原因：
 *   1. clashset.cgi 的 ack 存的是**下标**，回显"已切 XX"要靠这里把下标翻成名字；
 *   2. 哪天想恢复节点页，两端不用同时改。
 * 代价是每次 CGI 多格式化 40 个字段（微秒级），换取的是"删了以后想加回来
 * 得同时改三个文件"这件事不发生。
 */
const SLOTS = 40;

/* 区域前缀 → 两字母代码。节点名是"区域-机房-编号-流量倍率:0.7"这种形状，
 * 112px 的格子里塞不下全名，得压成 "HK-2-AT" 这样。表里没有的区域退回
 * 原文前 4 个字符，宁可难看也不要空。 */
const REGION = {
	'中国香港': 'HK', '中国台湾': 'TW', '中国澳门': 'MO', '中国': 'CN',
	'香港': 'HK', '台湾': 'TW', '澳门': 'MO',
	'日本': 'JP', '韩国': 'KR', '新加坡': 'SG', '马来西亚': 'MY',
	'泰国': 'TH', '越南': 'VN', '菲律宾': 'PH', '印度': 'IN',
	'印度尼西亚': 'ID', '柬埔寨': 'KH', '巴基斯坦': 'PK',
	'美国': 'US', '加拿大': 'CA', '墨西哥': 'MX', '巴西': 'BR',
	'阿根廷': 'AR', '智利': 'CL', '哥伦比亚': 'CO', '秘鲁': 'PE',
	'英国': 'UK', '德国': 'DE', '法国': 'FR', '荷兰': 'NL',
	'比利时': 'BE', '瑞士': 'CH', '奥地利': 'AT', '爱尔兰': 'IE',
	'瑞典': 'SE', '挪威': 'NO', '芬兰': 'FI', '丹麦': 'DK',
	'波兰': 'PL', '捷克': 'CZ', '匈牙利': 'HU', '罗马尼亚': 'RO',
	'西班牙': 'ES', '意大利': 'IT', '葡萄牙': 'PT', '希腊': 'GR',
	'俄罗斯': 'RU', '乌克兰': 'UA', '立陶宛': 'LT', '拉脱维亚': 'LV',
	'爱沙尼亚': 'EE', '土耳其': 'TR', '阿联酋': 'AE', '以色列': 'IL',
	'沙特阿拉伯': 'SA', '南非': 'ZA', '埃及': 'EG', '尼日利亚': 'NG',
	'澳大利亚': 'AU', '新西兰': 'NZ'
};

function api(path) {
	let lines = [];
	if (SECRET) push(lines, 'header = "Authorization: Bearer ' + confEsc(SECRET) + '"');
	let cf = curlConf(lines);
	if (!cf) return null;
	let p = fs.popen(sprintf('curl -s -m 3 -K %s "%s/%s"', cf, API, path));
	let t = p.read('all');
	p.close();
	fs.unlink(cf);
	if (!t || length(t) < 2) return null;
	try { return json(t); } catch (e) { return null; }
}

function oneDp(value, unit) {
	let t = int(value * 10 / unit);
	return sprintf('%d.%d', int(t / 10), t % 10);
}

function human(bps) {
	bps = int(bps || 0);
	if (bps <= 0) return '0';
	if (bps >= 1000000000) return oneDp(bps, 1000000000) + 'G';
	if (bps >= 1000000)    return oneDp(bps, 1000000) + 'M';
	if (bps >= 1000)       return sprintf('%dK', int(bps / 1000));
	return sprintf('%dB', bps);
}

function clip(s, n) {
	s = s || '';
	return (length(s) <= n) ? s : substr(s, 0, n - 1) + '…';
}

/*
 * clash 进程的常驻内存，单位 MB。
 *
 * 不能用 `ps ... | awk '{print $6}'`：BusyBox 的 ps 默认只输出
 * PID USER VSZ STAT COMMAND —— 没有 RSS 那一列，取第 6 列会拿到 COMMAND，
 * int() 之后变成 NaN，屏幕上显示 "NaN"。
 *
 * 也不能用 `pgrep -f /etc/openclash/clash`：它会把执行这条命令的 shell
 * 自己一起匹配进来（命令行里含同样的字符串），拿到的往往是那个 800KB 的壳。
 * `pidof clash` 认的是进程名，干净。
 */
function rssMb() {
	let p = fs.popen('pidof clash');
	let txt = p.read('all');
	p.close();
	let pid = trim(txt || '');
	if (!length(pid)) return 0;
	/* pidof 可能回多个 pid，取第一个 */
	pid = split(pid, ' ')[0];
	let st = fs.readfile(sprintf('/proc/%s/status', pid));
	if (!st) return 0;
	let m = match(st, /VmRSS:[ \t]+([0-9]+) kB/);
	if (!m) return 0;
	return int(int(m[1]) / 1024);
}

/*
 * 节点名 → { tag, short, cost }
 *
 * 输入：中国香港-HK-2-AT-流量倍率:0.7
 * 输出：tag=HK short=HK-2-AT cost=0.7x
 *
 * 两个细节：
 *   * "流量倍率" 那截一定在尾部，先砍掉再切分隔符，否则 "0.7" 会被当成
 *     机房编号，页面上出现 "HK-2-1.0" 这种看不懂的尾巴；
 *   * 区域已经是两字母代码时不要再加一遍前缀（荷兰-NL-4 → NL-4，不是 NL-NL-4）。
 *
 * 面板上的表达式没有字符串查找函数，这类"切名字"的事只能在这里做完。
 */
function parseNode(name) {
	let base = name || '';
	let cost = '';
	let m = match(base, /^(.*)-流量倍率[:：][ \t]*([0-9.]+).*$/);
	if (m) {
		base = m[1];
		if (length(m[2])) cost = m[2] + 'x';
	}
	/* 尾部可能剩一个 '-'。这里**不能**用 `^(.*?)-?流量倍率` 这种写法：
	 * ucode 的正则把惰性组一直吃到分隔符上，`-?` 只能匹配空，
	 * 于是 "中国香港-HK-1" 会变成 "中国香港-HK-1-"，最后显示成 "HK-1-"。
	 * 实测确认过（见 commit message），不是推测。 */
	while (substr(base, length(base) - 1, 1) == '-') base = substr(base, 0, length(base) - 1);
	let parts = split(base, '-');
	let region = parts[0] || '';
	let tag = REGION[region] || substr(region, 0, 4);
	let rest = slice(parts, 1);
	/* ucode 的 join 是 join(分隔符, 数组)，和 JS 的 arr.join(sep) 反着来。
	 * 写成 join(rest, '-') 不报错，静默返回 null，最后整格只剩一个区域码
	 * ——"荷兰-NL-4" 显示成 "NL"，看着像名字被截断了。 */
	let short = join('-', rest);
	let label = short;
	if (!length(short) || rest[0] != tag) label = length(short) ? tag + '-' + short : tag;
	return { tag: tag, short: label, cost: cost };
}

/* 最近一次测速的延迟。mihomo 每 5 分钟跑一次 url-test，这里读的是缓存，
 * 不是实时 ping —— 面板上标 ms 但别指望它和"我现在点下去快不快"完全一致。 */
function delayText(o) {
	if (!o) return '–';
	if (o.alive === false) return '×';
	let h = o.history;
	if ((!h || !length(h)) && o.extra) {
		/* 变量不能叫 keys —— 会把内置函数 keys() 一起遮蔽掉，报的是
		 * "Can't access lexical declaration 'keys' before initialization"，
		 * 看着像用了未定义的变量，其实是自己把自己的函数名占了。 */
		let ek = keys(o.extra);
		for (let i = 0; i < length(ek); i++) {
			let e = o.extra[ek[i]];
			if (e && e.history && length(e.history)) { h = e.history; break; }
		}
	}
	if (!h || !length(h)) return '–';
	let d = int(h[length(h) - 1].delay || 0);
	if (d <= 0) return '×';
	/* 超过 1 秒改用秒。不是为了好看：112px 的格子放 "1086ms" 会被
	 * fontsizeAllowShrink 压到 28px，而旁边那格 "92ms" 是 38px ——
	 * 一排数字大小不一，扫起来很乱。压成 4 个字符就齐了。 */
	if (d >= 1000) return oneDp(d, 1000) + 's';
	return sprintf('%dms', d);
}

/* 把 "JP-TY-3-2" 这种长标签从**最接近中间**的那个 '-' 处折成两行。
 *
 * 总览那格的出口名是两行大字（26px），9 个字符一行放不下，渲染器会自己
 * 在最后一个 '-' 处断开，得到 "JP-TY-3-" / "2" —— 断在倒数第二位，看着
 * 像名字被截断了。挑中间那个 '-' 断，得到 "JP-TY" / "3-2"，两边长度接近，
 * 一眼就看得出是有意折行。
 */
function splitLabel(s) {
	s = s || '';
	let n = length(s);
	if (n <= 7) return s;
	let mid = int(n / 2);
	let best = -1, bestoff = 999;
	for (let i = 1; i < n - 1; i++) {
		if (substr(s, i, 1) != '-') continue;
		let off = (i > mid) ? i - mid : mid - i;
		if (off < bestoff) { bestoff = off; best = i; }
	}
	if (best < 0) return s;
	return substr(s, 0, best) + '\n' + substr(s, best + 1);
}

function off() {
	return {
		status: 'OFFLINE', mode: '–', node: '–', group: '–',
		nodes: 0, down: '0', up: '0', conns: 0, mem: 0,
		total_down: '–', total_up: '–', version: '–', rules: 0,
		node_exit: '–', node_total: 0, node_listed: 0, node_more: 0,
		ack: '', ack_age: 9999
	};
}

let cfg = api('configs');
let proxies = api('proxies');
let conns = api('connections');

if (!cfg || !proxies) {
	print(sprintf('%J\n', off()));
	exit(0);
}

/* --- 速率：两次采样差分 ------------------------------------------------ */
let down_bps = 0, up_bps = 0;
let now = time();
let prev = null;
try { prev = json(fs.readfile(STATE)); } catch (e) { prev = null; }

let dTotal = int(conns.downloadTotal || 0);
let uTotal = int(conns.uploadTotal || 0);
let dt = (prev && prev.t) ? (now - prev.t) : -1;

if (prev && dt > 0) {
	let dd = dTotal - int(prev.d || 0);
	let du = uTotal - int(prev.u || 0);
	/* 计数器回绕 / 进程重启：差值不可能是负的，也不该超过 10 Gbps */
	if (dd >= 0 && dd < 1250000000 * dt) down_bps = int(dd / dt);
	if (du >= 0 && du < 1250000000 * dt) up_bps = int(du / dt);
	fs.writefile(STATE, sprintf('%J', { t: now, d: dTotal, u: uTotal,
		db: down_bps, ub: up_bps }));
} else if (prev && dt == 0) {
	/* 同一秒内的第二次调用（点节点会立刻刷一次，紧跟在 10 秒轮询后面）。
	 * 这时 dt=0，算出来会是 0/0，屏幕上那两个数就在手指底下掉到零。
	 * 沿用上一次算好的速率，并且**不覆盖**状态文件——覆盖了基线就断了，
	 * 下一个整秒的差值会变成"这两次调用之间的几十毫秒"，速率虚高好几倍。 */
	down_bps = int(prev.db || 0);
	up_bps = int(prev.ub || 0);
} else if (!prev) {
	fs.writefile(STATE, sprintf('%J', { t: now, d: dTotal, u: uTotal,
		db: 0, ub: 0 }));
}

/* --- 当前出口 ----------------------------------------------------------
 *
 * 口径改过一次，原因值得记：
 *   原来只读 GLOBAL.now / Auto.now，而 GLOBAL 在 rule 模式下永远是 DIRECT，
 *   于是"当前出口"实际一直显示 Auto 自动选中的那个。手动把 Proxy 组切到
 *   某个具体节点之后，总览还是不跟着变 —— 看起来像"点了没用"。
 *
 * 真实链路是：规则(410 条) → Proxy(Selector) → Auto(URLTest) → 具体节点。
 * 所以要看 Proxy.now：它本身是策略组就跟进一层取组内选中项，
 * 是具体节点就直接用，并标明"手动"。
 */
let px = proxies.proxies || {};
let sel = px['Proxy'] || {};
let curName = sel.now || '';
let curObj = px[curName] || {};
let nodeExit = curName;
let groupLabel = '手动';
if (curName && curObj.all) {
	groupLabel = curName;
	nodeExit = curObj.now || curName;
} else if (!length(curName)) {
	groupLabel = '–';
	nodeExit = '–';
}

let rules = 0;
let rl = api('rules');
if (rl && rl.rules) rules = length(rl.rules);

let ver = api('version') || {};

/* 出口名。
 *
 * 带 "流量倍率" 后缀的名字（`日本-TY-4-AT-流量倍率:0.6`）走一遍压缩，
 * 得到 `JP-TY-4-AT` —— 又短又能认。不带后缀的（策略组自己的名字，
 * 比如 `Smart - Select`）原样截断：硬套压缩逻辑会切出 `Smart- Select`
 * 这种怪东西。
 *
 * 注意 ucode 的 length() 数的是**字节**，一个汉字 3 个。所以这里的 16
 * 对中文名只够 5 个字，压缩那一步因此不是可选项。
 */
let exitLabel = clip(nodeExit, 16);
if (match(nodeExit, /流量倍率/)) exitLabel = splitLabel(parseNode(nodeExit).short);

let lt = localtime(now);
let out = {
	status: 'RUNNING',
	/* 面板的 K2 条屏只回答一件事："这些数是不是旧的"。所以每个端点都吐一个
	 * 本地时刻，和 netpanel.cgi 的 ts 同格式。没有它，这一页只能显示主路由
	 * 的采样时刻——旁路由停了 3 分钟，屏上仍会写"刚采过"。 */
	ts: sprintf('%02d:%02d:%02d', lt.hour, lt.min, lt.sec),
	mode: cfg.mode || '–',
	node: exitLabel,
	group: groupLabel,
	node_exit: exitLabel,
	nodes: length(sel.all || []),
	rules: rules,
	down: human(down_bps),
	up: human(up_bps),
	down_bps: down_bps,
	up_bps: up_bps,
	conns: length(conns.connections || []),
	mem: rssMb(),
	total_down: human(int(dTotal)),
	total_up: human(int(uTotal)),
	version: clip(ver.version || '–', 18)
};

/* --- 节点列表：定长 SLOTS 个槽位 ---------------------------------------
 *
 * 为什么定长而不是"有多少给多少"：面板的格子是构建期生成的（节点页还在的
 * 时候一页 10 格、4 页共 40 格）。按实际节点数输出，订阅一升级（37 → 45）
 * 那几格就永远读不到数据，而且不报错，只是空着。定长 + 空槽位给空串，
 * 最坏是多几格暗格，好过多出来的节点静默消失。
 *
 * 为什么顺序就是 Proxy.all 的顺序、不按延迟排序：clashset.cgi 按下标定位
 * （?i=12），ack 也按下标回显名字。排序会让"面板第 12 格"和"mihomo 第 12 个"
 * 错开，两边是两个进程、两次请求，中间订阅一更新就切错节点。不排序 →
 * 下标天然稳定。代价是不能按速度排，但每格都带延迟数字，扫一眼也能挑。
 */
let all = sel.all || [];

/* 当前出口在第几个槽位。-1 = 没对上（选的是策略组自己的名字，不在成员表里）。 */
let curIdx = -1;
for (let i = 0; i < length(all); i++) {
	if (all[i] == curName) { curIdx = i; break; }
}

/*
 * 当前那一格：名字不动，把**副行**（第三行，平时是流量倍率）换成"当前"。
 *
 * 为什么不靠面板的反馈去加描边或换底色：试过了，六轮真机实验的结论是
 * 反馈（feedback）的表达式沙箱只认「一个变量 == 一个常量」，
 *
 *     $(custom:x) == 'literal'             ✓ 有效
 *     A == 1 && B == 2                     ✗ 静默失效
 *     A == 1 ? (B == 2) : false            ✗
 *     concat(A, B) == 'truetrue'           ✗
 *     jsonpath($(custom:raw), "$.k") == 1  ✗
 *     往变量里写一个标量（http / 内部动作两条路都试了）  ✗ 变量停在默认值
 *
 * 全是"不报错、不变色"，查起来极费劲。而"当前是哪个"上游本来就知道，
 * 直接写在字符串里，零依赖、四套主题下都看得见。
 *
 * 为什么写在副行而不是名字前面加个 "▸"：试过加三角，能显示，但名字多一个
 * 字符就会触发 fontsizeAllowShrink，那一格的字体比别人小一号，一排看过去
 * 反而更乱。副行是"补充说明"的位置，"当前"两个字放这儿正合适。
 * 代价是这一格看不到流量倍率——对唯一一个正在用的节点，这个交换划算。
 */
for (let i = 0; i < SLOTS; i++) {
	let k = sprintf('n%02d', i);
	let nm = all[i];
	let isCur = (i == curIdx);
	if (!nm) {
		out[k + '_name'] = '';
		out[k + '_ms'] = '';
		out[k + '_cost'] = '';
		out[k + '_cur'] = 0;
		out[k + '_alive'] = 0;
		continue;
	}
	let o = px[nm] || {};
	let isGroup = (o.all != null);
	if (isGroup) {
		out[k + '_name'] = clip(uc(nm), 8);
		out[k + '_ms'] = '自动';
		out[k + '_cost'] = isCur ? '当前' : '';
		out[k + '_alive'] = 1;
	} else {
		let p = parseNode(nm);
		out[k + '_name'] = p.short;
		out[k + '_ms'] = delayText(o);
		out[k + '_cost'] = isCur ? '当前' : p.cost;
		out[k + '_alive'] = (o.alive === false) ? 0 : 1;
	}
	out[k + '_cur'] = isCur ? 1 : 0;
}

out['node_total'] = length(all);
out['node_listed'] = (length(all) < SLOTS) ? length(all) : SLOTS;
out['node_more'] = (length(all) > SLOTS) ? length(all) - SLOTS : 0;
/* 留个数字方便排查：-1 表示"当前出口不在成员表里"（选的是策略组自己的名字）。 */
out['node_cur'] = curIdx;

/* --- 上一次手动切换的结果 ---------------------------------------------
 *
 * clashset.cgi 把结果写在这里（只是 {ok, i, t}），这里读出来翻成人话。
 * 为什么 ack 里存下标而不是名字：两边的"名字"表示法不一样（那边是全名，
 * 这边是压缩后的 "HK-2-AT"），存下标就不用把 parseNode 复制一份过来，
 * 而且下标天然对应这一轮刚生成的槽位。
 */
let ack = '';
let ackAge = 9999;
try {
	let a = json(fs.readfile(ACK));
	if (a && a.t) {
		let age = now - int(a.t);
		if (age >= 0 && age < 3600) {
			ackAge = age;
			if (a.ok) {
				let lbl = out[sprintf('n%02d_name', int(a.i))] || '';
				ack = length(lbl) ? sprintf('已切 %s', lbl) : '已切换';
			} else {
				ack = '切换失败';
			}
		}
	}
} catch (e) { }
/* 不做截断：ucode 的 length() 数字节，"已切 JP-TY-4-AT" 看着 15 个字，
 * 实际 20 字节，按 16 截会变成 "已切 JP-TY-4-…"。屏幕那头是会自动缩字
 * 的 text 图层，交给它去塞，比在这里猜宽度靠谱。 */
out['ack'] = ack;
out['ack_age'] = ackAge;

print(sprintf('%J\n', out));
