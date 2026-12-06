# Changelog

## 0.1.0 (2026-12-06) — first public release

- Code-first panel framework: scenes / widgets / themes / validator / deploy
- 6 scenes: NET, PVE, HA, HOST, NAS, BAMBU (+ HOME, SETTINGS framework pages)
- 9 themes, runtime tinting (alerts recolor without restart)
- 17 validation rules + 5 warnings; 324 offline tests, zero dependencies
- i18n: single catalog, three outlets (build-time / script stdout / router CGI),
  zh + en, language switch on SETTINGS page
- Config externalized: ~/.panel-kit/site.json + printers.json + router /etc/panel-kit.conf;
  router /etc/panel-kit.conf + ha-entities.json
- Local plugin zone: local/scenes/ auto-discovered, gitignored
- Agent contract: AGENTS.md, `panel schema --json`, exit-code discipline,
  apply --yes gate
- Privacy gates: .gitignore + hygiene tests (IPs / entity IDs / credentials)
- Scene plugin hooks: metrics / sources / home_label / in_sentinel / home_knobs
- mac→host rename (platform-neutral scene id)
- Security hardening: router write endpoints require a shared key (fail-closed),
  no CORS wildcard; credentials passed via `curl -K` 0600 config (never argv/URL);
  DSM login over POST; optional TLS pinning (PVE/DSM) + Bambu MQTT cert TOFU pinning;
  apply backups chmod 600; router rpcd ACL read-only
- Data collection in three layers (native API / ssh one-command / edge CGI);
  fnOS zero-dependency collector over ssh key auth (no glances, no daemon)
- Virtual panel surface (surfaces/n4-virtual) for hardware-free testing,
  loopback-only with Host / content-type guards
- CI: ubuntu-24.04, Python 3.9 + 3.12; platform-portable tests
  (macOS-only tests skip on Linux; shell syntax check honors shebang)
