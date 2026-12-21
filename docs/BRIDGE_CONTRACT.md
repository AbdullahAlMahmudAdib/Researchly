# Bridge Contract Schemas

Local HTTP bridge: `n8n_bridge.py` (default bind `127.0.0.1:8788`).
Request/response bodies are JSON objects (UTF-8), max 5 MiB, responses sent with
`Cache-Control: no-store`.

## Transport, access and authentication

- Client IP must be loopback, the bind address itself, or inside an allowed
  `--allow-cidr` network. Otherwise `403 {"error": "client not allowed"}`.
- Optional bearer token: set `RESEARCH_BRIDGE_TOKEN` in the bridge environment.
  When set, every route except an unauthenticated `/health` check requires:
  `Authorization: Bearer <token>`. Missing/wrong token → `401
  {"error": "unauthorized"}` with `WWW-Authenticate: Bearer`. Never place the
  token in workflow JSON; the workflow reads `$env.RESEARCH_BRIDGE_TOKEN`.
- `/health` returns `{status, service, auth_required, routes}`; it adds `model`
  and `memory_db` only when the caller is authorized (or auth is disabled).
- Errors: HTTP 500 `{"error": "<message>", "step_failed": "<route>"}` for handler
  failures; HTTP 400 for invalid JSON/body shape; HTTP 404 unknown route/run;
  HTTP 413 body too large.

## Common state object

Endpoints receive the previous state JSON and return the updated state. Unknown
fields are preserved by `normalize_state` when valid; list/dict fields are
repaired to their base container type.

| Field | Type | Notes |
| --- | --- | --- |
| `topic` | string | Required, non-empty |
| `run_id` | string | Generated server-side if absent (`YYYYMMDDTHHMMSSZ-8hex`); n8n generates and passes one per execution |
| `follow_up_id` | string | Idempotency key for follow-ups, unique per `(run_id, follow_up_id)`; bridge derives a question hash if absent |
| `depth` | `quick\|standard\|deep` | Applies config preset when reaching the engine |
| `follow_up` | string | Optional question; routes follow-up when non-empty |
| `max_iterations` | int 1–5 | Clamped |
| `max_critique_rounds` | int 0–5 | Clamped; default from config |
| `source_types` | array of `web`, `academic` | Default `["web"]` |
| `output_language`, `audience`, `citation_style` | string | Report preferences |
| `domains_allow`, `domains_deny` | string[] | Source/demand domain filters |
| `date_range` | object `{from, to}` or string | Academic date filter |
| `require_human_approval` | bool | Blocks report/save/follow-up and pauses after planning until approved |
| `approved` | bool | Set by `/api/advanced/approve` (or caller) |
| `approval_status` | string | `pending`, `approved`, `rejected`, `expired` |
| `approval_requested_at`, `approval_expires_at` | string | ISO timestamps; expiry uses `RESEARCH_APPROVAL_TTL_HOURS` (default 24h) |
| `approved_at` | string | ISO timestamp of approval |
| `paused` | bool | True while awaiting approval after planning |
| `rejected` | bool | True after reject; run ends with status `rejected` |
| `edited_queries`, `edited_subquestions` | string[] | Optional plan edits applied on approve |
| `delivery_channel` | string | `none` or `webhook` (workflow delivery switch) |
| `no_memory`, `no_verify` | bool | Optional engine flags |
| `memory_db`, `reports_dir`, `cache_dir`, `run_db` | path strings | Optional overrides |
| `plan` | object | `subtopics`, `subquestions`, `queries`, `evidence_requirements`, `needs_current_information` |
| `pending_queries` | string[] | Fresh non-repeated queries for the next step |
| `needs_more_research` | bool | Coverage critic decision |
| `iteration`, `max_iterations` | int | Loop state |
| `iteration_log` | object[] | `{iteration, decision, reason, gaps, queries, source_count, claim_count}` |
| `search_history` | object[] | `{iteration, query, engine, result_count, created_at}` |
| `candidates`, `selected`, `pages` | object[] | Search/selection/extracted sources |
| `evidence` | object[] | Validated passages with `source_index`, `claim`, `passage` |
| `claims` | object[] | Candidate claims derived from evidence |
| `verification` | object[] | See verification item schema |
| `coverage_map` | object | `question -> {covered, overlap_ratio, matched_terms}` |
| `budget` | object | See budget schema |
| `diminishing_streak`, `new_unique_history` | int, object[] | Low-yield stop tracking |
| `critique` | object | Coverage critic result |
| `adversarial_critique`, `critique_rounds_log` | object, object[] | Post-verification adversarial critique and bounded follow-up rounds |
| `final_critique` | object | Final critic strengths/weaknesses/gaps |
| `weakest_claims` | object[] | Lowest-confidence claims |
| `verification_counts` | object | Counts for the five statuses |
| `report` | string | Markdown report |
| `report_issues` | string[] | Report validation issues |
| `exports` | object | `{markdown, pdf, bibtex, ris, pdf_engine, base}` paths/engine |
| `report_path` | string | Markdown report path |
| `memory_id`, `memory_count` | int | SQLite memory record id and total |
| `follow_up_answer` | string | Answer to `follow_up` |
| `issues` | string[] | Accumulated validation/runtime issues |
| `step_ok` | string | Route path that just succeeded |

### Verification item schema

```json
{
  "id": 1,
  "claim": "…",
  "status": "Verified | Partially Verified | Conflicting Evidence | Unsupported | Outdated",
  "label": "supported | partially_supported | conflicting | unverifiable | outdated",
  "confidence": 0.75,
  "rationale": "…",
  "supporting_quote": "exact substring of an extracted page",
  "supporting_sources": [{"source_index": 1, "url": "…", "domain": "…"}],
  "contradictory_quote": "exact substring or empty",
  "contradictory_sources": [],
  "corroboration_count": 2,
  "independent_corroboration": true,
  "source_credibility": 0.8,
  "evidence_type": "factual_claim",
  "section": "",
  "note": "…",
  "last_verified": "ISO-8601 UTC"
}
```

`confidence` is a transparent heuristic, **not** a calibrated probability.

### Budget schema

```json
{
  "started_at": 1797764059.95,
  "started_at_iso": "2026-12-20T10:54:19+00:00",
  "max_total_tokens": 45000,
  "max_cost_usd": 0.0,
  "max_wall_seconds": 240,
  "tokens_used": 19134,
  "cost_usd": 0.0,
  "exhausted_reason": ""
}
```

Tokens are estimated from character counts (chars/4), not a tokenizer.

## Endpoint schemas

### `POST /api/advanced/start`

Request (fields optional unless noted):

```json
{
  "topic": "required string",
  "follow_up": "",
  "max_iterations": 3,
  "depth": "standard",
  "source_types": ["web"],
  "output_language": "English",
  "audience": "general",
  "citation_style": "APA",
  "require_human_approval": false,
  "delivery_channel": "none",
  "memory_db": null,
  "reports_dir": null,
  "run_db": null
}
```

Input validation in the workflow's `Validate Input JSON` node rejects (rather
than silently clamping) an empty topic, topic/follow_up over 2000 characters,
`max_iterations` outside integer 1–5, `depth` not in `quick|standard|deep`, and
`source_types` without `web` or `academic`.

Response: state with `run_id`, `plan`, `pending_queries`, `coverage_map`,
`budget`, `memory_context`, `prior`, `step_ok`. When
`require_human_approval=true` and `approved` is not already true, the response
has `paused=true`, `approval_status="pending"`, `approval_requested_at`,
`approval_expires_at`, and RunStore status `pending_approval`; the workflow waits
for a form decision before research. The Wait node has a bounded
`limitWaitTime` (default 24 h, build-time `RESEARCH_APPROVAL_WAIT_HOURS`); on
timeout it calls approve with `decision="expire"` so the execution ends cleanly.

### `POST /api/advanced/step`

Request: full state. Response: state updated with new `pages`, `evidence`,
`claims`, `iteration`, `iteration_log`, `coverage_map`, `budget`,
`needs_more_research`, `pending_queries`, `critique`,
`new_unique_history`, `diminishing_streak`. Stops without network if iteration
cap/budget/query exhaustion/no candidate pages applies and records the reason.

### `POST /api/advanced/verify`

Request: full state. Response: state with `verification`, `issues`,
`verification_counts` (when run via workflow/critique).

### `POST /api/advanced/critique`

Request: full state. Response: state with `adversarial_critique`,
`critique_rounds_log`, `critique_round`, `final_critique`, `weakest_claims`,
`verification_counts`, and any additional research/verification performed by
bounded adversarial feedback rounds.

### `POST /api/advanced/report`

Request: full state (must have pages; when `require_human_approval=true`, must
have `approved=true`). Response: state with `report`, `report_issues`, `issues`.

### `POST /api/advanced/save`

Request: state with non-empty `report` and `run_id` (generated if missing).
Idempotent upsert keyed by `run_id`: repeated calls (including after a client
timeout whose first call succeeded server-side) produce one report file, one
memory record, one RunStore row, and the same exports. Response: `report_path`,
`exports`, `memory_id`, `memory_count`, `issues`.

### `POST /api/advanced/followup`

Request: state with `report` (or `verified_report`) and optional `follow_up`.
Idempotent per `(run_id, follow_up_id)` when `memory_id` exists: a retry with the
same `follow_up_id` returns the stored answer and does not call the model or
insert a second row. If `follow_up_id` is absent it is derived from the question
hash. Response: `follow_up_answer`; persisted to `followups`.
Requires approval when the approval gate is enabled.

### `POST /api/advanced/run`

Runs the full pipeline (plan → loop → verify → adversarial critique → report →
save → optional follow-up) in one request. Request: `topic` plus option fields
from the start schema and `no_memory` / `no_verify`. Response: final state plus
`run_id`; RunStore record is marked `completed` with a compact `summary`.

### `POST /api/advanced/approve`

Request: `{"run_id": "<id>", "decision": "approve|reject|expire",
"edited_queries": [...], "edited_subquestions": [...], "resume": true}`.
Loads the run from RunStore (never re-plans). Behaviour:

- `approve`: applies optional edited queries/sub-questions to the stored plan and
  `pending_queries`/`coverage_map`; sets `approved=true`,
  `approval_status="approved"`, `paused=false`; resets `budget.started_at` (and
  clears a wall-clock exhausted reason) so human wait time does not consume the
  research wall-clock budget; RunStore status `approved`.
  When `resume` is true (default) and the stored run has a plan/pages, it then
  runs `resume_research` from the stored state and returns the final state. A
  run with no plan/pages (e.g. a minimal stored record) just returns approved
  state.
- `reject`: sets `approved=false`, `rejected=true`, `approval_status="rejected"`,
  `paused=false`; RunStore status `rejected`; no research runs.
- `expire`: sets `approved=false`, `rejected=false`,
  `approval_status="expired"`, `paused=false`; RunStore status `expired`; no
  research runs. Used by the n8n Wait timeout; an approved/completed run is a
  no-op. A form submission with a missing/unknown decision is treated as
  `expire` (fail closed, never auto-approve).
- expiry: if `approval_expires_at` is in the past, sets `approval_status="expired"`
  and RunStore status `expired`; no research runs.
- double-approve / double-reject / double-expire: idempotent; completed runs
  return stored state.

### `POST /api/advanced/resume`

Request: `{"run_id": "<id>"}`. Resumes an approved run from RunStore state
without re-planning (skips steps already present, finishes research/verify/
critique/report/save/follow-up). For an approved run with
`require_human_approval=true`, resets the wall-clock budget start before
executing. Returns 500 error if the run is unknown or not
approved; a rejected/expired run returns its stored state with `paused=false`.
An already-completed run returns its stored state idempotently. Any unhandled
pipeline failure marks the RunStore status `failed`.

### `GET /api/advanced/run/{run_id}`

Response:

```json
{
  "run_id": "20261220T105740Z-56ca3909",
  "status": "completed",
  "summary": {
    "topic": "…",
    "iteration": 1,
    "sources": 2,
    "report_chars": 13117,
    "memory_id": 8,
    "verification_counts": {"Verified": 0, "Partially Verified": 7, "Conflicting Evidence": 0, "Unsupported": 1, "Outdated": 0},
    "run_id": "20261220T105740Z-56ca3909",
    "report_path": "…",
    "exports": {"markdown": "…", "pdf": "…", "bibtex": "…", "ris": "…"}
  },
  "created_at": "…",
  "updated_at": "…",
  "trace": [
    {"step": "plan", "status": "ok", "duration_ms": 18723, "tokens_estimate": 1336, "cost_usd": 0.0, "detail": {}, "created_at": "…"}
  ]
}
```

Statuses: `created`, `pending_approval`, `planned`, `approved`, `rejected`,
`expired`, `researching`, `verifying`, `critiquing`, `reporting`, `saved`,
`completed`, `failed`.

### `GET /api/advanced/run/{run_id}/state`

Response: `{"run_id": "…", "state": {…full state…}}`.

## RunStore schema (`data/research_runs.sqlite`)

- `runs(run_id PK, state_json, status, summary_json, created_at, updated_at)`
- `run_steps(id PK, run_id, step, status, duration_ms, tokens_estimate,
  cost_usd, detail_json, created_at)`, indexed on `(run_id, id)`.
- Status-only updates preserve existing `summary_json`.
- Follow-ups in `data/research_memory.sqlite`: `followups(..., follow_up_id)` with
  partial unique index `idx_followups_run_followup(research_id, follow_up_id)`
  where `follow_up_id IS NOT NULL AND follow_up_id <> ''`.

## Quick request example

```bash
curl -sS -X POST http://127.0.0.1:8788/api/advanced/run \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $RESEARCH_BRIDGE_TOKEN" \
  -d '{"topic":"How does HTTP/2 multiplex streams?","depth":"quick","max_iterations":1}'
```

## Legacy routes

`/api/recall`, `/api/plan`, `/api/search`, `/api/select`, `/api/extract`,
`/api/report`, `/api/verify-save`, `/api/followup` remain for the original
workflow. They keep their old response fields and are not all rewired to the new
engine. Prefer `/api/advanced/*` for new development.
