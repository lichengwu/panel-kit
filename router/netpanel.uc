#!/usr/bin/ucode
'use strict';

/*
 * netpanel.uc - flatten the two router endpoints into exactly the fields the
 * StreamDock NET page displays, already formatted for a 72px key.
 *
 * ARGV: <traffic-json-path> <sys-json-path>
 *
 * All formatting lives here on purpose: Companion's expression language has no
 * decimal division (ucode's `/` is integer division, and the Companion side is
 * even more limited), so anything like "48.7M" has to be produced upstream and
 * merely copied into a variable by the panel.
 */

import * as fs from 'fs';

function safeJson(path) {
	let t = fs.readfile(path);
	if (!t || length(t) < 2) return null;
	try { return json(t); } catch (e) { return null; }
}

/* one decimal place without floating point */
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
 * 把长名字折成两行。面板格子 112px 宽，一行最多约 9 个拉丁字符 / 5 个汉字。
 *
 * 断点挑"最接近正中间"的那个分隔符，而不是"最后一个能塞进 9 字符的"——
 * 后者会把 "Redmi-Note-12-Turbo" 折成 "Redmi-" / "Note-12-Turbo"（6/13，
 * 第二行照样塞不下）；挑中点得到 "Redmi-Note-" / "12-Turbo"（11/8），
 * 两行都比较接近能读的字号。
 *
 * 找不到均衡的断点就硬断在中间，再不行才用 maxlen 截。
 * 短名字不折——一列名字高矮不齐，扫一眼分不清哪个是哪个。
 *
 * 上一版是 clip(name, 14)，超出直接砍掉加省略号，面板上永远读不到全名。
 */
function wrapName(s, maxlen) {
	maxlen = maxlen || 9;
	s = s || '';
	let n = length(s);
	if (n <= maxlen) return s;

	let mid = int(n / 2);
	let best = -1, bestoff = 999;
	for (let i = 1; i < n; i++) {
		let c = substr(s, i, 1);
		if (c != '-' && c != '_' && c != '.' && c != ' ') continue;
		/* 分隔符留在第一行末尾，所以第一行 = i+1，第二行 = n-i-1 */
		let left = i + 1;
		let right = n - i - 1;
		let bal = (left > right) ? left - right : right - left;
		if (bal > 4) continue;            /* 两行差太多，看着还是歪 */
		let off = (i > mid) ? i - mid : mid - i;
		if (off < bestoff) { bestoff = off; best = i; }
	}
	let cut = (best >= 0) ? best : mid;

	let a = substr(s, 0, cut);
	let b = substr(s, cut);
	let h = substr(b, 0, 1);
	if (h == '-' || h == '_' || h == '.' || h == ' ') {
		a += h;
		b = substr(b, 1);
	}
	return a + '\n' + b;
}

/*
 * 波形的历史：60 个采样点，落在 /tmp 的环形缓冲里。
 *
 * 为什么在路由器上做，不在面板上做：面板只能"看"一个当前值，它没有跨时间
 * 的状态。而"这条线在涨还是在跌"是 NET 首页最该回答的问题之一。
 *
 * 输出是**块字符**（▁▂▃▄▅▆▇█），不是图片。面板只有 box 和 text 两种图层、
 * 数值属性不接受表达式，画不出折线；字符是唯一能随数据变的东西。
 *
 * 列数 = 112px ÷ 每列字宽，块字符在 companion-sans 里是 **1em 全角**：
 *   6 列 → 18px 字（2026-10-30 的选法，柱子粗）
 *   12 列 → 9px 字（v19，柱子细一半）
 *   20 列 → 5.4px 字（v30，再细 40%：用户说"柱子有点宽，线要更柔和"）
 * 只能选一头：112px 是硬上限，列多了每列就矮。这条线回答的是"刚才有没有
 * 冲高"，绝对值在它上面那行大字里，所以每次都选细的那头。
 *
 * **算法本体不在这里。** 唯一的一份是 python 侧的 `panel/core/spark.py`，
 * 这里是它的 ucode 镜像——路由器跑 ucode，import 不了 Python，只能逐行
 * 照抄。下面这几个 `SPARK_*` 常量、以及 `sparkText()` 里的分档公式，都必须
 * 和那个文件一起改，否则同一块屏上 MAC 页和 NET 页的两根线会长得不一样
 * （v29 之前就是这样：一个线性、一个平方律）。改的时候对照：
 *
 *     spark.py           这里
 *     COLS = 20          SPARK_COLS = 20
 *     FLOOR_BPS          SPARK_FLOOR
 *     FLAT_RATIO 0.04    0.04
 *     MIN_LEVEL 3        lv < 3 → 3
 *     PAD \u3000         '\u3000'
 *     GUARD \u200B       SPARK_GUARD
 *     线性：p*16/1000    同左（16 档下不再用平方律，理由见 sparkText）
 *
 * `GUARD` 是 v32 加的，两端各一个零宽空格。**不是装饰**：Companion 画文字
 * 前会 `text.trim()`，全角空格在 JS 的空白集合里，左边的补位会被整段吃掉，
 * 整条线就左移若干列——上一帧的柱子留在右边，看起来就是"没刷新干净"。
 * 详见 spark.py 里 GUARD 的注释。
 *
 * 窗口由**面板的轮询间隔**决定（缓冲按次记，不按秒记）：1 秒轮询下
 * 60 个采样 = 60 秒。改了触发器间隔，这个窗口就跟着变——两边要一起想。
 *
 * 按窗口最大值归一化：绝对速率跨时段差两三个数量级，按固定量程画出来
 * 永远是一条贴底的线。
 */
const SPARK_N = 60;        /* 缓冲：60 × 1s = 60 秒（v19 起面板 1 秒一拉） */
const SPARK_COLS = 20;     /* 上屏列数：112px ÷ 5.376px 字号，20 列正好铺满 */
/* 每列吞几个采样。3 秒一列 → 60 秒的窗口落在 20 根柱子上；右侧那根是
   **正在填的那一格**（1~3 个采样），所以有人下载时它每秒都在动，
   而历史部分每 3 秒挪一格。列数和窗口不可兼得，这就是那个折中。 */
const SPARK_PER_COL = 3;
/* 归一化的地板，字节/秒。深夜只有 3KB/s 的心跳时，窗口最大值就是 3K，
   整条线会画成满格 ████——数字写着 3K，图写着"顶到上限"。128KB/s 约等于
   一条 1Mbps 的流，是"确实有人在用"的门槛。 */
const SPARK_FLOOR = 131072;

/* 单个采样的上限，**bit/秒**（注意不是字节/秒：v42 起缓存里存的是网口
   差分出来的 bit/s，v41 及以前是 nlbwmon 的字节/秒）。

   v42 的第一版忘了改单位，于是上限 419,430,400 被当成 bit/s ≈ 400 Mbps
   —— 实测内网跑到 1.3Gbps 时，**每一个采样都超限**，被 `saneRate` 全部
   换成"上一个采样"，数字就卡在 101.3M 一动不动。这个错很安静：值不为零、
   波形照常画（一条平线）、只是永远不涨。

   现在的上限按 10Gbps 定：这台路由的 LAN 侧是 10G 口（eth4/eth5 协商
   10000Mb），过桥满速约 9.4Gbps，10G 的 1.05 倍留一点余量。
   超过它的读数只可能是计数器重置，不是流量。 */
const SPARK_MAX = 10500000000;
/* 每个「方向对」一条历史：`.wan` / `.lan`，见 sparkUpdate 的参数。 */
const SPARK_FILE = '/tmp/netpanel-spark';
const BLOCKS = [ '▁', '▂', '▃', '▄', '▅', '▆', '▇', '█' ];
/* 两端的护栏，零宽空格（U+200B）。Companion 画文字前会 `trim()`，全角空格
   在空白集合里，补位被吃掉 → 字符串变短 → 左对齐整体左移 → 旧柱子留在屏上。
   零宽、非空白、advance = 0：只让 trim 停手，不改列位也不改总宽。
   不能用 U+FEFF（ZWNBSP，**在** trim 集合里）。 */
const SPARK_GUARD = '\u200b';

/* 不用开方了（2026-10-30 实测改回线性）：开方是给"12 个字符挤在 112px"
   那一版打的补丁，它把低值抬高、高值挤在一起 —— 改 6 列之后量程有余量，
   8 档里开方反而让整条线常年贴着 ▆▇█，看不出起伏。 */

function sparkText(arr) {
	if (!arr || !length(arr)) {
		/* 没有历史：一整排补位（不是空串）。空串会被 trim 成空串、被
		   `if(!I) return` 跳过，上一帧的柱子就留在屏上了。 */
		let blank = '';
		for (let i = 0; i < SPARK_COLS; i++) blank += '\u3000';
		let g = SPARK_GUARD + blank + SPARK_GUARD;
		return { hi: g, lo: g };
	}
	/* 每 SPARK_PER_COL 个采样压成一列，取这一组的**最大**值。取平均会把
	   尖峰抹平，而"刚才有没有冲上去"正是这条线要回答的。 */
	let cols = [];
	for (let i = 0; i < length(arr); i += SPARK_PER_COL) {
		let mx = 0;
		for (let j = i; j < i + SPARK_PER_COL && j < length(arr); j++) {
			let v = int(arr[j]);
			if (v > mx) mx = v;
		}
		push(cols, mx);
	}
	if (length(cols) > SPARK_COLS) cols = slice(cols, length(cols) - SPARK_COLS);

	let mx = 0;
	for (let v in cols) if (+v > mx) mx = +v;

	/* 先把每一列压成一个 0–16 的**档位**，最后统一查表拆成上下两排。
	   两排是 v30 加的：块字符 1em 见方，想细就得缩字号，缩字号连高度一起
	   缩——单排 20 列只剩 4.3px 的线，真机上就是一条贴底的虚线。拆成两排
	   之后每排 8 档、合起来 16 档，柱子 5.4px 宽 × 10.8px 高。 */
	let levels = [];
	if (mx <= 0) {
		/* 零流量：贴底一条，占位但不假装有起伏。 */
		for (let i = 0; i < length(cols); i++) push(levels, 0);
	} else {
		let mn = mx;
		for (let v in cols) if (+v < mn) mn = +v;

		/* 归一化的分母：峰值和地板取大的那个。见 SPARK_FLOOR 的注释——
		   没有它，深夜 3KB/s 的心跳会被放大成一整面 █。 */
		let span = (mx > SPARK_FLOOR) ? mx : SPARK_FLOOR;

		/* 稳到几乎没有起伏（比如上行一直在 2.4M）：画**一条平线**，不画满格。
		   按窗口最大值归一化的话，稳定信号每一格都等于最大值 → 二十格全 █，
		   一整面墙，读起来像"顶到上限了"。平线才是"稳"的样子。
		   平线画在半高（第 8 档 = 下排满格）：画在贴底会跟"真的没流量"混掉
		   —— 那是两件事。

		   阈值 15% → 4%（v19）：15% 是个很宽的门，日常 400M 上下浮 50M（12%）
		   也被判成"平的"，于是屏上长期一根平线，用户的原话是"看起来好像
		   没什么变化"。4% 只挡真正的恒定流（心跳、探针）。 */
		if (span - mn < span * 0.04) {
			for (let i = 0; i < length(cols); i++) push(levels, 8);
		} else {
			/* 有起伏：纵轴**线性**（v30 从平方律改回来）。
			   平方律是 8 档时代的补偿：8 档里顶部 30% 的变化占不到 2 格，
			   所以拿 p² 把顶部拉开。16 档之后一档是 6.25%，"400M 浮动 50M"
			   （12.5%）本身就是两档，不需要再拉。而平方律在 16 档下会把
			   **低段压死**：30% 的值平方后只剩 9%，落进最低档，一段从 0
			   爬起来的下坡就被画成一排等高的小桩，形状没了。线性还有个好处
			   是"半高 = 峰值的一半"，读起来不用换算。

			   最低画第 3 档（16 档里的 18.75%，约 1.6px），不画 1/16：5.4px
			   的字柱里 1/16 只有 0.34px，和相邻的高格之间是一道缝，"低"看
			   起来像"断了"。3/16 看得见，又和真正的零流量（贴底的 ▁）分得开。 */
			for (let v in cols) {
				let p = int(+v * 1000 / span);     /* 千分比，和 python 侧同口径 */
				let lv = int(p * 16 / 1000);
				if (lv < 3) lv = 3;
				if (lv > 16) lv = 16;
				push(levels, lv);
			}
		}
	}

	/* 拆成两排。档位 0–8 全画在下排（0 → ▁，8 → █）；9–16 下排固定满格，
	   上排画 1–8（9 → 上排 ▁）。块字符从底部生长、两排字框紧贴，上下两段
	   接起来就是一根连续的柱子。

	   不满 SPARK_COLS 列时左边补 U+3000（全角空格，正好 1em，和块字符同宽），
	   宽度不会因为"补了几格"而漂移；补最低档会假装那段时间是零流量。 */
	let hi = '', lo = '';
	for (let i = length(levels); i < SPARK_COLS; i++) { hi += '\u3000'; lo += '\u3000'; }
	/* 显式下标，不用 for-in：ucode 的 for-in 遍历的是**值**（上面 `+v` 的
	   写法依赖这一点），而这里两排的拆分要按下标取值，用下标更不容易读错。 */
	for (let i = 0; i < length(levels); i++) {
		let lv = levels[i];
		if (lv <= 0) { hi += '\u3000'; lo += BLOCKS[0]; }
		else if (lv <= 8) { hi += '\u3000'; lo += BLOCKS[lv - 1]; }
		else { hi += BLOCKS[lv - 9]; lo += BLOCKS[7]; }
	}
	return { hi: SPARK_GUARD + hi + SPARK_GUARD,
	         lo: SPARK_GUARD + lo + SPARK_GUARD };
}

/* 进门处的体检：负数和超过 SPARK_MAX（bit/s）的读数按"上一个采样"处理。
   丢成 0 会画出一个假的谷底，沿用上一个值才是"这次没读到"。 */
function saneRate(v, hist) {
	let n = int(v || 0);
	if (n >= 0 && n <= SPARK_MAX) return n;
	let k = length(hist);
	return (k > 0) ? int(hist[k - 1]) : 0;
}

/* v42：两对速率 → 两个独立的历史缓冲。
 *
 * 公网和内网各有一对上下行，波形不能共用一个环形缓冲——共用的话内网那根线
 * 的峰值会去归一化公网那根柱子，两条线互相污染，而且它们量级差两个数量级
 * （公网几十 Mbps、内网常常是 0），混在一起画出来内网那条永远贴底。
 *
 * 文件名按通道名分：`/tmp/netpanel-spark.wan.json` / `.lan.json`。
 * 旧的单文件（`/tmp/netpanel-spark.json`）不再读写，重启后自然消失。 */
function sparkUpdate(chan, down, up) {
	let h = safeJson(SPARK_FILE + '.' + chan + '.json') || { down: [], up: [] };
	/* **数字和波形走同一道过滤**。只过滤波形不过滤数字的话，屏上会出现
	   "上行 13.2G"配一条正常的线——数字是垃圾、图是对的，比两个都错还
	   难查。（2026-11-11 上机就这样：`total.tx_bps` 吐出 13.2Gbps。） */
	let rd = saneRate(down, h.down);
	let ru = saneRate(up, h.up);
	push(h.down, rd);
	push(h.up, ru);
	if (length(h.down) > SPARK_N) h.down = slice(h.down, length(h.down) - SPARK_N);
	if (length(h.up) > SPARK_N) h.up = slice(h.up, length(h.up) - SPARK_N);
	fs.writefile(SPARK_FILE + '.' + chan + '.json', sprintf('%J', h));
	return { down: sparkText(h.down), up: sparkText(h.up), rate_dn: rd, rate_up: ru };
}

let traffic = safeJson(ARGV[0]);
let sysd = safeJson(ARGV[1]);

if (!traffic || !sysd) {
	let off = {
		status: 'OFFLINE', ts: '', down: '–', up: '–',
		down_bps: 0, up_bps: 0, hosts: 0, leases: 0, conns: 0, conns_pct: 0,
		cpu: 0, mem: 0, temp: 0, load: '–', uptime: '–',
		wan_ip: '–', wan_state: 'DOWN',
		lan_down: '–', lan_up: '–', lan_down_bps: 0, lan_up_bps: 0,
		lan_dn: '', lan_dn_hi: '', lan_up_spark: '', lan_up_spark_hi: '',
		lat_gw: '—', lat_wan: '—', loss_gw: 100, loss_wan: 100, lat_age: 0,
		lat_lan: '—', lat_gh: '—', loss_lan: 100, loss_gh: 100,
		if_err: 0, if_drop: 0, if_carrier: 0, if_carrier_total: 0,
		spark_dn: '', spark_dn_hi: '', spark_up: '', spark_up_hi: ''
	};
	for (let i = 1; i <= 8; i++) {
		off['t' + i + '_name'] = '–'; off['t' + i + '_full'] = '–';
		off['t' + i + '_ip'] = '–'; off['t' + i + '_down'] = '–';
		off['t' + i + '_up'] = '–'; off['t' + i + '_pct'] = 0;
		off['t' + i + '_key'] = '';
	}
	print(sprintf('%J\n', off));
	exit(0);
}

let total = traffic.total || {};
let sysinfo = sysd.sys || {};
let net = sysd.net || {};
let wan = sysd.wan || {};
let wanIp = wan.ip || '';

/* nlbwmon also bills the pppoe side as a host: drop the uplink itself. */
let hosts = [];
for (let h in (traffic.hosts || [])) {
	let ip = h.ip || '';
	if (ip != '' && (ip == wanIp || substr(ip, 0, 3) == '10.')) continue;
	push(hosts, h);
}

/* rtt arrives in tenths of a millisecond (89 = 8.9ms); -1 means the probe failed */
function rttText(v) {
	if (v == null || v < 0) return '—';
	if (v < 10) return sprintf('0.%d', v);
	return sprintf('%d.%d', int(v / 10), v % 10);
}

let ping = sysd.ping || {};
let ifstat = sysd.ifstat || {};

let lt = localtime(time());

/* 速率两对，来源换了（v42）
 *
 * 以前：`total.rx_bps` / `total.tx_bps` —— nlbwmon 按主机加总。
 *       那个数**漏掉路由器自己**、**混进内网互传**，和路由器后台永远对不上
 *       （2026-11-15 实测 16.6 vs 25.1～49.3 Mbps；在路由上 wget 一个
 *       15MB 的文件，WAN 计数涨 15MB 而 nlbwmon 只涨 81KB）。
 * 现在：`sysd.rate` —— netstat.uc 拿 `pppoe-wan` 与 **LAN 物理口求和**的
 *       计数器跨请求差分算出来的，公网直接用 WAN 口，内网是物理口减公网。
 *
 * `total` 还留着：Top 榜（t1..t8）继续用 nlbwmon，那本来就是"哪台机器在
 * 吃流量"，按主机算才对。
 */
let ifr = sysd.rate || {};

/* 波形先进门（它顺手做了采样体检），数字再用它过滤后的值。
   顺序不能反：先写 `human(...)` 再让 sparkUpdate 自己过滤，屏上就会出现
   "上行 13.2G"配一条正常的线。 */
let sparkWan = sparkUpdate('wan', ifr.wan_down, ifr.wan_up);
/* 内网也有一对（虽然两个值必然相等，见 netstat.uc —— 那是"同一批字节
   的两个视角"，不是 bug）。两个方向各自一条历史，归一化互不干扰。 */
let sparkLan = sparkUpdate('lan', ifr.lan_down, ifr.lan_up);
let spark = sparkWan;
let out = {
	status: (length(hosts) > 0 || +(traffic.hosts_total || 0) > 0) ? 'OK' : 'STALE',
	ts: sprintf('%02d:%02d', lt.hour, lt.min),
	down: human(spark.rate_dn), up: human(spark.rate_up),
	down_bps: int(spark.rate_dn), up_bps: int(spark.rate_up),
	lan_down: human(sparkLan.rate_dn), lan_up: human(sparkLan.rate_up),
	lan_down_bps: int(sparkLan.rate_dn), lan_up_bps: int(sparkLan.rate_up),
	hosts: int(traffic.hosts_total || 0),
	leases: int(net.leases || 0),
	conns: int(net.conns || 0),
	conns_pct: (net.conns_max ? int(net.conns * 100 / net.conns_max) : 0),
	cpu: int(sysinfo.cpu || 0),
	mem: int(sysinfo.mem_pct || 0),
	temp: int(sysinfo.temp_max || 0),
	load: sprintf('%d.%02d', int((sysinfo.load_h[0] || 0) / 100), (sysinfo.load_h[0] || 0) % 100),
	uptime: '',
	wan_ip: wanIp || '–',
	wan_state: (wan.up == true) ? 'UP' : 'DOWN',
	lat_gw: rttText(ping.gw), lat_wan: rttText(ping.wan),
	loss_gw: int(ping.gw_loss || 0), loss_wan: int(ping.wan_loss || 0),
	lat_age: int(ping.age || 0),
	/* v42：两条新的延迟。到 NAS 是内网的地板，到 GitHub 是"出国这条线
	   现在顺不顺"。两者都带 loss —— GitHub 那边丢包是常态，读数必须和
	   丢包一起看，否则 75ms 会被读成"网络没问题"。 */
	lat_lan: rttText(ping.lan), lat_gh: rttText(ping.gh),
	loss_lan: int(ping.lan_loss || 0), loss_gh: int(ping.gh_loss || 0),
	if_err: int(ifstat.err_delta || 0),
	if_drop: int(ifstat.drop_delta || 0),
	if_carrier: int(ifstat.carrier_delta || 0),
	if_carrier_total: int(ifstat.carrier_total || 0)
};

/* 波形是两排：`_hi` 画在上面、不带后缀的画在下面，合起来 16 档。 */
out.spark_dn = spark.down.lo;
out.spark_dn_hi = spark.down.hi;
out.spark_up = spark.up.lo;
out.spark_up_hi = spark.up.hi;
/* 内网的波形。数字叫 `lan_down`/`lan_up`，波形叫 `lan_dn`/`lan_up_spark`
   ——短一半的名字，一眼分得出"这是图，不是数"。 */
out.lan_dn = sparkLan.down.lo;
out.lan_dn_hi = sparkLan.down.hi;
out.lan_up_spark = sparkLan.up.lo;
out.lan_up_spark_hi = sparkLan.up.hi;

let up_s = int(sysinfo.uptime || 0);
out.uptime = (up_s >= 86400) ? sprintf('%d.%dd', int(up_s / 86400), int((up_s % 86400) / 8640))
                             : sprintf('%dh', int(up_s / 3600));

/*
 * Eight hosts, not three: the four 176x124 touch strips show four at a time and
 * a knob pages to the rest.
 *
 * pct is each host's share of *attributed* LAN traffic, not of the WAN total.
 * The WAN total includes the PPPoE uplink entry that gets filtered out above,
 * and on this topology that entry swallows most of the bytes (anything NATed on
 * the bypass router never appears per-host). Dividing by the total therefore
 * pinned every strip's progress bar near zero and made the whole row useless.
 */
let host_sum = 0;
for (let h in hosts) host_sum += int(h.rx_bps || 0) + int(h.tx_bps || 0);

for (let i = 1; i <= 8; i++) {
	let h = hosts[i - 1];
	if (!h) {
		out['t' + i + '_name'] = '–'; out['t' + i + '_full'] = '–';
		out['t' + i + '_ip'] = '–'; out['t' + i + '_down'] = '–';
		out['t' + i + '_up'] = '–'; out['t' + i + '_pct'] = 0;
		continue;
	}

	let ip = h.ip || '';
	let full = (h.name && length(h.name)) ? h.name : '';
	if (!length(full)) {
		/*
		 * 没反解出名字：给完整 IP。
		 * 上一版只给最后一段（"10.0.0.8" -> ".8"），屏幕上就是一个孤零零
		 * 的 ".8"，看的人只能猜。省下 14 个字符换来一句看不懂，不值。
		 */
		full = ip || ('mac·' + substr(h.mac || '?', 12));
	}
	out['t' + i + '_full'] = full;
	out['t' + i + '_ip'] = ip || '–';
	out['t' + i + '_name'] = wrapName(full, 9);
	/*
	 * key = 这台机器的**身份**，面板的详情页靠它绑定"我正在看哪一台"。
	 *
	 * 为什么不是序号：Top 榜每 5 秒按流量重排一次，用序号当身份等于
	 * "每 5 秒换一个对象"——面板上表现为"我明明在看 NAS，数字突然变成
	 * 电视的"。MAC 不带冒号（表达式里少一处转义），取不到就用 IP。
	 */
	out['t' + i + '_key'] = substr(h.mac || '', 0, 100) || ip || full;
	out['t' + i + '_down'] = human(h.rx_bps);
	out['t' + i + '_up'] = human(h.tx_bps);
	let hb = int(h.rx_bps || 0) + int(h.tx_bps || 0);
	out['t' + i + '_pct'] = (host_sum > 0) ? int(hb * 100 / host_sum) : 0;
}

print(sprintf('%J\n', out));
