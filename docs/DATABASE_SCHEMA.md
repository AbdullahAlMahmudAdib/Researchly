# SQLite Database Schema

Default database: `data/research_memory.sqlite` (override with `--memory-db` or
`RESEARCH_MEMORY_DB`). Implementation: `memory.py` (`ResearchMemory`).

## Migration guarantee

`ResearchMemory._init_db()` is additive:

- The original `research` table and the `idx_research_created` index are created
  with `IF NOT EXISTS` using the same columns as v1.
- Seven new tables are created with `IF NOT EXISTS`.
- No existing table or column is dropped, renamed, or altered.
- Verified on the copied v2 database: 6 existing v1 records remained after
  opening the database with the upgraded code (see
  `tests/test_memory_migration.py`).

SQLite runs in WAL mode. Connections are opened per operation, committed or
rolled back, and always closed (`memory.py:_connect`).

## Tables

### `research` (legacy, preserved)

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | Research run id |
| `topic` | TEXT NOT NULL | Research topic |
| `report` | TEXT NOT NULL | Full Markdown report |
| `sources_json` | TEXT NOT NULL DEFAULT `[]` | Compact `{title, url}` list |
| `model` | TEXT NOT NULL DEFAULT `''` | Model id used |
| `created_at` | TEXT NOT NULL | UTC ISO timestamp |
| `run_id` | TEXT NULL | Added in v2 (`ALTER TABLE ... ADD COLUMN`); unique index `idx_research_run_id`; `save_run` is idempotent by `run_id` |

### `research_plans`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | |
| `research_id` | INTEGER NOT NULL | Logical reference to `research.id` |
| `plan_json` | TEXT NOT NULL | Structured plan JSON |
| `created_at` | TEXT NOT NULL | |

### `search_history`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | |
| `research_id` | INTEGER NOT NULL | |
| `iteration` | INTEGER NOT NULL DEFAULT 0 | Loop iteration number |
| `query` | TEXT NOT NULL | Query text |
| `engine` | TEXT NOT NULL DEFAULT `''` | Engine name(s) |
| `result_count` | INTEGER NOT NULL DEFAULT 0 | Count returned for query |
| `created_at` | TEXT NOT NULL | |

### `sources`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | |
| `research_id` | INTEGER NOT NULL | |
| `source_index` | INTEGER NOT NULL | 1-based citation index used in report |
| `url` | TEXT NOT NULL | Visited URL |
| `canonical_url` | TEXT NOT NULL DEFAULT `''` | Normalized URL |
| `title` | TEXT NOT NULL DEFAULT `''` | Page title |
| `domain` | TEXT NOT NULL DEFAULT `''` | Host without `www.` |
| `source_type` | TEXT NOT NULL DEFAULT `'unknown'` | `primary`, `secondary`, `unknown` |
| `published_date` | TEXT | Parsed ISO date or NULL |
| `author` | TEXT NOT NULL DEFAULT `''` | Extracted author text |
| `authority` | REAL | Authority heuristic score |
| `relevance` | REAL | Topic overlap score |
| `recency` | REAL | Recency heuristic score |
| `evidence_quality` | REAL | Content detail heuristic |
| `independence_group` | TEXT NOT NULL DEFAULT `''` | Domain/group for corroboration |
| `metadata_json` | TEXT NOT NULL DEFAULT `'{}'` | Remaining source metadata |

### `evidence`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | |
| `research_id` | INTEGER NOT NULL | |
| `source_index` | INTEGER NOT NULL DEFAULT 0 | |
| `source_url` | TEXT NOT NULL DEFAULT `''` | |
| `source_title` | TEXT NOT NULL DEFAULT `''` | |
| `claim` | TEXT NOT NULL | Extracted claim text |
| `passage` | TEXT NOT NULL | Validated exact passage from source |
| `section` | TEXT NOT NULL DEFAULT `''` | Inferred section heading |
| `evidence_type` | TEXT NOT NULL DEFAULT `'factual_claim'` | `statistic`, `definition`, `mechanism`, `dated_fact`, `factual_claim` |
| `created_at` | TEXT NOT NULL | |

### `claims`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | Row id |
| `research_id` | INTEGER NOT NULL | |
| `claim_id` | INTEGER NOT NULL | Report claim id `C1`, `C2`, ... |
| `claim` | TEXT NOT NULL | Claim text |
| `status` | TEXT NOT NULL | One of the five verification statuses |
| `supporting_quote` | TEXT NOT NULL DEFAULT `''` | Validated exact quote |
| `supporting_sources_json` | TEXT NOT NULL DEFAULT `'[]'` | Source refs with index/url/domain/date |
| `contradictory_quote` | TEXT NOT NULL DEFAULT `''` | Validated exact contradictory quote |
| `contradictory_sources_json` | TEXT NOT NULL DEFAULT `'[]'` | Contradictory source refs |
| `corroboration_count` | INTEGER NOT NULL DEFAULT 0 | Independent source groups |
| `evidence_type` | TEXT NOT NULL DEFAULT `''` | |
| `note` | TEXT NOT NULL DEFAULT `''` | Reason / fallback note |
| `last_verified` | TEXT NOT NULL DEFAULT `''` | Added in v2 via `ALTER TABLE`; ISO UTC verification timestamp |
| `created_at` | TEXT NOT NULL | |

Note: `label`, `confidence`, `rationale`, `source_credibility` and
`independent_corroboration` are computed in verification results/state; the
persisted `claims` table stores the core fields above plus `last_verified`.

### `iterations`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | |
| `research_id` | INTEGER NOT NULL | |
| `iteration` | INTEGER NOT NULL DEFAULT 0 | |
| `decision` | TEXT NOT NULL DEFAULT `''` | `continue` or `stop` |
| `reason` | TEXT NOT NULL DEFAULT `''` | Critic/stop reason |
| `gaps_json` | TEXT NOT NULL DEFAULT `'[]'` | Remaining gaps |
| `queries_json` | TEXT NOT NULL DEFAULT `'[]'` | Next fresh queries |
| `source_count` | INTEGER | Pages after iteration |
| `claim_count` | INTEGER | Candidate claims after iteration |
| `created_at` | TEXT NOT NULL | |

### `followups`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | |
| `research_id` | INTEGER NOT NULL | |
| `topic` | TEXT NOT NULL DEFAULT `''` | |
| `question` | TEXT NOT NULL | Follow-up question |
| `answer` | TEXT NOT NULL | Grounded answer |
| `created_at` | TEXT NOT NULL | |

## Logical relationships

```text
research 1 ── * research_plans
research 1 ── * search_history
research 1 ── * sources
research 1 ── * evidence
research 1 ── * claims
research 1 ── * iterations
research 1 ── * followups
```

Relationships are logical (`research_id` columns); foreign-key constraints are
not declared. There is no delete API in the current version.

## Example queries

```sql
-- Latest reports and status counts
SELECT r.id, r.topic, c.status, COUNT(*) AS n
FROM research r
JOIN claims c ON c.research_id = r.id
GROUP BY r.id, c.status
ORDER BY r.id DESC;

-- Iteration decisions for a research run
SELECT iteration, decision, reason, source_count, claim_count
FROM iterations WHERE research_id = ? ORDER BY id;
```

## Live-run row counts (temporary demo DB)

During live integration testing, one research run produced:

| Table | Rows |
| --- | --- |
| `research` | 1 |
| `research_plans` | 1 |
| `search_history` | 5 |
| `sources` | 4 |
| `evidence` | 18 |
| `claims` | 18 |
| `iterations` | 1 |
| `followups` | 1 |

## RunStore database (`data/research_runs.sqlite`)

Implementation: `run_store.py` (`RunStore`), path override `RESEARCH_RUN_DB` or
`run_db` in config/state. Created automatically on first use.

### `runs`

| Column | Type | Notes |
| --- | --- | --- |
| `run_id` | TEXT PRIMARY KEY | Generated `YYYYMMDDTHHMMSSZ-8hex` |
| `state_json` | TEXT NOT NULL | Full research state JSON |
| `status` | TEXT NOT NULL DEFAULT `'created'` | `created`, `planned`, `researching`, `verifying`, `critiquing`, `reporting`, `saved`, `approved`, `completed`, `failed` |
| `summary_json` | TEXT NOT NULL DEFAULT `'{}'` | Compact summary; preserved on status-only updates |
| `created_at` | TEXT NOT NULL | UTC ISO timestamp |
| `updated_at` | TEXT NOT NULL | UTC ISO timestamp |

### `run_steps`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | |
| `run_id` | TEXT NOT NULL | Logical reference to `runs.run_id` |
| `step` | TEXT NOT NULL | e.g. `plan`, `research_iteration_1`, `verify`, `critique`, `report`, `save`, `followup` |
| `status` | TEXT NOT NULL | `ok` or `error` |
| `duration_ms` | INTEGER NOT NULL DEFAULT 0 | Measured wall duration |
| `tokens_estimate` | INTEGER NOT NULL DEFAULT 0 | Estimated token delta |
| `cost_usd` | REAL NOT NULL DEFAULT 0 | Heuristic cost |
| `detail_json` | TEXT NOT NULL DEFAULT `'{}'` | Step-specific details/error text |
| `created_at` | TEXT NOT NULL | UTC ISO timestamp |

Index: `idx_run_steps_run(run_id, id)`.

## Phase 2 live runs (default DBs, 2026-12-20)

`data/research_memory.sqlite` gained records #7 (MCP quick run, follow-up
persisted) and #8 (RAG quick run) from the two live bridge runs; earlier 6 v1
records remain. `data/research_runs.sqlite` holds the two corresponding runs
(`20261220T105419Z-e61cfc5b` and `20261220T105740Z-56ca3909`) with trace rows;
53 test-fixture runs created before tests were isolated to temporary DBs were
removed from this run DB.
