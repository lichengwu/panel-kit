# Security

Threat model and boundaries for panel-kit. Read this before exposing the
panel host to anything other than a trusted home LAN.

## Summary

| Surface | Risk | Status |
|---|---|---|
| Companion legacy HTTP API (:8000) | **High: no auth, bound to all interfaces. Any LAN device can press keys**, and keys run `exec` / MQTT / SSH | Upstream behavior. Mitigation below, warned by `panel doctor` |
| Companion REST API v2 | Authenticated (Bearer key, 401 without) | Not used by panel-kit yet |
| Router CGI (`/cgi-bin/*.cgi`) | Read-only JSON of LAN topology. Write endpoints (`clashset`, `haact`) require a shared key (`PANEL_WRITE_KEY`); no CORS wildcard | OpenWrt uhttpd; restrict to LAN. Write key fails closed when unset |
| Virtual panel (`surfaces/n4-virtual`, :8765) | Optional local web UI that can press keys. Loopback-only by default; Host-header + JSON content-type guards | Only present if you install the surface; `N4V_HOST=0.0.0.0` is an explicit LAN opt-in |
| Repo / git | Private data leakage | Gates: `.gitignore` + `tests/test_secret_hygiene.py` (IPs, entity ids, serials, names, keys) + `tests/test_security_hardening.py` |
| Local plugins (`local/scenes/`) | Arbitrary code, loaded at build time | Same trust level as the repo itself; gitignored |
| Credentials | HA / PVE / DSM / Clash tokens | Router `/etc/*.conf` (600), never in the repo; passed to `curl` via a 0600 `-K` config file, never argv/URL |

## The one real exposure: Companion's HTTP API

panel-kit scripts talk to `http://127.0.0.1:8000` for variable reads and
runtime tinting. That endpoint is Companion's **legacy HTTP Remote Control
API**. Companion's own documentation states it "accepts requests from anyone
who can reach them", and the service binds to `*:8000`.

Verified on a development machine (2026-12-05), from the machine's LAN
address, with no credentials:

```
POST /api/location/6/0/1/press   -> 200   (pressed a key that changes a printer setting)
POST /api/location/1/0/0/style   -> 200   (repainted a button)
```

The REST API v2 under `/api/v2/` does require a key (401 without one), but
panel-kit does not use v2 because tinting and variable writes rely on legacy
endpoints.

### Mitigation

Keep the host on a trusted network and block inbound 8000 from other hosts:

- **macOS**: System Settings > Network > Firewall > Options, deny incoming
  connections for Companion (or enable the firewall and block the port).
- **Linux**: allow only loopback, e.g. `ufw deny 8000/tcp` or an iptables rule
  matching `! -i lo`.
- Never forward port 8000 in your router.

`panel doctor` warns whenever the port answers. Companion 5.1.1 offers no
"require key" option for these endpoints and no bind-address setting (verified
in the shipped bundle: the only middleware on `/api/*` is the
`http_api_enabled` switch), so the firewall is the only real control.

## Browser-based attacks (cross-origin / localhost)

A malicious web page the owner visits can issue requests from the owner's
browser, which sits inside the trusted LAN. Two defenses matter:

- **No CORS wildcard on the router CGIs.** They used to send
  `Access-Control-Allow-Origin: *`, which let any web page *read* the JSON
  (home occupancy, door/window state, per-host MAC accounting, proxy node
  list). That header is removed; the panel's consumers (Companion
  generic-http, poll triggers) are server-side and do not need CORS.
- **Write endpoints need a key.** `clashset.cgi?i=N&k=KEY` and
  `haact.cgi?act=screenoff&k=KEY` check `PANEL_WRITE_KEY` from
  `/etc/panel-kit.conf`. A drive-by `<img>`/no-cors GET cannot supply it.
  The panel side reads the same key from `site.json` `router.write_key`.
  Generate with `openssl rand -hex 16`; unset means the endpoint refuses.

The virtual panel (:8765) additionally rejects non-loopback `Host` headers
(DNS-rebinding guard) and requires `Content-Type: application/json` on
`/input` (forces a CORS preflight that the server never answers, so a
text/plain "simple request" from a web page cannot press keys).

The Companion legacy API (:8000) has no such guards (upstream); the firewall
mitigation below is the only control for it.

## Credential handling and TLS

- Tokens never appear in `curl` argv (visible via `ps`/`/proc/*/cmdline` to
  every local process on the router) nor in URLs. Each CGI writes a 0600
  `mktemp` config and passes it with `curl -K`, unlinking it after the call.
- DSM login uses POST + `--data-urlencode` (password out of the URL/query
  and out of argv). Prefer `DSM_SCHEME=https` + `DSM_PIN` over plaintext 5000.
- Bambu printers use self-signed certs; the MQTT client pins the cert
  fingerprint on first connect (TOFU, `~/.cache/panel-kit/bambu-<key>.pin`,
  600) and refuses a changed cert, so a LAN MITM cannot steal the access
  code sent in CONNECT. Delete the pin file to re-trust after cert rotation.
- PVE (`curl -k` by default for its self-signed cert) supports `PVE_PIN`
  (base64 sha256 SPKI) to pin the real cert and drop `-k`.
- `panel apply` backups are chmod 600 (the live DB carries plaintext
  connection credentials; a backup must not inherit a world-readable mode).
- The router `superuser.json` rpcd ACL is read-only (the panel only reads
  ubus); it grants no write/uci/file-write privileges.

## What the panel itself does

- `panel apply` writes a backup before touching the database and needs `--yes`.
- Actions marked `side_effects` in `panel schema --json` change real devices
  (printer speed / pause / light, lamps, screen off). Destructive ones
  (printer pause) require a second press within 60 seconds.
- The core toolchain opens no network listener; all scripts are outbound
  only. The optional `n4-virtual` surface is the one exception (loopback :8765).
- Dependencies: zero third-party packages (standard library only).

## Reporting a vulnerability

Open a private security advisory on the repository, or contact the maintainer
directly. Please do not open a public issue for an exploitable problem.
