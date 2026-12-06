/* naspanel.uc — NAS 只读监控端点：群晖 DSM + 飞牛 fnOS。
 *
 * 数据边界（用户定的铁律）：两台 NAS 全程只读，不碰任何写接口。
 *
 * 群晖（conf DSM_HOST，DSM 7.x）
 *   登录 SYNO.API.Auth（session=FileStation —— DSM 按这个名查应用权限，
 *   自造 session 名一律 402），然后只调三个只读接口：
 *     SYNO.DSM.Info            型号/温度/uptime
 *     SYNO.Core.System.Utilization  CPU/内存
 *     SYNO.Storage.CGI.Storage 卷水位 + 盘温健康
 *   凭证在 /etc/nas-panel.conf（600，账号 naspanel 随机密码）。
 *
 * 飞牛（conf FNOS_SSH，fnOS VM）
 *   官方 API 是 RSA+AES 加密体，ucode 玩不了。它的 Glances 容器
 *   （127.0.0.1:61208）对外被 fnOS 防火墙挡死，所以走 SSH：
 *   路由的专用 key（router-naspanel，只登 conf 里指定的账号）连过去，
 *   在 fnOS 本机 curl Glances + cat /proc/mdstat，一段文本拿回来。
 *   fnOS 侧零改动数据、零特权账号。
 */
'use strict';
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

function esc(s) {
	return replace(replace(s, /'/g, "'\\''"), /^/, "");
}

/* Credentials never go through argv or the URL: every local process can read
 * /proc/<pid>/cmdline, and DSM logs query strings. mktemp creates the config
 * 0600; curl reads url/headers/POST fields from it via -K; unlink after. */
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
/* DSM over https needs a trust anchor: DSM_PIN (base64 sha256 of the SPKI)
 * pins the self-signed cert; without it curl verifies against the CA store. */
function dsmTlsLines(cfg, scheme) {
	let lines = [];
	if (scheme == 'https' && cfg.DSM_PIN && match(cfg.DSM_PIN, /^[A-Za-z0-9+\/=]+$/))
		push(lines, 'pinnedpubkey = "sha256//' + cfg.DSM_PIN + '"');
	return lines;
}

function read_conf(path) {
	let cfg = {};
	let p = fs.open(path, 'r');
	if (!p) return cfg;
	let t = p.read('all');
	p.close();
	for (let ln in split(t, '\n')) {
		let m = match(ln, /^([A-Za-z0-9_]+)=(.*)$/);
		if (m) cfg[m[1]] = m[2];
	}
	return cfg;
}

/* ---------------- 群晖 DSM ---------------- */

function dsm_login(cfg) {
	/* POST + urlencode via the -K file: the password never touches the URL
	 * (plaintext HTTP + peer logs) nor argv, and a quote in it cannot break
	 * out of a shell string (this CGI runs as root). */
	let scheme = (cfg.DSM_SCHEME == 'https') ? 'https' : 'http';
	let lines = [
		'url = "' + confEsc(scheme + '://' + cfg.DSM_HOST + ':' + cfg.DSM_PORT + '/webapi/entry.cgi') + '"',
		'request = "POST"',
		'data-urlencode = "api=SYNO.API.Auth"',
		'data-urlencode = "version=6"',
		'data-urlencode = "method=login"',
		'data-urlencode = "account=' + confEsc(cfg.DSM_USER) + '"',
		'data-urlencode = "passwd=' + confEsc(cfg.DSM_PASS) + '"',
		'data-urlencode = "session=FileStation"',
		'data-urlencode = "format=sid"'
	];
	for (let l in dsmTlsLines(cfg, scheme)) push(lines, l);
	let cf = curlConf(lines);
	if (!cf) return null;
	let out = fetch_raw('curl -s -m 8 -K ' + cf);
	fs.unlink(cf);
	let m = match(out, /"sid":"([^"]+)"/);
	return m ? m[1] : null;
}

function dsm_call(cfg, sid, api, ver, method) {
	let scheme = (cfg.DSM_SCHEME == 'https') ? 'https' : 'http';
	let lines = [
		'url = "' + confEsc(scheme + '://' + cfg.DSM_HOST + ':' + cfg.DSM_PORT + '/webapi/entry.cgi') + '"',
		'request = "POST"',
		'data-urlencode = "api=' + api + '"',
		'data-urlencode = "version=' + ver + '"',
		'data-urlencode = "method=' + method + '"',
		'data-urlencode = "_sid=' + confEsc(sid) + '"'
	];
	for (let l in dsmTlsLines(cfg, scheme)) push(lines, l);
	let cf = curlConf(lines);
	if (!cf) return null;
	let body = fetch_raw('curl -s -m 10 -K ' + cf);
	fs.unlink(cf);
	try { return json(body); } catch (e) { return null; }
}

function collect_dsm(out) {
	let cfg = read_conf('/etc/nas-panel.conf');
	if (!cfg.DSM_HOST) {
		out.sy_status = 'NOCONF';
		return;
	}
	let sid = dsm_login(cfg);
	if (!sid) {
		out.sy_status = 'AUTH';
		return;
	}
	out.sy_status = 'OK';

	let info = dsm_call(cfg, sid, 'SYNO.DSM.Info', 2, 'getinfo');
	if (info && info.success) {
		out.sy_model = info.data.model;
		out.sy_temp = info.data.temperature;
		out.sy_uptime_h = sprintf('%.1f', (+info.data.uptime) / 3600);
		out.sy_dsm = info.data.version_string;
	}

	let util = dsm_call(cfg, sid, 'SYNO.Core.System.Utilization', 1, 'get');
	if (util && util.success) {
		/* cpu 只有分项负载，总占用 = user + system（DSM 无 total 字段） */
		if (util.data.cpu != null)
			out.sy_cpu = sprintf('%.0f',
				(+util.data.cpu.user_load || 0) + (+util.data.cpu.system_load || 0));
		if (util.data.memory != null)
			out.sy_mem_pct = util.data.memory.real_usage;
	}

	let st = dsm_call(cfg, sid, 'SYNO.Storage.CGI.Storage', 1, 'load_info');
	if (st && st.success) {
		let di = 0;
		for (let d in (st.data.disks || [])) {
			di++;
			out[sprintf('sy_d%d_temp', di)] = d.temp;
			out[sprintf('sy_d%d_name', di)] = d.model;
			/* SMART：DSM 给 passed/normal（实测 7.4 是 normal），其余原样上屏
			 * （Failed/Warning 不许美化） */
			let sm = (d.smart_status != null) ? sprintf('%s', d.smart_status) : null;
			out[sprintf('sy_d%d_smart', di)] =
				(sm != null && (match(sm, /[Pp]ass/) || sm == 'normal')) ? tr('正常') : sm;
		}
		out.sy_disks = di;
		let vi = 0;
		for (let v in (st.data.volumes || [])) {
			vi++;
			/* volume.size 是 dict：{total, used, total_device,...}，字符串数字 */
			let sz = v.size, tot = null, usd = null;
			if (type(sz) == 'object') {
				tot = +sz.total; usd = +sz.used;
			}
			out[sprintf('sy_v%d_used', vi)] = usd ? sprintf('%.0f', usd / 1073741824) : null;
			out[sprintf('sy_v%d_total', vi)] = tot ? sprintf('%.0f', tot / 1073741824) : null;
			out[sprintf('sy_v%d_pct', vi)] =
				(tot && usd && tot > 0) ? sprintf('%.0f', usd * 100 / tot) : null;
			out[sprintf('sy_v%d_status', vi)] =
				(v.status == 'normal') ? tr('正常') : (v.status || null);
			out[sprintf('sy_v%d_raid', vi)] = v.raidType || null;
			out[sprintf('sy_v%d_fs', vi)] = v.fs_type || null;
		}
		out.sy_vols = vi;
	}
}

/* ---------------- 飞牛 fnOS ---------------- */

/* The ssh target goes into a shell string: validate user@host shape first,
 * a misconfigured value must not become command injection (CGI runs as root). */
const FNOS_TARGET = confVal('FNOS_SSH');
const SSH_FNOS = match(FNOS_TARGET, /^[A-Za-z0-9_.-]+@[A-Za-z0-9.-]+$/)
	? "ssh -i /root/.ssh/id_ed25519_naspanel -o StrictHostKeyChecking=accept-new -o ConnectTimeout=6 -o BatchMode=yes " + FNOS_TARGET + " "
	: "";

function collect_fnos(out) {
	if (!SSH_FNOS) {
		out.fn_status = 'NOCONF';
		return;
	}
	/* 远端跑的是随仓库部署的采集器（collectors/fnos-collector.sh，POSIX sh，
	 * 零依赖：读 /proc/df/sensors/mdstat），不再依赖设备上装 glances。
	 * 为什么不直接塞一长串命令进 ssh 参数：引号层级是真坑——不包引号会被
	 * 路由器本地 ash 解析（实测 syntax error: unexpected do），双引号则 $var
	 * 被本地提前展开成空（实测 7 个 cp 全部 No such file）。脚本文件只传
	 * "sh /path"，引号问题消失，且能单独测试。远端命令仍用单引号包。
	 *
	 * ssh 必须是密钥免密（BatchMode=yes）：CGI 在 uhttpd 里跑，没人能输密码；
	 * 密钥怎么建见 docs/框架-面板即代码.md §3.6。 */
	let t0 = time();
	/* 采集器装在 fnOS 用户的 ~/.local/bin（普通账号无 sudo，/usr/local/bin 要
	 * root，实测）。~ 在远端登录后展开，所以用单引号原样传过去。 */
	let body = fetch_raw(SSH_FNOS + "'sh ~/.local/bin/fnos-collector.sh'", 131072);
	out.fn_ms = sprintf('%.0f', (time() - t0) * 1000);
	if (!match(body, /===END===/) || !match(body, /\{/)) {
		out.fn_status = 'DOWN';
		return;
	}
	out.fn_status = 'OK';

	let seg = split(body, /===A===|===B===|===C===|===D===|===E===|===F===|===G===|===END===/);
	/* seg[0]=ssh横幅 noise? seg[1]=quicklook seg[2]=fs seg[3]=sensors seg[4]=mdstat
	 * ssh 静默时 seg[0] 是 quicklook —— 用"第一个含 { 的段"当 quicklook 更稳 */
	let q = null;
	for (let x in seg) {
		let m = match(x, /(\{[^\n]*\})/);
		if (m) { q = json(m[1]); break; }
	}
	if (q) {
		out.fn_cpu = q.cpu;
		out.fn_mem_pct = q.mem;
		out.fn_load = q.load;
		out.fn_cores = q.cpu_log_core;
		out.fn_swap = q.swap;
	}

	if (length(seg) > 1) {
		let fsj = null;
		let m2 = match(seg[1], /(\[.*\])/);
		if (m2) { try { fsj = json(m2[1]); } catch (e) { fsj = null; } }
		let vi = 0;
		if (type(fsj) == 'array') {
			for (let v in fsj) {
				if (v.size == null || v.size < 1073741824) continue;   /* 忽略 <1G 挂载 */
				vi++;
				let mp = replace(v.mnt_point || '', '/rootfs', '');
				out[sprintf('fn_v%d_name', vi)] = mp == '' ? '/' : mp;
				out[sprintf('fn_v%d_total', vi)] = sprintf('%.0f', v.size / 1073741824);
				out[sprintf('fn_v%d_used', vi)] = sprintf('%.0f', (v.used || 0) / 1073741824);
				out[sprintf('fn_v%d_pct', vi)] = v.percent;
			}
		}
		out.fn_vols = vi;
	}

	if (length(seg) > 2) {
		let sj = null;
		let m3 = match(seg[2], /(\[.*\])/);
		if (m3) { try { sj = json(m3[1]); } catch (e) { sj = null; } }
		let hi = null, cnt = 0, sum = 0;
		if (type(sj) == 'array') {
			for (let sn in sj) {
				if (sn.unit != null && sn.unit != 'C') continue;
				let nm = sn.label || '';
				if (hi == null && match(nm, /Package id 0|CPU/)) hi = sn.value;
				if (sn.value != null && sn.value > 20 && sn.value < 100) { cnt++; sum += sn.value; }
			}
		}
		out.fn_temp = hi != null ? hi : (cnt ? sprintf('%.0f', sum / cnt) : null);
	}

	if (length(seg) > 3) {
		let mr = match(seg[3], /(md[0-9]+)\s*:\s*(\w+)/);
		out.fn_raid = mr ? sprintf('%s %s', mr[1], mr[2]) : null;
	}

	/* 网络速率/累计（Glances 只给"自它启动以来"的 gauge，口径如实标注） */
	function gb(b) {
		b = +(b || 0);
		if (b >= 1099511627776) return sprintf('%.2fT', b / 1099511627776);
		if (b >= 1073741824) return sprintf('%.1fG', b / 1073741824);
		return sprintf('%.0fM', b / 1048576);
	}
	function rate(bps) {
		bps = +(bps || 0);
		if (bps >= 1048576) return sprintf('%.1fM', bps / 1048576);
		if (bps >= 1024) return sprintf('%.0fK', bps / 1024);
		return sprintf('%.0f', bps);
	}
	if (length(seg) > 4) {
		let nj = null;
		let m4 = match(seg[4], /(\[.*\])/);
		if (m4) { try { nj = json(m4[1]); } catch (e) { nj = null; } }
		if (type(nj) == 'array' && length(nj) > 0) {
			/* 单网卡 VM：取第一块。字段名见 Glances network 插件。 */
			out.fn_net_if = nj[0].interface_name || null;
			out.fn_net_in = rate(nj[0].bytes_recv_rate_per_sec);
			out.fn_net_out = rate(nj[0].bytes_sent_rate_per_sec);
			out.fn_net_rx = gb(nj[0].bytes_recv_gauge);
			out.fn_net_tx = gb(nj[0].bytes_sent_gauge);
		}
	}
	if (length(seg) > 5) {
		let ij = null;
		let m5 = match(seg[5], /(\{[^\n]*\})/);
		if (m5) { try { ij = json(m5[1]); } catch (e) { ij = null; } }
		if (ij) out.fn_ip = ij.address || null;
	}
	if (length(seg) > 6) {
		/* uptime 返回裸 JSON 字符串："5 days, 13:54:03"（实测）；带 key 的
		 * 写法也兜一手。 */
		let m6 = match(seg[6], /"uptime"\s*:\s*"([^"]+)"/);
		let m6b = match(seg[6], /"([^"]+)"/);
		out.fn_up = m6 ? m6[1] : ((m6b) ? m6b[1] : null);
	}
	if (length(seg) > 7) {
		let m7 = match(seg[7], /"hostname"\s*:\s*"([^"]+)"/);
		out.fn_host = m7 ? m7[1] : null;
	}
	/* 采集器（collectors/fnos-collector.sh）把 hostname 放在 quicklook 段（seg[0]）
	 * 而不是单独的 system 段；glances 时代没有这一段，所以在这兒兜一手。 */
	if (out.fn_host == null && q && q.hostname)
		out.fn_host = q.hostname;
}

/* ---------------- main ---------------- */
let out = { status: 'OK' };
collect_dsm(out);
collect_fnos(out);
if (out.sy_status != 'OK' || out.fn_status != 'OK')
	out.status = 'PARTIAL';
out.ts = now();
print(sprintf('%J', out));
