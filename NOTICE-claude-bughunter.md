# NOTICE — Claude-BugHunter skill bundle (adapted)

Installed 2026-12-09 into `skills/` from https://github.com/elementalsouls/Claude-BugHunter
by **Sachin Sharma** — 85 skills, bug hunting & external red-team knowledge layer.

- **License:** content (skills, wordlists, regex catalogs, rubrics) is **CC BY 4.0** —
  attribution required (this file); code (`*.py`, `*.sh`) is MIT. Upstream:
  https://github.com/elementalsouls/Claude-BugHunter (see vendor/claude-bughunter/NOTICE).
- **Adaptation:** frontmatter `description` shortened (~280 chars, trigger sentences kept)
  to fit the prompt catalog budget (12.7k -> ~4.4k tokens). Original text preserved in
  each skill's `description_full` frontmatter field. Bodies unchanged.
- **Scope rule (from upstream, enforced by bb-methodology):** authorized bug-bounty
  targets, signed pentests, and public training platforms (DVWA, Juice Shop, Hacker101,
  testphp.vulnweb.com) ONLY. Never test third-party targets without written authorization.
- **Not ported:** slash commands + engagement engine + cbh CLI (Claude-Code-only by
  design); Burp/HackerOne MCP (no MCP client here). Source kept in
  `vendor/claude-bughunter/` for future adaptation.
