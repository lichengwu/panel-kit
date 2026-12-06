#!/usr/bin/ucode
'use strict';

/*
 * clashset.uc - 面板上点一个节点，就把它切成当前出口。
 *
 *   GET /cgi-bin/clashset.cgi?i=11
 *     i = Proxy 组成员的下标（和 clashpanel.uc 输出的 n00..n39 是同一套下标）
 *   返回 {"ok":1,"i":11} 或 {"ok":0,"err":"..."}
 *
 * 为什么按**下标**切，不按名字切
 * ------------------------------
 * 节点名长这样：`中国香港-HK-2-AT-流量倍率:0.7`。要塞进 URL 得先 URL 编码，
 * 而面板上的 Companion 表达式**没有** urlencode 函数，只能自己拼；
 * 一旦名字里有空格、`:`、`/`（服务商随时可能改），拼出来的 URL 就错，
 * 而且错得很安静——请求 404，屏幕上看不出发生了什么。
 *
 * 下标是纯数字，另一个端点（clashpanel.uc）刚把这个数组吐给面板，
 * 两边读的是同一份 `Proxy.all`。中间订阅一更新，两边会同时看到新顺序，
 * 不存在"面板上是第 12 个、后台是第 13 个"的偏移。
 *
 * 为什么写操作走 GET 而不是 PUT
 * ----------------------------
 * Companion 的 generic-http 连接只封装了 `get` 一个动作（见 panel/core/actions.py）。
 * 要发 PUT 得在面板侧另建一种动作、另配一个连接，而这条链路一旦坏了就
 * 完全没有排查手段——面板上只能看出"点了没反应"。
 * 把写操作收在路由器本机上，面板始终只发最普通的一个 GET：
 * 出问题用浏览器打开同一个 URL 就能复现，curl 一行就能验证。
 * 副作用幂等（重复切同一个节点无害），不存在"GET 不该改状态"的实际风险。
 * 但 GET 写意味着任何网页都能用 <img> 触发它，所以写端点要带共享口令
 * `k=`（路由器 /etc/panel-kit.conf 的 PANEL_WRITE_KEY，面板侧 site.json
 * router.write_key）。未配置时拒绝服务（fail-closed），不是放行。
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
const GROUP = 'Proxy';
const ACK = '/tmp/clashset.ack';
const BODY = '/tmp/clashset.body';

/* 与 clashpanel.uc 的 SLOTS 一致。超出的下标一律拒绝，不让面板把一个
 * 构建期的格子点到一个不存在的节点上。 */
const SLOTS = 40;

/* 环境绑定从 /etc/panel-kit.conf 读（KEY=VALUE，600），不写死在代码里。 */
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

function qparam(name) {
	let q = getenv('QUERY_STRING') || '';
	let kv = split(q, '&');
	for (let i = 0; i < length(kv); i++) {
		let p = split(kv[i], '=');
		if (p[0] == name) return p[1];
	}
	return null;
}

/* 切换本身。返回 HTTP 状态码：204 = 成功（mihomo 不返回 body）。 */
function putNode(name) {
	/* 有空格和中文的名字直接塞进 -d 的引号里会被 shell 吃掉，
	 * 走文件最稳，也省得考虑转义。 */
	let okw = fs.writefile(BODY, sprintf('%J', { name: name }));
	if (okw === false) return -1;
	let lines = ['header = "Content-Type: application/json"'];
	if (SECRET) push(lines, 'header = "Authorization: Bearer ' + confEsc(SECRET) + '"');
	let cf = curlConf(lines);
	if (!cf) return -1;
	let p = fs.popen(sprintf(
		'curl -s -o /dev/null -w "%%{http_code}" -m 6 -X PUT -K %s '
		+ '-d @%s "%s/proxies/%s"', cf, BODY, API, GROUP));
	let code = trim(p.read('all') || '0');
	p.close();
	fs.unlink(cf);
	return int(code || -1);
}

function ack(obj) {
	try { fs.writefile(ACK, sprintf('%J', obj)); } catch (e) { }
}

function done(ok, extra) {
	/* t 是给面板判"这是刚才那次操作吗"用的：超过 60 秒就不显示了，
	 * 否则一句话会永远赖在屏幕上，下次看到它早不是"刚才那回事"。 */
	let o = { ok: ok ? 1 : 0, t: time() };
	let k = keys(extra);
	for (let i = 0; i < length(k); i++) o[k[i]] = extra[k[i]];
	ack(o);
	print(sprintf('%J\n', o));
	exit(0);
}

let si = qparam('i');
if (si == null || !length(si) || !match(si, /^[0-9]+$/))
	done(0, { err: '缺少或非法的 i 参数' });

let idx = int(si);
if (idx >= SLOTS)
	done(0, { i: idx, err: sprintf('下标 %d 超出槽位上限 %d', idx, SLOTS) });

/* 写端点鉴权：LAN 不是信任边界（客人 WiFi、被入侵的 IoT、主人浏览器里
 * 的任意网页）。未配置口令时拒绝，不是放行。 */
let wkey = confVal('PANEL_WRITE_KEY');
if (!wkey)
	done(0, { err: '服务端未配置 PANEL_WRITE_KEY' });
if (qparam('k') != wkey)
	done(0, { err: '写口令不正确' });

let proxies = api('proxies');
if (!proxies)
	done(0, { i: idx, err: 'mihomo 无响应' });

let px = proxies.proxies || {};
let sel = px[GROUP] || {};
if (!sel.all)
	done(0, { i: idx, err: sprintf('没有策略组 %s', GROUP) });
if (sel.type != 'Selector')
	done(0, { i: idx, err: sprintf('%s 是 %s，不支持手动选', GROUP, sel.type) });

let all = sel.all;
if (idx >= length(all))
	done(0, { i: idx, err: sprintf('下标 %d 超过成员数 %d', idx, length(all)) });

let name = all[idx];
let code = putNode(name);
/* 204 No Content 是 mihomo 的成功返回；200 也认，别的都当失败。 */
if (code != 204 && code != 200)
	done(0, { i: idx, err: sprintf('mihomo 返回 %d', code) });

done(1, { i: idx });
