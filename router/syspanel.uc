/* syspanel.uc — 自检端点：面板数据链自己的健康，一次拉全。
 *
 * 回答三个问题：
 *   1. 四个 CGI 端点活不活、多久应答（netpanel/pvepanel/hapanel/naspanel）
 *   2. 下游服务通不通（PVE / fnOS / 群晖 / 旁路由 / HA）
 *   3. 路由本身怎么样（load / 内存 / 温度 / 运行时长）
 *
 * 探活全是只读 HTTP，不碰任何设备状态。netpanel 的响应体顺手解析出
 * 路由硬件指标 —— 它本来就是 CPU/内存/温度的权威来源，不重复采。
 */
'use strict';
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


function now() {
	let p = fs.popen("date '+%m-%d %H:%M:%S'");
	let t = p.read('all');
	p.close();
	return t ? replace(t, "\n", '') : '–';
}


function fetch_raw(cmd, limit) {
	let p = fs.popen(cmd);
	let t = p.read('all');
	p.close();
	if (length(t) > (limit || 262144))
		t = substr(t, 0, limit || 262144);
	return t;
}

/* 探活一次：返回 [http_code, ms]。curl 的 -w 输出 "code time"。 */
function probe(url, timeout, extra) {
	let out = fetch_raw(sprintf(
		"curl %s -o /dev/null -s -m %d -w '%%{http_code} %%{time_total}' '%s'",
		extra || '', timeout, url));
	let m = match(trim(out), /^(\d+) ([0-9.]+)$/);
	if (!m) return null;
	return { code: +m[1], ms: sprintf('%.0f', +m[2] * 1000) };
}

/* CGI 探活并把响应体里的 status/ts 顺出来 —— 端点活着但数据死了
 * （上游 OFFLINE）是两种病，状态码看不出来，得看 body。 */
function probe_cgi(name, url, timeout) {
	let r = { code: 0, ms: null, status: null, ts: null };
	let t0 = time();
	let body = fetch_raw(sprintf("curl -s -m %d -w '\n%%{http_code}' \"%s\"", timeout, url));
	r.ms = sprintf('%.0f', (time() - t0) * 1000);
	let m = match(trim(body), /([0-9]{3})$/);
	if (m) {
		r.code = +m[1];
		body = substr(body, 0, length(body) - length(m[0]));
	}
	m = match(trim(body), /"status": ?"([^"]+)"/);
	if (m) r.status = m[1];
	let mt = match(body, /"ts": ?"?([0-9: -]+)"?/);
	if (mt) r.ts = mt[1];
	if (r.code == 404) r.status = 'NOEND';
	return r;
}

function line(v) {
	/* /proc 第一行小工具 */
	let p = fs.open(v, 'r');
	if (!p) return '';
	let t = p.read('line');
	p.close();
	return t;
}

/* ---------------- 路由自身 ---------------- */
function router_self(out) {
	out.r_load = null;
	let la = line('/proc/loadavg');
	let m = match(la, /^([0-9.]+ [0-9.]+ [0-9.]+)/);
	if (m) out.r_load = m[1];
	let up = line('/proc/uptime');
	m = match(up, /^([0-9]+)/);
	out.r_uptime_h = null;
	if (m) out.r_uptime_h = sprintf('%.1f', +m[1] / 3600);
	let mi = fetch_raw("head -6 /proc/meminfo");
	let tot = match(mi, /MemTotal:\s+(\d+)/), avail = match(mi, /MemAvailable:\s+(\d+)/);
	out.r_mem_pct = null;
	if (tot && avail)
		out.r_mem_pct = sprintf('%.0f', (1 - (+avail[1]) / (+tot[1])) * 100);
}

const CGIS = [
	['net',   'netpanel.cgi'],
	['pve',   'pvepanel.cgi'],
	['ha',    'hapanel.cgi'],
	['nas',   'naspanel.cgi'],
];

const SVCS = [
	['pve',   confVal('PVE_WEB'),    '-k'],
	['fnos',  confVal('FNOS_WEB'),   ''],
	['dsm',   confVal('DSM_WEB'),    ''],
	['proxy', confVal('CLASH_WEB'),  ''],
	/* HA 在 80 端口（8123 连不上，见 hapanel.uc 开头的说明）。无令牌探测
	 * 返回 401 也算活着——401 说明 HTTP 服务在应答，比超时好一百倍。 */
	['ha',    confVal('HA_BASE'),    ''],
];

/* ---------------- main ---------------- */
let out = { status: 'OK' };

/* netpanel 的响应体既当探活结果又当路由硬件指标源 —— 一次请求两用 */
let net_body = fetch_raw('curl -s -m 8 "http://127.0.0.1/cgi-bin/netpanel.cgi"');
let nj = null;
try { nj = json(net_body); } catch (e) { nj = null; }

for (let ent in CGIS) {
	let k = ent[0], f = ent[1];
	let r;
	if (k == 'net') {
		r = { code: nj ? 200 : 0, ms: null, status: nj ? nj.status : null, ts: nj ? nj.ts : null };
	} else {
		r = probe_cgi(k, sprintf('http://127.0.0.1/cgi-bin/%s', f), 10);
	}
	out[sprintf('e_%s_code', k)] = r.code;
	out[sprintf('e_%s_ms', k)] = r.ms;
	out[sprintf('e_%s_status', k)] = r.status;
	out[sprintf('e_%s_ts', k)] = r.ts;
}

for (let ent in SVCS) {
	let k = ent[0], url = ent[1], extra = ent[2];
	let r = probe(url, 4, extra);
	out[sprintf('s_%s_code', k)] = r ? r.code : 0;
	out[sprintf('s_%s_ms', k)] = r ? r.ms : null;
}

router_self(out);

/* netpanel 的硬件指标照搬：CPU/内存/温度/负载/WAN —— 这里只透传不再验 */
if (nj) {
	out.r_cpu = nj.cpu; out.r_mem_pct = nj.mem; out.r_temp = nj.temp;
	out.r_wan_state = nj.wan_state; out.r_lat_wan = nj.lat_wan;
	out.r_loss_wan = nj.loss_wan; out.r_conns = nj.conns;
}

out.ts = now();
print(sprintf('%J', out));
