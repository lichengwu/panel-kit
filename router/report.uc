#!/usr/bin/ucode
'use strict';

/*
 * report.uc - annotate `nlbw -c json` output with host names and rates.
 *
 * ARGV: <group> <raw-json-path> <hosthints-json-path> [topN]
 *
 * nlbwmon only flushes its in-memory counters to disk every commit_interval
 * (5m on this box, deliberately not shorter: the overlay lives on a USB device
 * without TRIM).  A counter therefore only moves in ~5 minute steps.
 *
 * To keep the panel from showing 0,0,0,0,spike we do not divide by the time
 * since the previous *call*.  We remember, per host, the last observation and
 * when it was taken, and divide by the interval during which the bytes really
 * accrued.  Until the counters move again the previous rate is reported, with
 * an "age" telling how stale that observation is (the panel greys it out past
 * a couple of minutes).
 */

import * as fs from 'fs';

function safeJson(path) {
	let txt = fs.readfile(path);
	if (!txt || length(txt) < 2) return null;
	try { return json(txt); } catch (e) { return null; }
}

function shortName(n) {
	let s = replace(n, /\.lan$/, '');
	s = replace(s, /\.local$/, '');
	return s;
}

let group    = ARGV[0] || 'host';
let rawPath  = ARGV[1];
let hintPath = ARGV[2];
let topN     = +(ARGV[3] || 25);

let raw = safeJson(rawPath);
if (!raw || !raw.columns || !raw.data) {
	print('{"error":"nlbw returned no data"}\n');
	exit(1);
}

let idx = {};
for (let i = 0; i < length(raw.columns); i++) idx[raw.columns[i]] = i;

let names = {};
let hints = safeJson(hintPath);
if (hints) {
	for (let k in keys(hints)) {
		let h = hints[k];
		if (h && h.name) names[lc(k)] = shortName(h.name);
	}
}

let statePath = '/tmp/nlbw.rate.' + group + '.json';
let st = safeJson(statePath) || {};
let obsv = st.o || {};          /* key -> [rx, tx, ts, rx_bps, tx_bps] */
let now = time();

let rows = [], newObsv = {};
let totRx = 0, totTx = 0, totRxBps = 0, totTxBps = 0;

for (let r in raw.data) {
	let mac = '', ip = '', key = '';
	if (group == 'host')     { mac = r[idx.mac] || ''; ip = r[idx.ip] || ''; key = lc(mac); }
	else if (group == 'mac') { mac = r[idx.mac] || ''; key = lc(mac); }
	else if (group == 'ip')  { ip = r[idx.ip] || ''; key = ip; }
	else                     { key = r[idx.proto] || ''; }

	let rx = +(r[idx.rx_bytes] || 0);
	let tx = +(r[idx.tx_bytes] || 0);
	let conns = +(r[idx.conns] || 0);

	let o = obsv[key];
	let rxb = 0, txb = 0, obsTs = now, age = 0;

	if (!o) {
		newObsv[key] = [rx, tx, now, 0, 0];
	}
	else if (rx == o[0] && tx == o[1]) {
		/*
		 * Counters did not move. Reuse the last computed rate for a while,
		 * then drop it to zero: nlbwmon refreshes its in-memory table every
		 * 30s, so a genuinely idle host sits still for several refreshes, but
		 * a host that stops dead must not keep its final rate forever. One
		 * such ghost was advertising 13 Mbps - 94% of the whole bar - long
		 * after it had gone silent.
		 */
		age = now - o[2];
		if (age <= 90) {
			rxb = o[3]; txb = o[4]; obsTs = o[2];
			newObsv[key] = o;
		}
		else {
			/* keep o[2] so the idle clock keeps running instead of resetting */
			newObsv[key] = [rx, tx, o[2], 0, 0];
		}
	}
	else {
		/*
		 * Rate = delta / elapsed, but only across a full nlbwmon refresh
		 * period. nlbwmon rebuilds its in-memory table every 30s, so a caller
		 * polling faster than that sees the counter sit still, then jump once.
		 * Dividing that jump by a short span overstated a 2 Mbps link as
		 * 15.6 Mbps. Below one full period we keep the previous baseline AND
		 * the previous rate, so bytes are neither lost nor double counted.
		 */
		let span = now - o[2];
		if (span >= 28) {
			if (rx > o[0]) rxb = int((rx - o[0]) * 8 / span);
			if (tx > o[1]) txb = int((tx - o[1]) * 8 / span);
			newObsv[key] = [rx, tx, now, rxb, txb];
		}
		else {
			rxb = o[3]; txb = o[4]; obsTs = o[2]; age = now - o[2];
			newObsv[key] = o;
		}
	}

	totRx += rx; totTx += tx; totRxBps += rxb; totTxBps += txb;

	push(rows, {
		mac: mac, ip: ip, name: (names[key] || ''),
		conns: conns, rx: rx, tx: tx,
		rx_bps: rxb, tx_bps: txb, age: age
	});
}

sort(rows, (a, b) => {
	let d = (b.rx_bps + b.tx_bps) - (a.rx_bps + a.tx_bps);
	if (d != 0) return d;
	return (b.rx + b.tx) - (a.rx + a.tx);
});

let shown = (topN > 0 && length(rows) > topN) ? slice(rows, 0, topN) : rows;

try { fs.writefile(statePath, sprintf('%J', { ts: now, o: newObsv })); } catch (e) {}

print(sprintf('%J\n', {
	ts: now, group: group,
	period: st.period || '',
	hosts_total: length(rows),
	total: { rx: totRx, tx: totTx, rx_bps: totRxBps, tx_bps: totTxBps },
	hosts: shown
}));
