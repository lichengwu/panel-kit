#!/usr/bin/env node
/**
 * n4-keys — 给 Companion 网页模拟器补上「旋钮的键盘」
 *
 * 为什么需要这个：Companion 5.1 的模拟器页面自己只监听按下/松开
 *（`_emulatorId.lazy-*.js` 里那张 O 表只把键位映射到格子），
 * 前端 bundle 里既没有 wheel/deltaY 也没有旋转手势，旋钮在网页上按不动。
 * 而 REST 有 `POST /api/location/<页>/<行>/<列>/rotate-left|right`，
 * 所以补一层「按键 → 发 HTTP」就行。
 *
 * 麻烦的是页号：rotate 接口不接受「当前页」，必须给数字；给 0 是 204 空转。
 * 但库里的 `surfaces.groupConfig.last_page_id` 会跟着翻页写回
 *（实测点 K4 后 `pg…001` → `pg…019`），所以页号从 sqlite 读，不用人记。
 *
 * 用法：
 *   node tools/n4-keys.js                # 打开 Chrome 跑 n4view1
 *   node tools/n4-keys.js --surface ...  # 换一台模拟器
 *
 * 键位：
 *   1-8 / QWERTY / ASDFGH / ZXCVBN  → Companion 原生按下-松开
 *   [ ]                              → 左旋 / 右旋，作用在鼠标最后停留的格子
 *                                       （不在旋钮行就退回 K1，行号 3）
 *   \                                → 重新读页号，刷新左下角提示条
 *
 * 边界（2026-10-28 实测，别指望它超过这条线）：
 *   REST 的 rotate 是 `pressControl(id, …, NA)`——**没有 surface 上下文**。
 *   所以动作里凡是 `surfaceId: "self"` 的都不生效：
 *     · set_brightness → 真机亮度不变（实证：rotate 后 surfaces.config.brightness 不动）
 *     · set_page       → 不换页（实证：K3/K4 rotate 后 last_page_id 不动）
 *   还能生效的：写变量（K1 的 ui_bri）、http 请求（K2 取 CGI）。
 *   想要"键盘转旋钮 = 真机转旋钮"，只有两条路：手转真机；或做一个
 *   真正的 surface 插件（有 surface 上下文，rotate 事件齐全）。
 *   本工具的定位：在网页上验证"旋钮绑的动作对不对"，不冒充整机。
 *
 * ⚠ 第二条路已经走完了：见 surfaces/n4-virtual（装：scripts/install-surface.sh，
 *   用法见 docs/框架-面板即代码.md §5.5）。那边同样按 `[` `]`，但换页和亮度
 *   都会真的动。这个工具保留给"不想装模块、只要一个临时按键壳"的场合。
 */
'use strict';

const fs = require('fs');
const path = require('path');
const os = require('os');
const { execFile } = require('child_process');

const COMPANION = 'http://127.0.0.1:8000';
const DB = path.join(
  os.homedir(),
  'Library/Application Support/companion/v5.1/db.sqlite'
);
const ROTARY_ROW = 3; // 面板里旋钮固定在第四行（0 基）

function arg(name, dflt) {
  const i = process.argv.indexOf(name);
  return i > 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt;
}
const SURFACE = arg('--surface', 'emulator:n4view1');

function loadPlaywright() {
  const tries = [];
  if (process.env.PLAYWRIGHT_CORE) tries.push(process.env.PLAYWRIGHT_CORE);
  tries.push('playwright-core', 'playwright');
  for (const t of tries) {
    try {
      return require(t);
    } catch {}
  }
  throw new Error('找不到 playwright-core；设 PLAYWRIGHT_CORE=<路径> 或 npm i -D playwright-core');
}

function sql(query) {
  return new Promise((resolve, reject) => {
    execFile('sqlite3', [DB, query], (err, stdout) =>
      err ? reject(err) : resolve(stdout.trim())
    );
  });
}

async function currentPage() {
  const raw = await sql(
    `select json_extract(value,'$.groupConfig.last_page_id') from surfaces where id='${SURFACE}'`
  );
  const n = Number(String(raw).replace(/\D/g, ''));
  if (!n) throw new Error(`读不到 ${SURFACE} 的当前页（last_page_id=${raw}）`);
  return n;
}

async function rotate(row, col, dir) {
  const page = await currentPage();
  const url = `${COMPANION}/api/location/${page}/${row}/${col}/rotate-${dir}`;
  const r = await fetch(url, { method: 'POST' });
  // 动作若是 set_page，HTTP 路径下不会生效；等一拍再看页号，好让 HUD 说实话
  await new Promise((res) => setTimeout(res, 250));
  const after = await currentPage().catch(() => page);
  return { page: after, from: page, status: r.status, moved: after !== page };
}

const INJECT = `
(() => {
  if (window.__n4keys) return;
  window.__n4keys = true;

  const cols = () => {
    const g = document.querySelector('.buttongrid');
    if (!g) return 8;
    const t = getComputedStyle(g).gridTemplateColumns.split(' ').filter(Boolean);
    return Math.max(1, t.length);
  };
  let hover = null;          // { row, col } 鼠标最后停留的格子
  let target = { row: ${ROTARY_ROW}, col: 0 };
  let page = null;

  document.addEventListener('pointerover', (e) => {
    const cell = e.target instanceof Element && e.target.closest('.button-control');
    if (!cell) return;
    const grid = cell.closest('.buttongrid');
    if (!grid) return;
    const n = [...grid.children].indexOf(cell);
    if (n < 0) return;
    const c = cols();
    hover = { row: Math.floor(n / c), col: n % c };
    if (hover.row === ${ROTARY_ROW}) target = hover;
    hud();
  }, true);

  const bar = document.createElement('div');
  bar.style.cssText = [
    'position:fixed','left:12px','bottom:12px','z-index:2147483647',
    'padding:6px 10px','border-radius:8px','background:rgba(12,13,18,.82)',
    'color:#d5d7e0','font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace',
    'pointer-events:none','white-space:pre','box-shadow:0 2px 10px rgba(0,0,0,.5)'
  ].join(';');
  function hud(extra) {
    bar.textContent =
      '页 ' + (page ?? '?') +
      ' · 旋钮 K' + (target.col + 1) +
      '（' + target.row + '/' + target.col + '）' +
      ' · [ 左旋   ] 右旋' + (extra ? '\\n' + extra : '');
    document.body.appendChild(bar);
  }

  const ready = () => document.querySelector('.buttongrid');

  document.addEventListener('keydown', (e) => {
    if (!ready() || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key !== '[' && e.key !== ']' && e.key !== '\\\\') return;
    e.preventDefault();
    e.stopPropagation();

    if (e.key === '\\\\') {
      Promise.resolve(window.__n4read()).then((p) => { page = p; hud(); });
      return;
    }
    const dir = e.key === '[' ? 'left' : 'right';
    Promise.resolve(window.__n4rotate(target.row, target.col, dir)).then((r) => {
      if (!r) return;
      page = r.page;
      const head = (r.status === 200 ? '✓' : '× ' + r.status) +
                   ' rotate-' + dir + ' @' + target.row + '/' + target.col;
      const tail = r.from === r.page ? '' : ' · 页 ' + r.from + '→' + r.page;
      hud(head + tail);
    });
  }, true);

  // 首屏读一次页号
  const boot = setInterval(() => {
    if (!ready()) return;
    clearInterval(boot);
    Promise.resolve(window.__n4read()).then((p) => { page = p; hud(); });
  }, 300);
})();
`;

async function main() {
  const { chromium } = loadPlaywright();

  // 有头窗口必须用真 Chrome：本机只装了 chromium_headless_shell，开不出窗口
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: false,
    args: ['--window-size=1180,820'],
  });
  const ctx = await browser.newContext({ viewport: { width: 1180, height: 760 } });
  const page = await ctx.newPage();

  await page.exposeFunction('__n4rotate', (row, col, dir) =>
    rotate(row, col, dir).catch((e) => ({ page: null, status: -1, error: String(e) }))
  );
  await page.exposeFunction('__n4read', () => currentPage().catch(() => null));
  await page.addInitScript({ content: INJECT });

  page.on('console', (m) => {
    const t = m.text();
    if (/emulator:(press|release)/.test(t)) console.log('  ' + t);
  });

  await page.goto(`${COMPANION}/emulator/${SURFACE.replace(/^emulator:/, '')}`, {
    waitUntil: 'domcontentloaded',
  });

  const first = await currentPage();
  console.log(`n4-keys 就绪：${SURFACE} · 当前第 ${first} 页`);
  console.log('  鼠标停到旋钮格上，按 [ 左旋 / ] 右旋；数字与字母键照旧按格子。');
  console.log('  关掉这个窗口即结束。');

  browser.on('disconnected', () => process.exit(0));
}

if (require.main === module) {
  main().catch((e) => {
    console.error(String(e && e.message ? e.message : e));
    process.exit(1);
  });
}

module.exports = { INJECT, currentPage, rotate, ROTARY_ROW, DB, SURFACE };
