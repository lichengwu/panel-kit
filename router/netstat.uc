#!/usr/bin/ucode
'use strict';

/*
 * netstat.uc - router system + interface snapshot as JSON.
 *
 * Everything here is read from procfs/sysfs on the router itself, so a single
 * HTTP call costs one fork and no ubus round-trip (ubus is used only for the
 * WAN address, and always under `timeout` so a wedged ubus cannot hang the CGI).
 *
 * CPU needs two /proc/stat samples; the 250ms gap is spent inside popen so the
 * whole endpoint stays well under uhttpd's CGI timeout.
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


function sh(cmd) {
	let p = fs.popen(cmd);
	if (!p) return '';
	let out = p.read('all');
	p.close();
	return out || '';
}

function one(path) {
	let t = fs.readfile(path);
	return t ? trim(t) : '';
}

function num(path) {
	let s = one(path);
	if (!length(s)) return 0;
	let n = +s;
	return (n != n) ? 0 : n;   /* NaN is the only value not equal to itself */
}

/*
 * ucode's unary + parses integers only and `/` is integer division, so neither
 * "0.72" nor 72/100 works. loadavg always carries two decimals: drop the point
 * and read the result as hundredths ("0.72" -> "072" -> 72).
 */
function loadHundredths(s) {
	s = trim(s);
	if (!length(s)) return 0;
	let p = index(s, '.');
	if (p < 0) return (+s) * 100;
	s = replace(s, '.', '');
	return +s;
}

/* ---- CPU ---- */
function cpuSample() {
	let t = fs.readfile('/proc/stat');
	if (!t) return null;
	let line = split(trim(t), '\n')[0];
	let f = [];
	for (let s in split(line, ' ')) if (length(s)) push(f, +s || 0);
	if (length(f) < 5) return null;
	let total = 0;
	for (let i = 1; i < length(f); i++) total += f[i];
	return { idle: f[4] + f[5], total: total };
}

/*
 * CPU is differenced against the previous *request*, not against a second
 * sample in this one: busybox `sleep` has no sub-second support and the caller
 * polls every few seconds anyway, which is exactly the window we want.
 */
let cpu_pct = null;
let cpu_state = '/tmp/netstat.cpu.json';
let prev = null;
try { prev = json(fs.readfile(cpu_state)); } catch (e) {}
let cur = cpuSample();
if (cur) {
	if (prev && prev.t > 0) {
		let dt = cur.total - prev.t, di = cur.idle - prev.i;
		if (dt > 0) cpu_pct = int((dt - di) * 100 / dt);
	}
	try { fs.writefile(cpu_state, sprintf('%J', { t: cur.total, i: cur.idle })); } catch (e) {}
}

/* ---- memory ---- */
let memtotal = 0, memavail = 0;
for (let line in split(fs.readfile('/proc/meminfo') || '', '\n')) {
	let m = match(line, /^(MemTotal|MemAvailable):\s+(\d+)/);
	if (!m) continue;
	if (m[1] == 'MemTotal') memtotal = +m[2];
	else memavail = +m[2];
}

/* ---- temperature: per-core where the hwmon exposes them ---- */
let temp_cores = [], temp_max = 0;
for (let d in split(sh('ls -d /sys/class/hwmon/hwmon*'), '\n')) {
	let dir = trim(d);
	if (!dir) continue;
	let nm = one(dir + '/name');
	for (let i = 1; i <= 12; i++) {
		let v = one(sprintf('%s/temp%d_input', dir, i));
		if (!v) continue;
		let c = int(+v / 1000);
		if (c <= 0 || c > 150) continue;
		if (nm == 'coretemp' || nm == 'cpu_thermal' || nm == 'soc_thermal')
			push(temp_cores, c);
		if (c > temp_max) temp_max = c;
	}
}
sort(temp_cores, (x, y) => x - y);

/* ---- load / uptime ---- */
/* load average, in hundredths (72 means 0.72) */
let load_h = [0, 0, 0];
let la = split(one('/proc/loadavg'), ' ');
if (length(la) >= 3) load_h = [loadHundredths(la[0]), loadHundredths(la[1]), loadHundredths(la[2])];
let uptime = +split(split(one('/proc/uptime'), ' ')[0], '.')[0];

/* ---- interfaces ---- */
function iface(n) {
	let st = '/sys/class/net/' + n + '/statistics/';
	return {
		rx: num(st + 'rx_bytes'), tx: num(st + 'tx_bytes'),
		rx_err: num(st + 'rx_errors'), rx_drop: num(st + 'rx_dropped'),
		rx_miss: num(st + 'rx_missed_errors'), tx_err: num(st + 'tx_errors'),
		carrier_changes: num('/sys/class/net/' + n + '/carrier_changes'),
		speed: num('/sys/class/net/' + n + '/speed'),
		up: one('/sys/class/net/' + n + '/operstate') == 'up'
	};
}

let ifaces = {};
for (let n in [ 'eth0', 'eth1', 'eth2', 'eth3', 'eth4', 'eth5', 'br-lan', 'pppoe-wan' ])
	ifaces[n] = iface(n);

/* ---- 速率：公网 / 内网两对，跨请求差分（v42） ----
 *
 * 面板上要的是**两对**速率，不是一对。这两对不是同一个口径：
 *
 *   公网 = `pppoe-wan` 的收发。这才是"出口到底跑了多少"，和路由器后台、
 *          和运营商账单同源。v41 及以前 `netpanel.uc` 报的是 nlbwmon 按
 *          主机加总的数，那个数**漏掉路由器自己**（Docker、NTP、DNS、
 *          Tailscale、opkg），也**混进内网互传**，所以永远对不上后台。
 *          2026-11-15 实测：面板 16.6 Mbps，WAN 口 25.1～49.3 Mbps；
 *          在路由器上 `wget` 一个 15MB 文件，WAN 计数 +14,976,920 字节，
 *          nlbwmon 只 +81KB —— 差的正是"路由自己"那一份。
 *
 *   内网 = **所有 LAN 物理口发送的总和 减去 公网下行**。注意它**只有一个
 *          数**，没有上下行 —— 理由见下面"内网为什么不是一对"。
 *
 * 为什么不是 `br-lan`（v42 的第一版，已推翻）
 * ------------------------------------------
 * 第一版写的是"br-lan 减公网"，理由是桥才是所有内网口的必经之路。实测发现
 * **桥的计数器根本不统计转发帧**：
 *
 *     从 NAS 拉 500MB（NAS 挂在 eth5，跑满 1.37Gbps）：
 *         eth5    tx +552.2 MB   ← 数据确实从这里出去
 *         br-lan  tx +  4.3 MB   ← 只记了路由协议栈自己发的
 *
 * 也就是说 `br-lan` 的 rx_bytes/tx_bytes 是"本机协议栈收发的"，不是"过桥的"。
 * 拿它当内网速率，屏上永远是几十 KB，而实际在跑 1.3Gbps。这个错很隐蔽：
 * **数值不为零、看起来也像流量**，只有对着物理口一比才露出来。
 *
 * 所以按物理口求和。桥成员就是 LAN 口全集（`ls /sys/class/net/br-lan/brif`），
 * 里面**不含 eth0**（WAN 侧，pppoe 跑在它上面），不会和公网重复计。
 *
 * 每个转发帧在物理口上恰好出现两次：进一个口（rx）、出一个口（tx）。于是
 *
 *     Σ(物理口 tx) = 公网下行 + 内网发往设备 + 路由自己发给设备
 *     Σ(物理口 rx) = 公网上行 + 内网设备发来 + 设备发给路由
 *
 * 各减掉公网那一份，剩下的就是"内网自己在传"。路由自己那几十 KB 忽略。
 *
 * 减法偶尔出负数：差分窗口里公网和物理口不是同一微秒采的，秒级错位足以让
 * 一边先跳。夹到 0（读作"这一刻没测到内网流量"），不往回补。
 *
 * 为什么内网的一对必然相等（v42 二轮 → v45 定论）
 * -----------------------------------------------
 * 一开始按"公网那样"给了内网一对上下行，跑出来发现**两个数永远相等**。
 * 用户追问了三次「这个理论上不太对呀，我只打了上行」，才被迫做实验拆开：
 *
 *   单向 600MB（Mac 在 eth5，NAS 在 eth1，全程不碰公网）：
 *       eth5（入口）  rx +665.2 MB   tx +4.0 MB
 *       eth1（出口）  rx +2.3 MB     tx +659.3 MB
 *       Σrx = 672.9 MB            Σtx = 665.0 MB
 *
 * **同一个帧过桥，在入口口记 rx、在出口口记 tx。** 求和之后两个方向都
 * 数到了这 600MB —— 相等不是测量错误，是"所有 LAN 口加总"这个定义的结果。
 * 反向跑、双向同时跑（400MB × 2）都一样。公网不相等，因为它的另一端在网外，
 * 只有 pppoe-wan 一份计数。
 *
 * 方向本身是分得清的（eth5.rx 与 eth1.tx 就是相反方向），分不清的是"加总
 * 之后谁发给谁"。要真方向只有两条路，都试过：
 *   · 指定 NAS 那个口（eth1）拆 rx/tx —— 真方向、不相等，但写死端口
 *   · nlbwmon 按主机配对 —— **看不到内网互传**：实测 300MB 内网传输，
 *     它的总量零变化（它只看转发到外网的连接）
 *
 * 所以内网合并成一格（v45）。这里**仍然吐 lan_down 和 lan_up 两个字段**：
 * 面板只读 `lan_down`，但两个都留着，将来要拆回两格不用动 RATE_VER。
 *
 * 跨请求差分和 CPU 同一条理由（busybox `sleep` 不吃小数）：调用方 1 秒一轮，
 * 那个间隔本身就是我们要的窗口。超过 600 秒的空档（路由器重启、面板关了几
 * 小时）不当速率算——那一笔会把波形打到天花板。
 */
let rate_state = '/tmp/netstat.rate.json';
let prev_rate = null;
try { prev_rate = json(fs.readfile(rate_state)); } catch (e) {}

/* 桥成员 = LAN 物理口。列死而不是每次 `ls`：这一个 fork 每秒钟都要付，
   而口子很少变（插网线不改变口的存在，只改 carrier）。改硬件时同步改这行
   —— `eth0` 是 WAN 侧，**不能**进来。 */
let LAN_PORTS = [ 'eth1', 'eth2', 'eth3', 'eth4', 'eth5', 'pve-ext' ];
let sum_lan_rx = 0, sum_lan_tx = 0;
for (let n in LAN_PORTS) {
	sum_lan_rx += num('/sys/class/net/' + n + '/statistics/rx_bytes');
	sum_lan_tx += num('/sys/class/net/' + n + '/statistics/tx_bytes');
}

let r_wan_rx = num('/sys/class/net/pppoe-wan/statistics/rx_bytes');
let r_wan_tx = num('/sys/class/net/pppoe-wan/statistics/tx_bytes');

/* bit/s。计数器回绕或模块重载会让差值为负，按 0 处理。 */
function rateBps(cur, was, span) {
	let d = cur - was;
	if (d <= 0 || span <= 0) return 0;
	return int(d * 8 / span);
}

let rate = { wan_down: 0, wan_up: 0, lan_down: 0, lan_up: 0, span: 0 };
let last = { wan_down: 0, wan_up: 0, lan_down: 0, lan_up: 0 };
/* `v` 是**计数器口径的版本**。改了"内网"怎么算（v42 从 br-lan 改成物理口
   求和）之后，旧状态里存的是另一套计数器，拿它差分出来的差值是个天文数字
   ——而且只是**一次**，所以极容易漏掉：屏上一秒几十 Gbps，下一秒又正常。
   口径变了就把旧状态丢掉，代价是重头攒一秒。 */
const RATE_VER = 4;
if (prev_rate && prev_rate.v != RATE_VER) prev_rate = null;

if (prev_rate && prev_rate.t > 0) {
	let span = time() - prev_rate.t;
	/*
	 * span == 0 时**沿用上一次的速率**，不报 0。
	 *
	 * 有两个调用方会撞在同一秒里：面板的 1 秒触发器，和 `panel --live`
	 * （repaint 每次都拉一遍）。第二次调用算出来 span=0，除法没法做；
	 * 早先直接写 0，屏上就出现"公网 34.5M → 0 → 34.5M"的闪烁，一秒一下。
	 * 0 不是一个可以"四舍五入"的速率，它是"这一刻没测到"。
	 */
	if (span <= 0) {
		last = (prev_rate.r || last);
	} else if (span < 600) {
		rate.span = span;
		rate.wan_down = rateBps(r_wan_rx, prev_rate.wrx, span);
		rate.wan_up   = rateBps(r_wan_tx, prev_rate.wtx, span);
	/* 内网只有**一个**数，没有上下行 —— 见文件头"内网为什么不是一对"。
		   两条式子算的是同一批字节，取下行那一支（出口侧），
		   出现负值说明这一秒公网先跳了，夹到 0。 */
/* 内网两个方向分开算。**它们的值必然相等**（实测 38.28 / 38.15），
		   因为一个内网帧进一个口记 rx、出另一个口记 tx，加总后两边都是
		   "过网的总字节数"。这里仍然分开给两个字段：面板上要两个格子对称，
		   而且"往设备发"和"从设备来"在语义上确实是两件事。真正的方向
		   拆分要按主机配对（nlbwmon 的活，Top 榜在做）。 */
		let lan_down = rateBps(sum_lan_tx, prev_rate.ltx, span) - rate.wan_down;
		let lan_up   = rateBps(sum_lan_rx, prev_rate.lrx, span) - rate.wan_up;
		rate.lan_down = (lan_down > 0) ? lan_down : 0;
		rate.lan_up   = (lan_up > 0)   ? lan_up   : 0;
		last = {
			wan_down: rate.wan_down, wan_up: rate.wan_up,
			lan_down: rate.lan_down, lan_up: rate.lan_up
		};
	} else {
		/* 空档太长（路由器重启 / 面板几小时没开）：这一笔不能当速率算，
		   也不能报 0 —— 沿用旧值，下一轮就有正常读数了。 */
		last = (prev_rate.r || last);
	}
}
/* 走 `last` 而不是 `rate` 的四个字段，两者只在"沿用"那一支不同。 */
rate.wan_down = last.wan_down; rate.wan_up = last.wan_up;
rate.lan_down = last.lan_down; rate.lan_up = last.lan_up;

try {
	fs.writefile(rate_state, sprintf('%J', {
		v: RATE_VER,
		t: time(), wrx: r_wan_rx, wtx: r_wan_tx, lrx: sum_lan_rx, ltx: sum_lan_tx,
		r: last
	}));
} catch (e) {}
/*
 * Error/drop counters are monotonically increasing, so the absolute value says
 * nothing ("1.1M dropped" since boot may be a one-off burst years ago). What
 * matters is whether they are still moving, so difference them per request the
 * same way CPU is differenced. eth3 is down and excluded; br-lan double-counts
 * every frame the physical ports already counted, so it is excluded too.
 */
let agg = { err: 0, drop: 0, carrier: 0 };
for (let n in [ 'eth0', 'eth1', 'eth2', 'eth4', 'eth5' ]) {
	let i = ifaces[n];
	agg.err += i.rx_err + i.tx_err;
	agg.drop += i.rx_drop;
	agg.carrier += i.carrier_changes;
}

let if_state = '/tmp/netstat.if.json';
let prev_if = null;
try { prev_if = json(fs.readfile(if_state)); } catch (e) {}
let if_delta = { err: 0, drop: 0, carrier: 0, span: 0 };
if (prev_if && prev_if.t > 0) {
	let span = time() - prev_if.t;
	/* a gap longer than 10 min means the router was rebooted or idle: not a rate */
	if (span > 0 && span < 600) {
		if_delta.span = span;
		if (agg.err > prev_if.err) if_delta.err = agg.err - prev_if.err;
		if (agg.drop > prev_if.drop) if_delta.drop = agg.drop - prev_if.drop;
		if (agg.carrier > prev_if.carrier) if_delta.carrier = agg.carrier - prev_if.carrier;
	}
}
try {
	fs.writefile(if_state, sprintf('%J', {
		t: time(), err: agg.err, drop: agg.drop, carrier: agg.carrier
	}));
} catch (e) {}

/*
 * Latency: one ICMP packet to the LAN gateway and one to a public anycast
 * resolver. Cached for 20s because a failed probe costs a full second (-W 1)
 * and the panel polls every 5s - probing each time would make one in four
 * requests pay 2s for a number that cannot change that fast.
 */
function pingOnce(host) {
	/* conf-derived targets must look like a hostname/IP before they reach a
	 * shell: anything else is a misconfiguration, not a probe (root CGI). */
	if (!host || !match(host, /^[A-Za-z0-9.-]+$/)) return { rtt: -1, loss: 100 };
	let p = fs.popen(sprintf('ping -c1 -W1 %s 2>&1', host));
	let txt = p ? (p.read('all') || '') : '';
	if (p) p.close();
	let loss = 100, rtt = -1;
	let lm = match(txt, /([0-9]+)% packet loss/);
	if (lm) loss = +lm[1];
	/* "round-trip min/avg/max = 8.788/8.900/8.943 ms" -> take avg, in tenths */
	let rm = match(txt, /round-trip min\/avg\/max = [0-9.]+\/([0-9]+)\.([0-9])/);
	if (rm && loss < 100) rtt = +(rm[1] + rm[2]);
	return { rtt: rtt, loss: loss };
}

let ping_state = '/tmp/netstat.ping.json';
let ping = null;
try { ping = json(fs.readfile(ping_state)); } catch (e) {}
let now_s = time();
if (!ping || (now_s - (ping.t || 0)) > 20 || now_s < (ping.t || 0)) {
	let gw = pingOnce(confVal('GATEWAY_HOST'));
	let wan = pingOnce('223.5.5.5');
	ping = { t: now_s, gw: gw.rtt, gw_loss: gw.loss, wan: wan.rtt, wan_loss: wan.loss };
	try { fs.writefile(ping_state, sprintf('%J', ping)); } catch (e) {}
}

/*
 * 内网 / GitHub 两条延迟：**后台探、文件缓存**（v42）
 *
 * 为什么不能像上面那两条一样在这里同步 ping：
 *
 *   内网那一条（到 NAS）便宜，一个包 0.5ms，同步也没事；
 *   但 GitHub 那一条不便宜。它的 ICMP 丢包率常年 20–66%，`-c1` 十次里
 *   有六次一个包都收不到 —— 而 busybox 的 `-W 1` 是"等第一个响应"的
 *   上限，一个包没回就是整整一秒。`-c3 -W1 -w2` 稳定 2 秒，`-c5` 要 4 秒。
 *
 * 而 `netpanel.cgi` 是用 `curl -m 3` 拉本端点的。同步探 GitHub 会直接把
 * 那一次调用拖过 3 秒 → netpanel 拿到空文件 → 整份 JSON 退化成"全 OFFLINE"
 * → 面板上一整页写 `–`。**每 20 秒闪一次全离线**，比不显示这条延迟糟得多。
 *
 * 所以：本轮只**读**上一次的结果，顺手看看要不要起一个新的探测。
 * 起探测用 `sh -c '... &'`，popen 立刻返回，子进程自己把结果写进临时文件
 * 再 mv 过去（原子替换，读的一侧永远看不到半行）。
 *
 * 60 秒一次就够了：延迟不是速率，一分钟前的 75ms 和现在的 75ms 是同一件
 * 事。这也让"丢包"这件事被摊平 —— 单次探测丢光只说明"这一次没测到"，
 * 由 `loss` 字段如实报，不假装是 100ms。
 */
function pingBg(name, host, count, deadline, maxAge) {
	/* Same shape guard as pingOnce: the host ends up in a popen shell line. */
	if (!host || !match(host, /^[A-Za-z0-9.-]+$/)) return { rtt: -1, loss: 100, age: 99999 };
	let f = '/tmp/netstat.ping.' + name + '.json';
	let d = null;
	try { d = json(fs.readfile(f)); } catch (e) {}
	let age = d ? (now_s - (d.t || 0)) : 99999;
	if (age > maxAge || age < 0) {
		/* 起一个后台探测就返回。脚本自己写临时文件再 mv —— 读的一侧
		   永远看不到半行，也不会读到两个进程交错写的内容。 */
		let p = fs.popen(sprintf(
			'sh /usr/share/nlbw/pingprobe.sh %s %d %d %s >/dev/null 2>&1 &',
			f, count, deadline, host));
		if (p) p.close();
	}
	if (!d) return { rtt: -1, loss: 100, age: 99999 };
	/*
	 * `pingprobe.sh` 把 ping 打印的 **毫秒浮点** 原样存下来（`0.230` /
	 * `104.319`）。而 `pingOnce` 那一套、以及下游的 `rttText`，用的都是
	 * **十分之一毫秒的整数**（89 = 8.9ms）—— 那是从
	 * "round-trip ... = 8.788/8.900/..." 里切两位数字得到的。
	 *
	 * 两种单位在同一个字段名 `rtt` 下混着走，屏上就出现过 `lat_lan=0.0`
	 * （0.230 被 rttText 当成"第 0.23 个十分之一毫秒"→ `0.0`）。这里统一
	 * 折成十分之一毫秒；-1 原样保留，"没测到"不能变成一个数。
	 */
	let rtt = (d.rtt == null || +d.rtt < 0) ? -1 : int(+d.rtt * 10);
	/* `|| 100` 在这里是错的：`0% packet loss` 的 0 是 falsy，会被换成 100，
	   屏上就会出现"内网 0.2ms 但 100% 丢包"——自相矛盾的一格。用 null 判断。 */
	return { rtt: rtt, loss: (d.loss == null ? 100 : +d.loss), age: age };
}

/* 内网：到 NAS（conf NAS_HOST）。同网段，0.5ms，丢包就是真出事了。 */
let lanPing = pingBg('lan', confVal('NAS_HOST'), 3, 2, 30);
/* 公网：到 github.com。丢包率高是它自己的事，所以连发 5 个、给 4 秒窗口，
   取到的平均值才有意义；`-w` 保证最坏 4 秒一定退出。 */
let ghPing = pingBg('gh', 'github.com', 5, 4, 60);

/* ---- conntrack ---- */
let conns = num('/proc/sys/net/netfilter/nf_conntrack_count');
let conns_max = num('/proc/sys/net/netfilter/nf_conntrack_max');

/* ---- WAN address (ubus, time-boxed) ---- */
let wan = { ip: '', up: false, proto: '' };
let wtxt = sh('ubus -t 1 call network.interface.wan status');
if (wtxt) {
	try {
		let w = json(wtxt);
		if (w) {
			wan.up = (w.up == true);
			wan.proto = w.proto || '';
			let v4 = w['ipv4-address'];
			if (v4 && length(v4) > 0) wan.ip = v4[0].address || '';
		}
	} catch (e) {}
}

/* ---- DHCP leases = devices seen by the LAN ---- */
let leases = 0;
for (let l in split(fs.readfile('/tmp/dhcp.leases') || '', '\n'))
	if (length(trim(l))) leases++;

print(sprintf('%J\n', {
	ts: time(),
	host: one('/proc/sys/kernel/hostname'),
	sys: {
		cpu: cpu_pct, load_h: load_h, uptime: uptime,
		mem_total_kb: memtotal, mem_avail_kb: memavail,
		mem_pct: memtotal > 0 ? int((memtotal - memavail) * 100 / memtotal) : 0,
		temp_cores: temp_cores, temp_max: temp_max
	},
	net: { conns: conns, conns_max: conns_max, leases: leases },
	wan: wan,
	ifaces: ifaces,
	ifstat: {
		err_total: agg.err, drop_total: agg.drop, carrier_total: agg.carrier,
		err_delta: if_delta.err, drop_delta: if_delta.drop,
		carrier_delta: if_delta.carrier, span: if_delta.span
	},
	rate: rate,
	ping: {
		gw: ping.gw, gw_loss: ping.gw_loss,
		wan: ping.wan, wan_loss: ping.wan_loss,
		age: now_s - (ping.t || now_s),
		/* v42：内网（到 NAS）与 GitHub 两条，后台探、文件缓存，见 pingBg */
		lan: lanPing.rtt, lan_loss: lanPing.loss, lan_age: lanPing.age,
		gh: ghPing.rtt, gh_loss: ghPing.loss, gh_age: ghPing.age
	}
}));
