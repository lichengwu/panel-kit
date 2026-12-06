# docs/ — design and review documents

| File | What it is | Read it when |
|---|---|---|
| `SECURITY.md` | **Threat model and boundaries.** Companion's legacy HTTP API is unauthenticated and listens on all interfaces; what that means and how to mitigate it | Before exposing the panel host beyond a trusted LAN |
| `STAMP-history.md` | **Per-version record of control-id changes** and why each change required one (Companion caches rendered frames by control id) | Before changing a control's layer structure or action set |
| `TROUBLESHOOTING.md` | **Symptom table for Agents.** Layer-by-layer diagnosis: data source → variable → expression → control → render, with the one command that finds each cause | When a cell is blank, a key does nothing, or text is unreadable |
| `i18n-code-comments.md` | **Comment language policy**: code comments in English (rule + evidence), narrative in docs, screen-text literals stay Chinese as i18n keys | Before writing a new comment |
| `交互契约-v9.md` | **Interaction principles**: HOME as the entry, stable ids, action cells with receipts, data freshness. Principles still apply; its page table and knob semantics were superseded (see its correction section) | Before changing navigation or structure |
| `亮度-自动调光.md` | **Auto brightness design**: three modes (auto / manual / off), the log-lux curve, deadband and night window | When touching K3 or `scripts/bright` |
| `决策史归档-注释精简.md` | **Archived design narratives** (Chinese) that used to live as long code comments. The rule and the evidence stayed in code; the story moved here | When a short comment is not enough and you want the full history |
| `命名与i18n-v66.md` | **Scene naming and i18n decisions** (Chinese) | When adding a scene id or a language |
| `场景设计-BAMBU.md` | **BAMBU scene design**: two printers in one ten-cell grid, optimistic updates and reconciliation, press-latency breakdown | When changing the BAMBU page |
| `场景设计-NAS.md` | **NAS scene design**: SSH read-only probe, SMART and btrfs scrub via K1/K2, capacity and backup verdicts | When changing the NAS page or adapting another NAS |
| `场景设计-PVE与HA.md` | **PVE and HA scene design**: decisions, light and door tables as examples, the two-domain action split, what was rejected and why | When changing the PVE or HA page |
| `开源就绪度-review.md` | **Open-source readiness review** (Chinese): five dimensions scored, every finding with the command that verified it | When preparing a release |
| `框架-面板即代码.md` | **The framework, explained in depth** (Chinese, 3400 lines). Layering, adding a scene, what the kernel does for you, and every hard-won lesson: render-cache ids, font sizing, expression sandbox limits, restart storms | When you need the reasoning behind a design decision |

## gallery/

Page renders of all eight pages from `demo-status.json` (no real data). Full
pages plus `thumb-*.png` used by the README. Regenerate with
`python3 tools/gallery.py`; the images carry no metadata.

Some documents are in Chinese (the author's working language) and some in
English. Code comments are English; screen-text string literals are Chinese
because they are the i18n source keys (see `i18n-code-comments.md`).
