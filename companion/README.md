# companion/ — first-run bootstrap for the Companion side

Companion v5.1 keeps all panel state in one SQLite database:

```
~/Library/Application Support/companion/v5.1/db.sqlite
```

That file never enters the repo. This directory holds the one-time scripts
that create what `panel apply` does not: Companion connections, poll
triggers and the REST API toggle.

| Script | Creates |
|---|---|
| `enable-rest-api.py` | turns on the REST API and writes an API key (600) |
| `add-net-poller.py` | `conn-net` (generic-http -> site.json router.host) + `trigger:net-poll` (writes only the `net_*` fields the panel reads; the list is derived from the assembled panel) |
| `add-pve-poller.py` | `conn-pve` + `trigger:pve-poll` |
| `add-ha-poller.py` | `conn-ha-api` + `trigger:ha-poll` |
| `add-nas-poller.py` | `trigger:nas-poll` (runs `scripts/nasstat`) |
| `add-bri-poller.py` | `trigger:bri-poll` (runs `scripts/bright`) |
| `add-bambu-poller.py` | `trigger:bambu-poll` (runs `scripts/bambu stat`) |
| `export-config.py` | redacted structure snapshot -> `export/` (optional) |

Host scene's poller (`~/.local/bin/macstat` -> `host_raw`) is created the same
way; its trigger id is `trigger:host-poll`.

## Order

1. `panel build` (validate) -> `panel apply --yes` (controls, pages, variables)
2. the `add-*-poller.py` scripts you need (connections + triggers)
3. `tools/panel-triggers.py apply` (intervals, paths, enabled flags)

Companion rewrites its tables from memory on shutdown, so every script here
stops Companion first. These are run once per machine; day-to-day changes go
through `panel apply` and `tools/panel-triggers.py`.
