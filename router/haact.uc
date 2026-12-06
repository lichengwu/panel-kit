#!/usr/bin/ucode
'use strict';

/*
 * haact.uc - 面板的**写**通道：往 Home Assistant 发一个动作。
 *
 *   GET /cgi-bin/haact.cgi?act=screenoff
 *     返回 {"ok":1,"act":"screenoff","n":2}
 *
 * 为什么需要它
 * ------------
 * 读一直是路由器代取的（`hapanel.uc` 一次模板渲染喂 40 个字段），但"写"
 * 之前没有通道：Companion 的 `conn-ha` 走 WebSocket，能开能关，**唯独没
 * 有条件分支**。而 2026-11-29 要做的这件事恰好是"只在 K3 进关屏时才关灯"，
 * 判断必须落在能 if 的地方。
 *
 * 那把 if 放到哪儿？只有三个候选：
 *
 *   ① Mac 上的脚本直接打 HA      → 需要把长期令牌复制一份到 Mac。
 *      `hapanel.uc` 头注里写过为什么不下发：这个令牌等于整台 HA 的读写
 *      钥匙，而面板机是家里最常被折腾的一台机器。
 *   ② 在 HA 里建一个 webhook/自动化 → 判断还是得靠别处告诉它"现在是关屏"，
 *      多一个要维护的自动化，还多一条跨系统的隐形依赖。
 *   ③ **在这儿开一个只做一件事的端点** → 选它。令牌原地不动，判断在
 *      Mac 的脚本里（它读得到面板变量），路由器只负责"照着做"。
 *
 * 为什么是白名单而不是 `?entity=...&service=turn_off`
 * -------------------------------------------------
 * 那样这个端点就等于"任何人可以让家里任何设备做任何事"，而它挂在
 * `/cgi-bin` 上、连密码都没有。现在它能做的只有一件事：关掉下面那两盏。
 * 传错了参数什么也不会发生——这是这个设计唯一要守的边界。
 *
 * 为什么照旧用 GET
 * ----------------
 * 同 `clashset.uc`：面板侧只有 `get` 一种动作，链路出问题时浏览器打开
 * 同一个 URL 就能复现。关灯是幂等的，重复调用无害。
 *
 * 令牌：/etc/ha-panel.conf，600 权限，一行 `HA_TOKEN=<长期令牌>`。
 * 这个文件进版本库，令牌不进。
 *
 * 写端点鉴权：GET /cgi-bin/haact.cgi?act=screenoff&k=<PANEL_WRITE_KEY>。
 * 口令在 /etc/panel-kit.conf；未配置时拒绝（fail-closed）。LAN 不是信任
 * 边界：任何网页都能用 <img> 触发一个无鉴权的 GET 写端点。
 */

import * as fs from 'fs';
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

const HA = confVal('HA_BASE') || '';
const CONF = '/etc/ha-panel.conf';
const REQ = '/tmp/haact-req.json';

/*
 * 白名单。键是 URL 里的 `act`，值是"关哪几盏"。
 *
 * 实体 id 写死而不是按房间查：`area_entities()` 会把网关指示灯、插座
 * 指示灯一起算进来（一个房间可能挂了 7 个），"关掉某个房间的灯"会顺手灭掉一堆
 * 不该灭的东西。哪盏是"桌上的灯"是人的判断，只能手写——`hapanel.uc`
 * 的白名单也是同一个理由。
 *
 * Skydimo 那条**不在这里**：它在本机串口上，面板的 skydimo 模块有
 * 本地 HTTP 口，Windows 一样的往返没必要绕到 HA。
 */
const ACTIONS = {
	screenoff: {
		note: 'K3 息屏：桌上还亮着的两盏一起灭',
		service: 'light/turn_off',
		entities: (() => {
			/* 实体表外置（设备指纹不入库），同 hapanel.uc 读同一份文件 */
			let raw = fs.readfile('/etc/ha-entities.json');
			let d = raw ? json(raw) : null;
			return (d && d.screenoff) || [];
		})()
	}
};

function token() {
	/* 逐行解析，和 `hapanel.uc` 的 `readConf()` 同一套写法。
	 * **不要图省事写成 `/HA_TOKEN=([^\s]+)/`**：ucode 的字符类在长串上
	 * 会在 19 个字符处停下（实测），拿到的令牌是半截，HA 回 401 ——
	 * 而 401 在面板上只表现成"灯没灭"，看起来像脚本没跑。 */
	let s = fs.readfile(CONF);
	if (!s) return null;
	for (let line in split(s, '\n')) {
		let m = match(line, /^HA_TOKEN=(.*)$/);
		if (m) return trim(m[1]);
	}
	return null;
}

function qparam(name) {
	let q = getenv('QUERY_STRING') || '';
	let kv = split(q, '&');
	for (let i = 0; i < length(kv); i++) {
		let p = split(kv[i], '=');
		if (p[0] == name) return p[1];
	}
	return null;
}

function done(obj) {
	print(sprintf('%J\n', obj));
	exit(0);
}

let act = qparam('act');
if (act == null || !length(act))
	done({ ok: 0, err: 'missing act', acts: keys(ACTIONS) });

let spec = ACTIONS[act];
if (!spec)
	done({ ok: 0, err: 'unknown act: ' + act, acts: keys(ACTIONS) });

/* 写端点鉴权：未配置口令时拒绝，不是放行。 */
let wkey = confVal('PANEL_WRITE_KEY');
if (!wkey)
	done({ ok: 0, err: 'PANEL_WRITE_KEY not configured' });
if (qparam('k') != wkey)
	done({ ok: 0, err: 'bad write key' });

let t = token();
if (!t)
	done({ ok: 0, err: 'no HA_TOKEN in ' + CONF });

/* 实体列表走文件，不走命令行：`-d` 里的引号在 shell 里要转两次，
 * 而这条链一旦坏了，屏上只会表现成"灯没灭"，没有任何报错。 */
if (fs.writefile(REQ, sprintf('%J', { entity_id: spec.entities })) === false)
	done({ ok: 0, err: 'cannot write ' + REQ });

let cf = curlConf([
	'header = "Authorization: Bearer ' + confEsc(t) + '"',
	'header = "Content-Type: application/json"'
]);
if (!cf)
	done({ ok: 0, err: 'cannot create curl config' });

let p = fs.popen(sprintf(
	'curl -s -o /dev/null -w "%%{http_code}" -m 6 -X POST -K %s ' +
	'--data-binary @%s %s/api/services/%s',
	cf, REQ, shq(HA), spec.service));
let code = trim(p.read('all') || '0');
p.close();
fs.unlink(cf);

/* HA 的服务调用成功返回 200。这里只报"HA 收下了"，不报"灯真的灭了"——
 * 要确认后者得再拉一次 states，多 30ms 和一次可能失败的请求，
 * 而面板的息屏不等这个结果。 */
done({ ok: code == '200' ? 1 : 0, act: act, n: length(spec.entities), code: int(code || 0) });
