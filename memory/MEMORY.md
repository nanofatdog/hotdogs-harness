# Memory — agent notes

Durable notes for this harness: environment facts, project conventions,
lessons learned. One declarative fact per line (facts, not instructions).
Keep it small — the store has a char budget (`[memory] budget_chars`);
when full, replace or shorten stale entries instead of appending forever.

## Notes
- Example: project uses PostgreSQL 16; migrations live in db/migrations/.
- Sub-agent shells inherit the parent web-server process env, which may carry a runtime session id (`local-<hash>` style) that is NOT the ukh session dir id (`YYYYMMDD_HHMMSS_hex`) — identify sub-agent sessions by `sessions/<id>/log.jsonl` instead.
- `spawn_subagent` shows up in list_subagents (depth/capacity counted, max 4 concurrent, max depth 2); `delegate_task` sessions are logged to sessions/ but do NOT appear in the sub-agent tree and do not consume depth slots.
