# Changelog

## 0.1.0 (2026-12-05) — first public release

- Code-first panel framework: scenes / widgets / themes / validator / deploy
- 6 scenes: NET, PVE, HA, HOST, NAS, BAMBU (+ HOME, SETTINGS framework pages)
- 9 themes, runtime tinting (alerts recolor without restart)
- 17 validation rules + 5 warnings; 277 offline tests, zero dependencies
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
