#!/usr/bin/ucode
'use strict';

/*
 * pvepanel.uc - flatten Proxmox VE's /cluster/resources into panel fields.
 *
 * 一次 /cluster/resources 就够：节点、VM/CT、存储都在同一个数组里，按 type
 * 分开即可。分开请求（/nodes + /nodes/x/qemu + ...）要 N+2 次，面板 15 秒
 * 一跳，没必要。
 *
 * 为什么在路由器上聚合，而不是让 Companion 直接打 8006：
 *   1. PVE 要 API token 头。Companion 的 generic-http 只能配一个静态头，
 *      把 token 写进面板库，换设备就得改一次，而且 db.sqlite 里已经躺着一个
 *      HA 长期 token 了，能少一个是一个；
 *   2. 面板的表达式没有小数、没有排序、没有数组 —— "CPU 最高的 9 台"这种
 *      必须在这里算完再上屏；
 *   3. 两个节点、二十多台 VM 的格式化如果放面板侧，每页要写二十条 jsonpath。
 *
 * 边界和 netpanel.cgi 一致：这里只产出"已经能上屏的字符串 + 几个整数"，
 * 面板那边一条 jsonpath 取一个字段，不做二次加工。
 *
 * 令牌：/etc/pve-panel.conf，600 权限，内容只有一行
 *     PVE_TOKEN=PVEAPIToken=companion@pve!panel=<uuid>
 * 不写进这个文件，是因为 .uc 会进版本库，而 PVE 令牌等于一台 root 机器的
 * 只读（这台还带 VM.PowerMgmt）钥匙。
 *
 * IO 速率靠差分：PVE 给的是累计字节。状态存 /tmp（tmpfs，重启即空），
 * 首次调用、计数器归零、VM 刚被启动，都会让差分变成负数或天文数字，
 * 三种情况一律按 0 处理 —— 宁可少报一跳，也不要在屏上打出 4EB/s。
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


const API = confVal('PVE_API') || '';
const CONF = '/etc/pve-panel.conf';
const STATE = '/tmp/pvepanel.state';

/* 上屏的 VM 槽位数。10 格里留一格给合计，所以是 9。 */
const VM_SLOTS = 9;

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

function api(path) {
	let c = readConf();
	if (!c || !c.PVE_TOKEN) return null;
	let cf = curlConf(['header = "Authorization: ' + confEsc(c.PVE_TOKEN) + '"']);
	if (!cf) return null;
	/* PVE ships a self-signed cert. -k accepts ANY cert, so a LAN MITM can
	 * take the API token; PVE_PIN (base64 sha256 of the SPKI, see README)
	 * pins the real one and drops -k. */
	let pin = c.PVE_PIN || confVal('PVE_PIN');
	let tls = (pin && match(pin, /^[A-Za-z0-9+\/=]+$/))
		? sprintf("--pinnedpubkey 'sha256//%s'", pin) : '-k';
	let p = fs.popen(sprintf('curl -s -m 5 %s -K %s %s%s', tls, cf, shq(API), path));
	let t = p.read('all');
	p.close();
	fs.unlink(cf);
	if (!t || length(t) < 2) return null;
	try { return json(t); } catch (e) { return null; }
}

/* 一位小数的 GB / TB。PVE 一律给字节。
 *
 * 先乘成"十分之一单位"的整数再拆位，不要写 `b / 1073741824`：
 * ucode 的 `/` 在两个整数之间是**整数除法**，46.8G 会直接变成 46.0G。
 * （第一版就是这么错的：集群盘 2.8T 显示成 2.0T。） */
function size(b) {
	b = int(+(b || 0));
	if (b <= 0) return '0';
	if (b >= 1099511627776) {
		let t = int(b / 109951162777);          /* 十分之一 TB */
		return sprintf('%d.%dT', int(t / 10), t % 10);
	}
	let t = int(b / 107374182);                  /* 十分之一 GB */
	if (t >= 1000) return sprintf('%dG', int(t / 10));   /* 100G 以上不要小数 */
	return sprintf('%d.%dG', int(t / 10), t % 10);
}

function uptext(s) {
	s = int(s || 0);
	if (s >= 86400) return sprintf('%d天%d时', int(s / 86400), int((s % 86400) / 3600));
	if (s >= 3600) return sprintf('%d时%d分', int(s / 3600), int((s % 3600) / 60));
	return sprintf('%d分', int(s / 60));
}

/* 速率（字节/秒）。和 netpanel 的 human() 是同一个量纲，单位统一 B/s。
 * 同样走"十分之一单位"，见 size() 上面那条注释。 */
function rate(bps) {
	bps = int(bps || 0);
	if (bps <= 0) return '0';
	if (bps >= 1073741824) {
		let t = int(bps / 107374182);
		return sprintf('%d.%dG', int(t / 10), t % 10);
	}
	if (bps >= 1048576) {
		let t = int(bps / 104857);
		return sprintf('%d.%dM', int(t / 10), t % 10);
	}
	if (bps >= 1024) return sprintf('%dK', int(bps / 1024));
	return sprintf('%dB', bps);
}

function pct(a, b) {
	b = +(b || 0);
	return (b > 0) ? int(+(a || 0) * 100 / b) : 0;
}

/* 名字折两行。和 netpanel 的 wrapName 同一套规则：挑最靠近中点的分隔符，
   找不到就硬断中间。VM 名普遍比主机名短（ollama / node1 / service-a），
   但 "UbuntuDesktop" / "OpenMAIC" 这种一个词的长名字还是得断。 */
function wrapName(s, maxlen) {
	maxlen = maxlen || 9;
	s = s || '';
	let n = length(s);
	if (n <= maxlen) return s;
	let mid = int(n / 2), best = -1, bestoff = 999;
	for (let i = 1; i < n; i++) {
		let c = substr(s, i, 1);
		if (c != '-' && c != '_' && c != '.' && c != ' ') continue;
		let left = i + 1, right = n - i - 1;
		let bal = (left > right) ? left - right : right - left;
		if (bal > 4) continue;
		let off = (i > mid) ? i - mid : mid - i;
		if (off < bestoff) { bestoff = off; best = i; }
	}
	let cut = (best >= 0) ? best : mid;
	let a = substr(s, 0, cut), b = substr(s, cut);
	let h = substr(b, 0, 1);
	if (h == '-' || h == '_' || h == '.' || h == ' ') { a += h; b = substr(b, 1); }
	return a + '\n' + b;
}

let res = api('/cluster/resources');
if (!res || !res.data) {
	let off = {
		status: 'OFFLINE', ts: '',
		nodes_on: 0, nodes_total: 0, vm_run: 0, vm_total: 0, vm_stop: 0,
		cpu: 0, mem: 0, mem_use: '–', mem_tot: '–', mem_free: '–',
		disk: 0, disk_use: '–', disk_tot: '–', disk_free: '–',
		disk_worst: 0, disk_worst_name: '–',
		busy_node: '–', busy_cpu: 0, busy_vm: '–', busy_vm_cpu: 0,
		io_read: '–', io_write: '–', io_in: '–', io_out: '–'
	};
	for (let i = 1; i <= 2; i++) {
		off['n' + i + '_name'] = '–'; off['n' + i + '_cpu'] = 0;
		off['n' + i + '_mem'] = 0; off['n' + i + '_mem_s'] = '–';
		off['n' + i + '_disk'] = 0; off['n' + i + '_disk_s'] = '–';
		off['n' + i + '_up'] = '–'; off['n' + i + '_vms'] = '–';
		off['n' + i + '_cores'] = 0; off['n' + i + '_state'] = 'OFFLINE';
		off['n' + i + '_r'] = '–'; off['n' + i + '_w'] = '–';
		off['n' + i + '_in'] = '–'; off['n' + i + '_out'] = '–';
	}
	for (let i = 1; i <= VM_SLOTS; i++) {
		off['v' + i + '_name'] = '–'; off['v' + i + '_full'] = '–';
		off['v' + i + '_node'] = '–'; off['v' + i + '_cpu'] = 0;
		off['v' + i + '_mem'] = '–'; off['v' + i + '_mem_pct'] = 0;
		off['v' + i + '_up'] = '–'; off['v' + i + '_kind'] = '–';
		off['v' + i + '_id'] = '–';
	}	for (let i = 1; i <= 3; i++) {
		off['s' + i + '_name'] = '–'; off['s' + i + '_pct'] = 0;
		off['s' + i + '_use'] = '–'; off['s' + i + '_tot'] = '–';
		off['s' + i + '_free'] = '–';
	}
	print(sprintf('%J\n', off));
	exit(0);
}

let nodes = [], vms = [], stores = [];
for (let r in res.data) {
	if (r.type == 'node') push(nodes, r);
	else if (r.type == 'qemu' || r.type == 'lxc') push(vms, r);
	else if (r.type == 'storage') push(stores, r);
}

/* 节点顺序按名字排，不按负载排：屏上左右两块的位置一旦随负载跳，
   上一次记住的"左边是 node1"就废了。 */
for (let i = 0; i < length(nodes); i++) {
	for (let j = i + 1; j < length(nodes); j++) {
		if (nodes[j].node < nodes[i].node) {
			let t = nodes[i]; nodes[i] = nodes[j]; nodes[j] = t;
		}
	}
}

let out = {};
let lt = localtime(time());
/* 精确到秒：15 秒一跳，只写 HH:MM 的话"这一分钟采过"和"卡了三分钟"看起来
   一模一样，而这正是这块屏最该回答的问题。 */
out.ts = sprintf('%02d:%02d', lt.hour, lt.min);

/* ---- 集群合计 ---- */
let sum_mem = 0, sum_memmax = 0, sum_cpuw = 0, sum_cores = 0;
let on = 0;
for (let n in nodes) {
	sum_mem += +(n.mem || 0);
	sum_memmax += +(n.maxmem || 0);
	sum_cpuw += +(n.cpu || 0) * +(n.maxcpu || 1);
	sum_cores += +(n.maxcpu || 0);
	if (n.status == 'online') on++;
}
out.nodes_on = on;
out.nodes_total = length(nodes);
out.cpu = (sum_cores > 0) ? int(sum_cpuw * 100 / sum_cores) : 0;
out.mem = pct(sum_mem, sum_memmax);
out.mem_use = size(sum_mem);
out.mem_tot = size(sum_memmax);
out.mem_free = size(sum_memmax - sum_mem);

let run = 0;
for (let v in vms) if (v.status == 'running' && !v.template) run++;
out.vm_run = run;
out.vm_total = length(vms);
out.vm_stop = length(vms) - run;
/* 节点都离线才算 OFFLINE；节点在线但一台 VM 都没跑是合法的空载，不是故障。 */
out.status = (on == length(nodes) && on > 0) ? 'OK' : ((on > 0) ? 'DEGRADED' : 'OFFLINE');

/* ---- 存储：shared（PBS）只算一次 ---- */
let seen = {}, uniq = [];
for (let s in stores) {
	if (s.status != 'available') continue;
	let key = s.shared ? s.storage : (s.node + '/' + s.storage);
	if (seen[key]) continue;
	seen[key] = 1;
	push(uniq, s);
}
let disk_use = 0, disk_tot = 0;
for (let s in uniq) { disk_use += +(s.disk || 0); disk_tot += +(s.maxdisk || 0); }
out.disk = pct(disk_use, disk_tot);
out.disk_use = size(disk_use);
out.disk_tot = size(disk_tot);
out.disk_free = size(disk_tot - disk_use);
/* 最满的那一块。总览页要回答的是"哪块快满了"，平均值会把 90% 的那块
   摊平成一个看着没事的数字。 */
let worst = 0, worst_name = '–';
for (let s in uniq) {
	let p = pct(s.disk, s.maxdisk);
	if (p > worst) { worst = p; worst_name = s.shared ? s.storage : (s.node + '.' + s.storage); }
}
out.disk_worst = worst;
out.disk_worst_name = worst_name;

/* 三块存储：PBS（共享）+ 两个节点的 local。按"名字短、一眼认得出"排序：
   共享的在前（它是备份落点），然后按节点名。 */
for (let i = 0; i < length(uniq); i++) {
	for (let j = i + 1; j < length(uniq); j++) {
		let a = uniq[i], b = uniq[j];
		let ka = (a.shared ? '0' : '1') + (a.node || '') + a.storage;
		let kb = (b.shared ? '0' : '1') + (b.node || '') + b.storage;
		if (kb < ka) { let t = uniq[i]; uniq[i] = uniq[j]; uniq[j] = t; }
	}
}
for (let i = 1; i <= 3; i++) {
	let s = uniq[i - 1];
	if (!s) {
		out['s' + i + '_name'] = '–'; out['s' + i + '_pct'] = 0;
		out['s' + i + '_use'] = '–'; out['s' + i + '_tot'] = '–';
		out['s' + i + '_free'] = '–';
		continue;
	}
	out['s' + i + '_name'] = s.shared ? s.storage : (s.node + '.' + s.storage);
	out['s' + i + '_pct'] = pct(s.disk, s.maxdisk);
	out['s' + i + '_use'] = size(s.disk);
	out['s' + i + '_tot'] = size(s.maxdisk);
	out['s' + i + '_free'] = size(+(s.maxdisk || 0) - +(s.disk || 0));
}

/* ---- 每节点五要素 ---- */
let busy = null;
for (let i = 1; i <= 2; i++) {
	let n = nodes[i - 1];
	if (!n) {
		out['n' + i + '_name'] = '–'; out['n' + i + '_cpu'] = 0;
		out['n' + i + '_mem'] = 0; out['n' + i + '_mem_s'] = '–';
		out['n' + i + '_disk'] = 0; out['n' + i + '_disk_s'] = '–';
		out['n' + i + '_up'] = '–'; out['n' + i + '_vms'] = '–';
		out['n' + i + '_cores'] = 0; out['n' + i + '_state'] = '–';
		continue;
	}
	let vc = 0;
	for (let v in vms) if (v.node == n.node && v.status == 'running') vc++;
	out['n' + i + '_name'] = n.node;
	out['n' + i + '_cpu'] = int(+(n.cpu || 0) * 100);
	out['n' + i + '_cores'] = int(n.maxcpu || 0);
	out['n' + i + '_mem'] = pct(n.mem, n.maxmem);
	out['n' + i + '_mem_s'] = size(n.mem) + ' / ' + size(n.maxmem);
	out['n' + i + '_disk'] = pct(n.disk, n.maxdisk);
	out['n' + i + '_disk_s'] = size(n.disk) + ' / ' + size(n.maxdisk);
	out['n' + i + '_up'] = uptext(n.uptime);
	out['n' + i + '_vms'] = vc;
	out['n' + i + '_state'] = (n.status == 'online') ? tr('在线') : tr('离线');
	if (!busy || +(n.cpu || 0) > +(busy.cpu || 0)) busy = n;
}
out.busy_node = busy ? busy.node : '–';
out.busy_cpu = busy ? int(+(busy.cpu || 0) * 100) : 0;

/* ---- 运行中的 VM，按 CPU 降序取前 9 ---- */
let live = [];
for (let v in vms) {
	if (v.status != 'running' || v.template) continue;
	push(live, v);
}
for (let i = 0; i < length(live); i++) {
	for (let j = i + 1; j < length(live); j++) {
		if (+(live[j].cpu || 0) > +(live[i].cpu || 0)) {
			let t = live[i]; live[i] = live[j]; live[j] = t;
		}
	}
}
let top = (length(live) > VM_SLOTS) ? slice(live, 0, VM_SLOTS) : live;

for (let i = 1; i <= VM_SLOTS; i++) {
	let v = top[i - 1];
	if (!v) {
		out['v' + i + '_name'] = '–'; out['v' + i + '_full'] = '–';
		out['v' + i + '_node'] = '–'; out['v' + i + '_cpu'] = 0;
		out['v' + i + '_mem'] = '–'; out['v' + i + '_mem_pct'] = 0;
		out['v' + i + '_up'] = '–'; out['v' + i + '_kind'] = '–';
		out['v' + i + '_id'] = '–'; out['v' + i + '_cores'] = 0;
		out['v' + i + '_disk'] = '–'; out['v' + i + '_disk_max'] = '–';
		out['v' + i + '_netin'] = '–'; out['v' + i + '_netout'] = '–';
		continue;
	}
	let name = v.name || ('vm' + v.vmid);
	out['v' + i + '_full'] = name;
	out['v' + i + '_name'] = wrapName(name, 9);
	out['v' + i + '_node'] = v.node || '–';
	out['v' + i + '_cpu'] = int(+(v.cpu || 0) * 100);
	out['v' + i + '_mem'] = size(v.mem);
	out['v' + i + '_mem_pct'] = pct(v.mem, v.maxmem);
	out['v' + i + '_mem_max'] = size(v.maxmem);
	out['v' + i + '_up'] = uptext(v.uptime);
	out['v' + i + '_kind'] = (v.type == 'lxc') ? 'CT' : 'VM';
	out['v' + i + '_id'] = int(v.vmid || 0);
	out['v' + i + '_cores'] = int(v.maxcpu || 0);
	out['v' + i + '_disk'] = size(v.disk);
	out['v' + i + '_disk_max'] = size(v.maxdisk);
	/* 累计收发：PVE 给的是自启动以来的字节数，不差分。回答"这台一直在传
	   东西吗"，比瞬时速率稳定得多，也不会在 15 秒一跳下变成随机数。 */
	out['v' + i + '_netin'] = size(v.netin);
	out['v' + i + '_netout'] = size(v.netout);
}

/* 最忙的那台（总览页一格） */
if (length(top)) {
	out.busy_vm = top[0].name || ('vm' + top[0].vmid);
	out.busy_vm_cpu = int(+(top[0].cpu || 0) * 100);
} else {
	out.busy_vm = '–'; out.busy_vm_cpu = 0;
}

/* ---- IO 速率：VM 累计值差分，按节点归并 ---- */
let now = time();
let prev = null;
try { prev = json(fs.readfile(STATE)); } catch (e) { prev = null; }

let agg = {};
for (let v in vms) {
	if (v.status != 'running') continue;
	let k = v.node || '?';
	if (!agg[k]) agg[k] = { r: 0, w: 0, i: 0, o: 0 };
	agg[k].r += +(v.diskread || 0);
	agg[k].w += +(v.diskwrite || 0);
	agg[k].i += +(v.netin || 0);
	agg[k].o += +(v.netout || 0);
}

let dt = (prev && prev.ts) ? (now - prev.ts) : 0;
function derive(key, field) {
	if (!prev || dt <= 0 || !prev.agg || !prev.agg[key] || prev.agg[key][field] == null) return 0;
	let d = agg[key][field] - prev.agg[key][field];
	/* 计数器倒退（VM 重启 / 被迁移到另一节点）按 0 处理 */
	if (d < 0) return 0;
	return int(d / dt);
}

let tot_r = 0, tot_w = 0, tot_i = 0, tot_o = 0;
for (let i = 1; i <= 2; i++) {
	let n = nodes[i - 1];
	if (!n) continue;
	let k = n.node;
	let r = derive(k, 'r'), w = derive(k, 'w');
	let ii = derive(k, 'i'), oo = derive(k, 'o');
	tot_r += r; tot_w += w; tot_i += ii; tot_o += oo;
	out['n' + i + '_r'] = rate(r);
	out['n' + i + '_w'] = rate(w);
	out['n' + i + '_in'] = rate(ii);
	out['n' + i + '_out'] = rate(oo);
}
out.io_read = rate(tot_r);
out.io_write = rate(tot_w);
out.io_in = rate(tot_i);
out.io_out = rate(tot_o);

fs.writefile(STATE, sprintf('%J', { ts: now, agg: agg }));

print(sprintf('%J\n', out));
