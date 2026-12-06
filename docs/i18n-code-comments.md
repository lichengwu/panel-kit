# Code comment language policy

**Decision (2026-12-05, owner):** code comments/docstrings → English.
Docs (README/guides) may be bilingual. Screen-text string literals stay
Chinese — they are the i18n *source* keys (gettext msgid convention),
translated via panel/i18n/<lang>.json at the outlets.

## Scope

- ~1843 comment/docstring lines contain Chinese (across 94 files)
- ~3906 string-literal lines are i18n source text — NOT translated in code
- Identifiers are already 100% English

## Progress

- [x] panel/core/site.py — fully English
- [x] panel/core/i18n.py — fully English
- [x] panel/core/pagebook.py — mostly English (18 lines left)
- [x] panel/core/expr.py — mostly English (22 lines left)
- [ ] panel/core/* (context/build/control/scene/layers/status/validate...) — batch 2
- [ ] panel/widgets/* — batch 2b
- [ ] panel/scenes/* — batch 3
- [ ] scripts/* — batch 4
- [ ] tools/* tests/* — batch 5

The Chinese decision-history comments (the "why" behind each design) are
preserved in docs/框架-面板即代码.md (Chinese). English comments carry the
same rationale concisely; the deep history stays in the Chinese doc for now.

**Rule for new code:** write comments in English, as rule + key evidence.
Narrative history goes to docs (see docs/决策史归档-注释精简.md).

## Comment slimming (2026-12-05)

Long comment blocks were reviewed one by one. Rule and evidence stayed in code
(in English); the narrative was moved verbatim to docs/决策史归档-注释精简.md
and docs/STAMP-history.md. Code shrank by about 490 lines with no decision lost. A hygiene test will
eventually flag Chinese comments in code (not strings).
