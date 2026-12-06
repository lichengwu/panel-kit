<div align="center">

# ⌗ panel-kit

**Define your LCD macro panel as code.**
Scenes · layouts · themes · interactions — in Python. Build, validate, deploy. No GUI clicking.

[![tests](https://github.com/lichengwu/panel-kit/actions/workflows/tests.yml/badge.svg)](https://github.com/lichengwu/panel-kit/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)](https://www.python.org)
[![dependencies: zero](https://img.shields.io/badge/dependencies-0-brightgreen)](#)
[![tests: 320+](https://img.shields.io/badge/tests-320%2B%20offline-success)](#)
[![i18n: zh·en](https://img.shields.io/badge/i18n-zh%C2%B7en-orange)](#)
[![Agent friendly](https://img.shields.io/badge/Agent-friendly-8A2BE2)](AGENTS.md)

[English](README.md) · [中文](README.zh-CN.md) · [Agent guide](AGENTS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Security](docs/SECURITY.md) · [Ideas](IDEAS.md)

</div>

---

<table>
  <tr>
    <td><a href="docs/gallery/home.png"><img src="docs/gallery/thumb-home.png" width="200"><br><sub>HOME</sub></a></td>
    <td><a href="docs/gallery/net.png"><img src="docs/gallery/thumb-net.png" width="200"><br><sub>NET</sub></a></td>
    <td><a href="docs/gallery/pve.png"><img src="docs/gallery/thumb-pve.png" width="200"><br><sub>PVE</sub></a></td>
    <td><a href="docs/gallery/ha.png"><img src="docs/gallery/thumb-ha.png" width="200"><br><sub>HA</sub></a></td>
  </tr>
  <tr>
    <td><a href="docs/gallery/host.png"><img src="docs/gallery/thumb-host.png" width="200"><br><sub>HOST</sub></a></td>
    <td><a href="docs/gallery/nas.png"><img src="docs/gallery/thumb-nas.png" width="200"><br><sub>NAS</sub></a></td>
    <td><a href="docs/gallery/bambu.png"><img src="docs/gallery/thumb-bambu.png" width="200"><br><sub>BAMBU</sub></a></td>
    <td><a href="docs/gallery/settings.png"><img src="docs/gallery/thumb-settings.png" width="200"><br><sub>SETTINGS</sub></a></td>
  </tr>
</table>

<sub>Rendered from demo data — no hardware needed. Click any thumbnail for the full page.</sub>

## What it does

- **6 scenes out of the box**: network / PVE / Home Assistant / Mac / NAS / Bambu printers
- **9 themes**, runtime tinting (alerts change color without restarting)
- **Validator** with 17 error rules + 5 warnings — catches layout bugs before they hit the screen
- **320+ offline tests**, zero external dependencies (panel + tests), ~10s.
  Optional dev tools `tools/measure-cells.py` and `tools/n4-calibrate.py` need Pillow
- **Device-agnostic core**: N4 today, add a `Device` definition for others
- **Agent-friendly**: structured JSON output, exit-code contract, `AGENTS.md`

## Quick start (zero config)

```bash
git clone https://github.com/lichengwu/panel-kit.git
cd panel-kit
python3 -m unittest discover -s tests     # all offline, no network, no hardware
python3 -m panel build                    # validate
python3 -m panel preview                  # render HTML, open in browser
```

No hardware needed for the above. To deploy to a real panel:

```bash
cp site.example.json ~/.panel-kit/site.json   # fill in your hosts
python3 -m panel diff                     # preview changes
python3 -m panel apply --yes              # write (then restart Companion)
```

`apply` creates pages, controls and variables. It does **not** create the
triggers that feed them, so on a fresh machine the cells stay blank until the
pollers exist:

```bash
python3 companion/scripts/enable-rest-api.py   # REST API on (runtime tinting needs it)
python3 companion/scripts/add-net-poller.py    # one script per data source you use
python3 companion/scripts/add-ha-poller.py     # (each stops Companion first; restart after)
python3 tools/companion-check.py --restart
python3 tools/panel-triggers.py apply          # intervals, paths, on/off state
python3 -m panel doctor                        # everything green?
```

Only add the sources you configured. Router-backed scenes (NET / PVE / HA) also
need the CGI endpoints deployed (`router/deploy.sh`); HOST needs
`~/.local/bin/macstat` (symlink `scripts/macstat`).

### What has to be installed where

Most sources need nothing on the target device: Bambu printers (MQTT), PVE and
Home Assistant (REST) are queried over their own APIs, and Synology NAS is read
over a plain ssh command. Two things are installed, and both are one command:

- **Router CGIs** (`router/deploy.sh`) — the router is the one device that
cannot be reached into, so the collectors live on it.
- **fnOS collector** (`FNOS=user@host sh collectors/deploy-fnos.sh`) — fnOS has
  no API, so a 70-line POSIX-sh script goes in `~/.local/bin` (no root needed)
  and is run over ssh. See `docs/框架-面板即代码.md` §3.6.

**Every ssh-based source uses key auth, never a password** — the collectors
run inside CGI/`exec` with no one to type one. Use a dedicated key and always
pass `-o BatchMode=yes` so a failed auth fails fast (the panel shows DOWN)
instead of hanging until timeout. The generate-and-copy commands are in §3.6.

## Security

The panel scripts use Companion's legacy HTTP API, which has **no
authentication and listens on all interfaces**. On a trusted home network that
is fine; anywhere else, block inbound port 8000. Details, verified exposure and
mitigations: [docs/SECURITY.md](docs/SECURITY.md). `panel doctor` warns when
the port is open.

## Interaction design

Four knobs, one mental model: **K1** acts on the current page, **K2** refreshes it,
**K3** selects within the current layer, **K4** always goes up one layer — its landing
spot is always an overview, never a relative page jump. Scene pages give all ten cells
to content; going HOME is uniformly a K4 press. Destructive actions (printer pause)
need a second press within 60 s.

The full contract — key assignments, HUD wording, feedback timing, and the reasoning
behind each choice — is in [docs/交互契约-v9.md](docs/交互契约-v9.md) (Chinese).

## Architecture

```
panel/core/      kernel: expressions, layout, validation, deploy, themes
panel/scenes/    plugins: one directory per scene, registered in SCENES
scripts/         data sources & action backends
router/          router-side CGI (ucode) for edge aggregation
```

Config lives outside the repo: `~/.panel-kit/` (topology + secrets).
Scenes degrade gracefully when unconfigured — no Bambu printer? That scene shows "not configured", not an error.

## Documentation

**Status: 0.1.0** — usable today; pre-1.0, so the panel schema and CLI may change
between minor versions. Start here:

- [docs/README.md](docs/README.md) — index of every design & review document
- [docs/SECURITY.md](docs/SECURITY.md) — threat model and network boundaries
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) — symptom → cause → the fix
- [docs/交互契约-v9.md](docs/交互契约-v9.md) — interaction contract (Chinese)
- [docs/框架-面板即代码.md](docs/框架-面板即代码.md) — framework deep-dive (Chinese)
- [CHANGELOG.md](CHANGELOG.md) · [IDEAS.md](IDEAS.md) (roadmap) · [SUPPORT.md](SUPPORT.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)

## Contributing

See [AGENTS.md](AGENTS.md) (same rules for humans and agents) and [IDEAS.md](IDEAS.md) for open directions.

## License

MIT
