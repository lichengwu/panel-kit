'use strict'

/**
 * N4 虚拟面板 —— 给 Companion 用的 surface 模块（假设备）。
 *
 * 为什么需要它：
 *   Companion 的 HTTP REST（/api/location/:p/:r/:c/rotate-*）在调
 *   `rotateControl(controlId, delta, surfaceId)` 时 surfaceId 传的是 undefined。
 *   于是动作里 `surfaceId: "self"` 的那一类（set_page / set_brightness）
 *   会静默空转 —— 变量改了、命令发了，屏幕和亮度就是不动。
 *   只有**面板层自己发出**的输入才带 surfaceId（Surface/Handler.ts 里
 *   `pressControl(controlId, pressed, this.surfaceId)`）。
 *   而 Companion 自带的 emulator 面板只有 click、没有 rotate，且不能改。
 *
 *   所以这里做一台"真设备"：一个 surface 模块，内部起 HTTP 服务供网页访问，
 *   网页上的按键与旋钮通过 SurfaceContext 的 keyDownById / rotateLeftById
 *   发出去 —— 走的是面板层，因此动作里的 self 全部有效。
 *
 * 协议要点（@companion-surface/base 1.4）：
 *   module.exports = { init, destroy, scanForSurfaces, openSurface }
 *   openSurface 返回 { surface, registerProps }
 *   registerProps.surfaceLayout.controls 的 key 是 controlId，我用 "行/列"。
 *
 * 网页：http://127.0.0.1:8765/     （N4V_HOST=0.0.0.0 可放开到局域网）
 */

const http = require('node:http')
const fs = require('node:fs')
const path = require('node:path')

const ROWS = 4
const COLUMNS = 5
/**
 * 第 4 行（index 3）是旋钮行，其余是可按下的格子。
 *
 * 四行在这套面板里的语义（同名 slot 见 panel/core/build.py）：
 *   第 0–1 行  c0..c9   内容格，按下有动作（跳详情 / 切出口 / 进场景）
 *   第 2 行    h1..h4   旋钮的状态条屏（HUD），**按下没有动作**，纯显示
 *   第 3 行    k1..k4   旋钮，按下和旋转都有动作
 *
 * 这个划分曾经害我查了半天"按键不触发动作"：按 2/3 是 h4，日志里
 * `found 0 actions` —— 链路是通的，只是那一格的设计就是一个条屏。
 */
const ROTARY_ROW = 3
const BTN = 80
const DEFAULT_PORT = 8765
const DEFAULT_SURFACE_ID = 'n4virtual:bench'

const PORT = Number(process.env.N4V_PORT || DEFAULT_PORT)
const HOST = process.env.N4V_HOST || '127.0.0.1'

function log(...args) {
	console.log('[n4v]', ...args)
}

/* ------------------------------------------------------------------ *
 * 状态
 * ------------------------------------------------------------------ */

/** @type {any} 当前 surface 的 SurfaceContext，网页输入靠它发回 Companion */
let surfaceCtx = null
/** @type {any} 当前 surface 实例，draw 落在这里 */
let currentSurface = null

/** controlId -> { buf: Buffer|null, w, h, v, page, pressed, text, color } */
const cells = new Map()
/** 单调递增版本号：任何一格的画面变了就 +1 */
let version = 0
let pageNumber = null
let brightnessPct = 100
let connectedAt = 0
let lastDrawAt = 0
let drawCount = 0

function idAt(row, column) {
	return `${row}/${column}`
}

function bump() {
	version++
}

/* ------------------------------------------------------------------ *
 * layout
 * ------------------------------------------------------------------ */

function buildLayout() {
	const controls = {}
	for (let r = 0; r < ROWS; r++) {
		for (let c = 0; c < COLUMNS; c++) {
			controls[idAt(r, c)] = { row: r, column: c }
		}
	}
	return {
		stylePresets: {
			// rgba 而不是 rgb：网页端直接 putImageData，不需要任何图像解码
			default: { bitmap: { w: BTN, h: BTN, format: 'rgba' } },
		},
		controls,
	}
}

/* ------------------------------------------------------------------ *
 * surface 实例
 * ------------------------------------------------------------------ */

class VirtualN4Surface {
	constructor(surfaceId, ctx) {
		this.surfaceId = surfaceId
		this.productName = 'N4 虚拟面板'
		this.ctx = ctx
	}

	async init() {
		log('surface init', this.surfaceId)
	}

	async updateConfig(config) {
		this.config = config
	}

	async ready() {
		log('surface ready', this.surfaceId)
	}

	async close() {
		log('surface close', this.surfaceId)
		if (currentSurface === this) {
			currentSurface = null
			surfaceCtx = null
		}
	}

	async setBrightness(percent) {
		brightnessPct = Math.max(0, Math.min(100, Number(percent) || 0))
		bump()
	}

	async blank() {
		cells.clear()
		bump()
	}

	async draw(signal, props) {
		if (signal && signal.aborted) return
		drawCount++
		lastDrawAt = Date.now()

		const controlId = props.controlId
		if (typeof controlId !== 'string') return

		let buf = null
		let w = BTN
		let h = BTN
		if (props.image && props.image.byteLength) {
			buf = Buffer.from(props.image.buffer, props.image.byteOffset, props.image.byteLength)
			// 反推尺寸：rgba 4 字节/像素
			const px = Math.floor(buf.length / 4)
			const side = Math.round(Math.sqrt(px))
			if (side > 0 && side * side === px) {
				w = side
				h = side
			}
		}

		const prev = cells.get(controlId)
		const same = prev && prev.w === w && prev.h === h && prev.pressed === !!props.pressed &&
			((!prev.buf && !buf) || (prev.buf && buf && prev.buf.length === buf.length && prev.buf.equals(buf)))
		if (same) return

		cells.set(controlId, {
			buf,
			w,
			h,
			v: ++version,
			pressed: !!props.pressed,
			text: typeof props.text === 'string' ? props.text : null,
			color: typeof props.color === 'string' ? props.color : null,
		})

		if (typeof props.pageNumber === 'number' && props.pageNumber !== pageNumber) {
			pageNumber = props.pageNumber
			bump()
		}
	}

	async showStatus() {
		/* 不用 */
	}

	async checkForFirmwareUpdates() {
		return null
	}
}

/* ------------------------------------------------------------------ *
 * 插件入口
 * ------------------------------------------------------------------ */

const PLUGIN_INFO = { id: DEFAULT_SURFACE_ID }

const plugin = {
	async init() {
		log('plugin init')
		startHttp()
	},

	async destroy() {
		log('plugin destroy')
		if (httpServer) {
			httpServer.close()
			httpServer = null
		}
	},

	/**
	 * 不扫硬件，永远返回一台虚拟设备。
	 * host 侧同时认 deviceHandle（SDK 叫法）和 devicePath（Controller 用的字段），
	 * 两个都给，省得版本差异导致 "has no device path, skipping"。
	 */
	async scanForSurfaces() {
		return [
			{
				surfaceId: DEFAULT_SURFACE_ID,
				description: 'N4 虚拟面板',
				deviceHandle: DEFAULT_SURFACE_ID,
				devicePath: DEFAULT_SURFACE_ID,
				pluginInfo: PLUGIN_INFO,
			},
		]
	},

	async openSurface(surfaceId, pluginInfo, context) {
		const surface = new VirtualN4Surface(surfaceId, context)
		currentSurface = surface
		surfaceCtx = context
		connectedAt = Date.now()
		cells.clear()
		bump()
		log('openSurface', surfaceId)

		return {
			surface,
			registerProps: {
				brightness: true,
				surfaceLayout: buildLayout(),
				pincodeMap: null,
				location: null,
				configFields: null,
			},
		}
	},
}

module.exports = plugin

/* ------------------------------------------------------------------ *
 * HTTP：网页与插件之间的那条线
 * ------------------------------------------------------------------ */

/** @type {import('node:http').Server|null} */
let httpServer = null

function parseCellId(raw) {
	const m = /^(\d+)\/(\d+)$/.exec(String(raw || ''))
	if (!m) return null
	const row = Number(m[1])
	const column = Number(m[2])
	if (row < 0 || row >= ROWS || column < 0 || column >= COLUMNS) return null
	return { row, column, id: idAt(row, column) }
}

function snapshot(since) {
	const changed = {}
	let sent = 0
	for (const [id, cell] of cells) {
		if (cell.v <= since) continue
		sent++
		changed[id] = {
			v: cell.v,
			w: cell.w,
			h: cell.h,
			pressed: cell.pressed,
			text: cell.text,
			color: cell.color,
			data: cell.buf ? cell.buf.toString('base64') : null,
		}
	}
	return {
		v: version,
		page: pageNumber,
		brightness: brightnessPct,
		surfaceId: currentSurface ? currentSurface.surfaceId : null,
		live: !!surfaceCtx,
		rows: ROWS,
		columns: COLUMNS,
		rotaryRow: ROTARY_ROW,
		lastDrawAt,
		drawCount,
		sent,
		cells: changed,
	}
}

function sendJson(res, code, obj) {
	const body = JSON.stringify(obj)
	res.writeHead(code, {
		'Content-Type': 'application/json; charset=utf-8',
		'Cache-Control': 'no-store',
		'Content-Length': Buffer.byteLength(body),
	})
	res.end(body)
}

function handleInput(payload) {
	const ctx = surfaceCtx
	if (!ctx) return { ok: false, error: 'no surface open' }

	const kind = payload && payload.kind
	const target = parseCellId(payload && payload.id)
	if (!target) return { ok: false, error: 'bad id' }

	try {
		if (kind === 'down') {
			ctx.keyDownById(target.id)
		} else if (kind === 'up') {
			ctx.keyUpById(target.id)
		} else if (kind === 'press') {
			ctx.keyDownUpById(target.id)
		} else if (kind === 'rotate') {
			if (target.row !== ROTARY_ROW) return { ok: false, error: 'not a rotary row' }
			const dir = payload.dir === 'right' ? 'right' : 'left'
			if (dir === 'left') ctx.rotateLeftById(target.id, 1)
			else ctx.rotateRightById(target.id, 1)
		} else {
			return { ok: false, error: 'bad kind' }
		}
	} catch (e) {
		return { ok: false, error: String(e && e.message ? e.message : e) }
	}
	return { ok: true }
}

function readBody(req) {
	return new Promise((resolve, reject) => {
		const chunks = []
		let size = 0
		req.on('data', (c) => {
			size += c.length
			if (size > 64 * 1024) {
				reject(new Error('body too large'))
				req.destroy()
				return
			}
			chunks.push(c)
		})
		req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')))
		req.on('error', reject)
	})
}

function hostAllowed(req) {
	if (HOST === '0.0.0.0') return true
	const h = String(req.headers.host || '').replace(/:\d+$/, '')
	return h === '127.0.0.1' || h === 'localhost' || h === '[::1]' || h === '::1'
}

function startHttp() {
	if (httpServer) return
	httpServer = http.createServer(async (req, res) => {
		// DNS-rebinding / drive-by guard: a page from the open web must not
		// drive the panel through the owner's browser. Only loopback Host
		// headers are served; N4V_HOST=0.0.0.0 is an explicit LAN opt-in.
		if (!hostAllowed(req)) {
			res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' })
			res.end('forbidden host')
			return
		}
		const url = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`)

		if (url.pathname === '/' || url.pathname === '/index.html') {
			try {
				const html = fs.readFileSync(path.join(__dirname, 'web', 'index.html'))
				res.writeHead(200, {
					'Content-Type': 'text/html; charset=utf-8',
					'Cache-Control': 'no-store',
					'Content-Length': html.length,
				})
				res.end(html)
			} catch (e) {
				res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' })
				res.end('web/index.html 读不到: ' + String(e && e.message))
			}
			return
		}

		if (url.pathname === '/state') {
			const since = Number(url.searchParams.get('since') || 0)
			sendJson(res, 200, snapshot(Number.isFinite(since) ? since : 0))
			return
		}

		if (url.pathname === '/health') {
			sendJson(res, 200, { ok: true, live: !!surfaceCtx, v: version })
			return
		}

		if (url.pathname === '/input' && req.method === 'POST') {
			// Requiring application/json forces a CORS preflight for cross-origin
			// browsers (we never answer OPTIONS), so a text/plain "simple request"
			// from any web page cannot press keys.
			const ct = String(req.headers['content-type'] || '')
			if (!ct.startsWith('application/json')) {
				sendJson(res, 415, { ok: false, error: 'application/json required' })
				return
			}
			let payload = null
			try {
				const raw = await readBody(req)
				payload = raw ? JSON.parse(raw) : null
			} catch (e) {
				sendJson(res, 400, { ok: false, error: 'bad json' })
				return
			}
			sendJson(res, 200, handleInput(payload))
			return
		}

		res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' })
		res.end('not found')
	})

	httpServer.on('error', (e) => {
		log('http error', String(e && e.message))
	})

	httpServer.listen(PORT, HOST, () => {
		log(`web ui on http://${HOST === '0.0.0.0' ? '127.0.0.1' : HOST}:${PORT}/`)
	})
}
