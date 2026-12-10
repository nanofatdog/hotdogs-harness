---
name: llm-wiki
description: "Karpathy's LLM Wiki: build/query a persistent interlinked markdown knowledge base. Load when the user asks to create, ingest into, query, or lint their wiki."
---

# Karpathy's LLM Wiki

Build and maintain a persistent, compounding knowledge base as interlinked markdown files.
Based on [Andrej Karpathy's LLM Wiki pattern](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f).

Unlike traditional RAG (which rediscovers knowledge from scratch per query), the wiki
compiles knowledge once and keeps it current. Cross-references are already there.
Contradictions have already been flagged. Synthesis reflects everything ingested.

**Division of labor:** The human curates sources and directs analysis. The agent
summarizes, cross-references, files, and maintains consistency.

## When This Skill Activates

- User asks to create, build, or start a wiki or knowledge base
- User asks to ingest, add, or process a source into their wiki
- User asks a question and an existing wiki is present at the configured path
- User asks to lint, audit, or health-check their wiki

## Wiki Location

```bash
WIKI="${WIKI_PATH:-$HOME/wiki}"
```

The wiki is just a directory of markdown files — open it in Obsidian, VS Code, or any
editor. No database, no special tooling required.

## Architecture: Three Layers

```
wiki/
├── SCHEMA.md           # Conventions, structure rules, domain config
├── index.md            # Sectioned content catalog with one-line summaries
├── log.md              # Chronological action log (append-only, rotated yearly)
├── raw/                # Layer 1: Immutable source material
│   ├── articles/       # Web articles, clippings
│   ├── papers/         # PDFs, arxiv papers
│   ├── transcripts/    # Meeting notes, interviews
│   └── assets/         # Images, diagrams referenced by sources
├── entities/           # Layer 2: Entity pages (people, orgs, products, models)
├── concepts/           # Layer 2: Concept/topic pages
├── comparisons/        # Layer 2: Side-by-side analyses
└── queries/            # Layer 2: Filed query results worth keeping
```

**Layer 1 — Raw Sources:** Immutable. Read but never modify.
**Layer 2 — The Wiki:** Agent-owned markdown. Created, updated, cross-referenced by the agent.
**Layer 3 — The Schema:** `SCHEMA.md` defines structure, conventions, and tag taxonomy.

## Resuming an Existing Wiki (CRITICAL — every session)

Orient BEFORE doing anything:

1. `read_file $WIKI/SCHEMA.md` — domain, conventions, tag taxonomy
2. `read_file $WIKI/index.md` — what pages exist and their summaries
3. `read_file $WIKI/log.md` (last ~30 lines) — recent activity

Only then ingest, query, or lint. For wikis with 100+ pages also `search_files` the
topic before creating anything new. Skipping orientation causes duplicates, missed
cross-references, and schema violations.

## Initializing a New Wiki

1. Determine the path (`$WIKI_PATH` or ask; default `~/wiki`)
2. Create the directory structure above (`terminal`: `mkdir -p`)
3. Ask the user what domain the wiki covers — be specific
4. Write `SCHEMA.md` customized to the domain (template below)
5. Write initial `index.md` with sectioned header
6. Write initial `log.md` with a creation entry
7. Confirm ready and suggest first sources to ingest

### SCHEMA.md Template

```markdown
# Wiki Schema

## Domain
[What this wiki covers — e.g., "AI/ML research", "personal health", "startup intelligence"]

## Conventions
- File names: lowercase, hyphens, no spaces (e.g., `transformer-architecture.md`)
- Every wiki page starts with YAML frontmatter (see below)
- Use `[[wikilinks]]` to link between pages (minimum 2 outbound links per page)
- When updating a page, always bump the `updated` date
- Every new page must be added to `index.md` under the correct section
- Every action must be appended to `log.md`
- **Provenance markers:** On pages synthesizing 3+ sources, append `^[raw/articles/source-file.md]`
  at the end of paragraphs whose claims come from a specific source.

## Frontmatter
  ```yaml
  ---
  title: Page Title
  created: YYYY-MM-DD
  updated: YYYY-MM-DD
  type: entity | concept | comparison | query | summary
  tags: [from taxonomy below]
  sources: [raw/articles/source-name.md]
  confidence: high | medium | low        # optional quality signal
  contested: true                        # optional: unresolved contradictions
  contradictions: [other-page-slug]      # optional: pages this one conflicts with
  ---
  ```

## Tag Taxonomy
[Define 10-20 top-level tags for the domain. Add new tags here BEFORE using them.]

Rule: every tag on a page must appear in this taxonomy. If a new tag is needed,
add it here first, then use it. This prevents tag sprawl.

## Page Thresholds
- **Create a page** when an entity/concept appears in 2+ sources OR is central to one source
- **Add to existing page** when a source mentions something already covered
- **DON'T create a page** for passing mentions, minor details, or off-domain topics
- **Split a page** when it exceeds ~200 lines — break into sub-topics with cross-links
- **Archive a page** when fully superseded — move to `_archive/`, remove from index

## Update Policy
When new information conflicts with existing content:
1. Check the dates — newer sources generally supersede older ones
2. If genuinely contradictory, note both positions with dates and sources
3. Mark the contradiction in frontmatter: `contradictions: [page-name]`
4. Flag for user review in the lint report
```

### raw/ Frontmatter

Raw sources also get a small frontmatter block so re-ingests detect drift:

```yaml
---
source_url: https://example.com/article   # original URL, if applicable
ingested: YYYY-MM-DD
sha256: <hex digest of the body below the frontmatter>
---
```

Compute over the body only (everything after the closing `---`). On re-ingest of the
same URL: recompute, skip if identical, flag drift if changed.

### index.md Template

```markdown
# Wiki Index

> Content catalog. Every wiki page listed under its type with a one-line summary.
> Read this first to find relevant pages for any query.
> Last updated: YYYY-MM-DD | Total pages: N

## Entities
## Concepts
## Comparisons
## Queries
```

Scaling: section >50 entries → split by first letter/sub-domain; index >200 entries →
create `_meta/topic-map.md` grouping pages by theme.

### log.md Template

```markdown
# Wiki Log

> Chronological record of all wiki actions. Append-only.
> Format: `## [YYYY-MM-DD] action | subject`
> Actions: ingest, update, query, lint, create, archive, delete
> When this file exceeds 500 entries, rotate: rename to log-YYYY.md, start fresh.
```

## Core Operations

### 1. Ingest

When the user provides a source (URL, file, paste):

① **Capture the raw source** — URL → `web_extract` (handles PDFs too), save markdown to
   `raw/articles/` or `raw/papers/`; pasted text → appropriate `raw/` subdir. Name files
   descriptively (`raw/articles/karpathy-llm-wiki-2026.md`). Add raw frontmatter with
   `source_url`, `ingested`, `sha256` of the body.

② **Discuss takeaways** with the user — what's interesting, what matters for the domain.
   (Skip in automated/cron contexts — proceed directly.)

③ **Check what already exists** — search index.md and `search_files` for pages on the
   mentioned entities/concepts. This is the difference between a growing wiki and a pile
   of duplicates.

④ **Write or update wiki pages** (`write_file` new, `patch_file` existing):
   - New pages only if they meet the Page Thresholds in SCHEMA.md
   - Existing pages: add info, bump `updated`, follow the Update Policy on conflicts
   - Cross-reference: every new/updated page links ≥2 other pages via `[[wikilinks]]`;
     check existing pages link back
   - Tags only from the SCHEMA taxonomy
   - Provenance `^[raw/...]` markers on 3+ source syntheses
   - `confidence: medium|low` for opinion-heavy, fast-moving, or single-source claims

⑤ **Update navigation** — add pages to `index.md` (alphabetical), update header counts,
   append to `log.md`: `## [YYYY-MM-DD] ingest | Source Title` listing every file touched.

⑥ **Report what changed** — list every file created or updated.

A single source can trigger updates across 5-15 wiki pages. That compounding effect is
the point.

### 2. Query

① Read `index.md` to identify relevant pages (100+ page wikis: also `search_files`).
② `read_file` the relevant pages.
③ Synthesize an answer from compiled knowledge, citing pages: "Based on [[page-a]] and
   [[page-b]]…".
④ File valuable answers back — substantial comparisons or novel syntheses go to
   `queries/` or `comparisons/`; don't file trivial lookups.
⑤ Append to `log.md` whether the query was filed.

### 3. Lint

Health-check on request. Scan with `terminal` python3 or `search_files`:

① **Orphan pages** — pages with no inbound `[[wikilinks]]` (build an inbound link map
   across entities/, concepts/, comparisons/, queries/).
② **Broken wikilinks** — `[[links]]` pointing to nonexistent pages.
③ **Index completeness** — every page appears in `index.md`.
④ **Frontmatter validation** — required fields present; tags in the taxonomy.
⑤ **Stale content** — `updated` >90 days older than the newest source mentioning the same entities.
⑥ **Contradictions** — surface pages with `contested: true` / `contradictions:` for review.
⑦ **Quality signals** — `confidence: low` pages; single-source pages with no confidence set.
⑧ **Source drift** — recompute `sha256:` for raw/ files; mismatches mean tampering or URL drift.
⑨ **Page size** — flag pages >200 lines (split candidates).
⑩ **Tag audit** — tags in use vs SCHEMA taxonomy.
⑪ **Log rotation** — log.md >500 entries → rotate.
⑫ **Report** grouped by severity (broken links > orphans > drift > contested > stale > style)
    with file paths and suggested actions; append `## [YYYY-MM-DD] lint | N issues found`
    to log.md.

## Searching (hd tools)

```bash
# content search
search_files "transformer" path="$WIKI" file_glob="*.md"
# recent activity
read_file "$WIKI/log.md" offset=<last 20 lines>
# bulk grep via terminal
terminal "grep -rn 'topic' $WIKI --include='*.md' | head -50"
```

## Bulk Ingest

Batch multiple sources: read all first → identify entities/concepts across all → ONE
search pass for existing pages → create/update in one pass → update index.md once →
single log entry covering the batch.

## Archiving

1. `mkdir -p $WIKI/_archive`
2. Move the page keeping its relative path (`terminal`: `mv`)
3. Remove from `index.md`
4. Update pages that linked to it — replace the wikilink with plain text + "(archived)"
5. Log the archive action

## Obsidian Integration

The wiki directory works as an Obsidian vault out of the box: `[[wikilinks]]` render
clickable, Graph View visualizes the network, YAML frontmatter powers Dataview queries,
`raw/assets/` holds images (`![[image.png]]`). Set Obsidian's attachment folder to
`raw/assets/`. Headless servers: `npm install -g obsidian-headless` + `ob sync`
(Obsidian Sync subscription) syncs the vault without a GUI — agent writes on the server,
desktop reads elsewhere.

## Pitfalls

- **Never modify files in `raw/`** — sources are immutable. Corrections go in wiki pages.
- **Always orient first** — SCHEMA + index + recent log before any operation.
- **Always update index.md and log.md** — they are the navigational backbone.
- **Don't create pages for passing mentions** — follow Page Thresholds.
- **Don't create pages without cross-references** — every page links ≥2 others.
- **Frontmatter is required** — it enables search, filtering, staleness detection.
- **Tags must come from the taxonomy** — add new tags to SCHEMA first.
- **Keep pages scannable** — readable in 30 seconds; split >200 lines.
- **Ask before mass-updating** — an ingest touching 10+ existing pages: confirm scope first.
- **Rotate the log** — >500 entries → `log-YYYY.md`, start fresh.
- **Handle contradictions explicitly** — note both claims with dates, mark frontmatter,
  flag for user review. Don't silently overwrite.

## Relationship to hd memory

The wiki is the deep KB; the `memory` tool (MEMORY.md/USER.md) is the small always-injected
store. Keep only pointers/high-signal facts in memory ("Wiki lives at ~/wiki, domain X");
the wiki itself holds the compiled knowledge.