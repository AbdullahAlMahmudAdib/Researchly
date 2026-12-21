# API Reference

## CLI: `research_agent.py`

| Flag | Default | Description |
| --- | --- | --- |
| `--topic TEXT` | interactive prompt | Research topic |
| `--out DIR` | `./reports` | Directory for generated reports/exports |
| `--follow-up QUESTION` | none | Ask after the report; repeatable. If omitted and stdin is a TTY the CLI prompts interactively |
| `--memory-db PATH` | `data/research_memory.sqlite` or `RESEARCH_MEMORY_DB` | SQLite memory path |
| `--no-memory` | off | Disable memory recall and saving |
| `--no-verify` | off | Skip claim verification (report is still written; limitation recorded) |
| `--max-iterations N` | env/default 3 | Clamp 1–5 in engine |

Example:

```bash
python3 research_agent.py \
  --topic "Model Context Protocol (MCP) overview" \
  --max-iterations 2 \
  --out reports \
  --follow-up "What does the specification say about JSON-RPC message format?"
```

## HTTP bridge: `n8n_bridge.py`

```bash
python3 n8n_bridge.py --host 127.0.0.1 --port 8788 --allow-cidr 172.17.0.0/16
```

- JSON request body must be an object, max 5 MiB; responses use
  `Cache-Control: no-store`.
- Success responses include `"step_ok": "<route>"`; handler failures return HTTP
  500 `{"error": "...", "step_failed": "<route>"}`.
- Access control: loopback, bind address, or IP inside allowed `--allow-cidr`.
  Other clients get 403.
- Optional bearer auth: when `RESEARCH_BRIDGE_TOKEN` is set in the bridge
  environment, all routes except an unauthenticated `/health` require
  `Authorization: Bearer <token>` (401 otherwise). Keep tokens in env only.
- `GET /health` returns status, route list and `auth_required`; it includes model
  and memory path only when authorized or auth disabled.
- Full request/response schemas: [`BRIDGE_CONTRACT.md`](BRIDGE_CONTRACT.md).

### Advanced routes

| Route | Purpose | Request fields | Response additions |
| --- | --- | --- | --- |
| `POST /api/advanced/start` | Recall memory + create plan + `run_id` | `topic` (required), optional `follow_up`, `max_iterations`, `depth`, `source_types`, `output_language`, `audience`, `citation_style`, `require_human_approval`, `delivery_channel`, `memory_db`, `reports_dir`, `cache_dir`, `run_db`, `no_memory`, `no_verify` | Full state with `run_id`, `plan`, `pending_queries`, `coverage_map`, `budget`, `prior`, `memory_context` |
| `POST /api/advanced/step` | One search/select/extract/evidence/critic iteration (with academic and diminishing-returns handling) | Full state JSON | Updated state: `pages`, `evidence`, `claims`, `search_history`, `iteration`, `iteration_log`, `coverage_map`, `needs_more_research`, `pending_queries`, `critique`, `budget` |
| `POST /api/advanced/verify` | Claim-level verification | Full state JSON | `verification`, `issues` |
| `POST /api/advanced/critique` | Adversarial critique + bounded feedback research | Full state JSON | `adversarial_critique`, `critique_rounds_log`, `final_critique`, `weakest_claims`, `verification_counts` |
| `POST /api/advanced/report` | Write report (approval-gated) | Full state JSON | `report`, `report_issues`, `issues` |
| `POST /api/advanced/save` | Idempotent save report/exports + memory | State with `report` | `report_path`, `exports`, `memory_id`, `memory_count` |
| `POST /api/advanced/followup` | Answer one follow-up and persist it | State with `report` + `follow_up` | `follow_up_answer` |
| `POST /api/advanced/run` | Full pipeline in one request | `topic` + options above + `follow_up`, `no_memory`, `no_verify` | Final state + RunStore `completed` record |
| `POST /api/advanced/approve` | Approve a run for report/save | `{"run_id": "..."}` | Merged state with `approved=true`, RunStore status `approved` |
| `GET /api/advanced/run/{run_id}` | Compact run summary + step trace | path `run_id` | `{run_id,status,summary,created_at,updated_at,trace}` |
| `GET /api/advanced/run/{run_id}/state` | Full saved state for a run | path `run_id` | `{run_id,state}` |

State fields (abridged; full table in `BRIDGE_CONTRACT.md`): `topic`,
`follow_up`, `run_id`, `depth`, `max_iterations`, `iteration`, `plan`, `prior`,
`memory_context`, `search_history`, `pending_queries`, `candidates`, `selected`,
`pages`, `evidence`, `claims`, `verification`, `critique`,
`adversarial_critique`, `critique_rounds_log`, `final_critique`, `gaps`,
`iteration_log`, `needs_more_research`, `coverage_map`, `budget`,
`diminishing_streak`, `report`, `report_issues`, `issues`, `exports`,
`report_path`, `memory_id`, `memory_count`, `follow_up_answer`,
`require_human_approval`, `approved`, `delivery_channel`.

### Legacy routes (kept compatible for the original workflow)

| Route | Purpose | Response fields preserved |
| --- | --- | --- |
| `POST /api/recall` | Memory recall | `prior`, `memory_context` |
| `POST /api/plan` | Plan (now uses structured planner) | `queries`, plus new `plan` |
| `POST /api/search` | Playwright search | `candidates` |
| `POST /api/select` | Select top 3 candidates | `selected` |
| `POST /api/extract` | Fetch up to 3 pages | `pages` |
| `POST /api/report` | Legacy report | `report`, `issues` |
| `POST /api/verify-save` | Legacy verify + save | `verified_report`, `verification`, `issues`, `memory_id`, `memory_count` |
| `POST /api/followup` | Legacy follow-up | `follow_up_answer` |

Legacy routes are not all rewired to the new engine (e.g. `/api/verify-save`
still uses `verification.py`). Prefer `/api/advanced/*`.

## n8n workflows

Files (generated by `workflows/build_advanced_workflow.py`):

- `workflows/ai-research-assistant-advanced-workflow.json` — main workflow,
  **27 nodes**, inactive, imported/updated as `pYUsVhJxS5ztuXom`.
- `workflows/ai-research-assistant-error-workflow.json` — Error Trigger handler,
  2 nodes, inactive, imported as `48NFx4NRoB2DDGkm` and linked through main
  `settings.errorWorkflow`.

Main flow:

1. Triggers: manual, Webhook POST `/ai-research-assistant/run` (v2.1), Form
   Trigger (v2.5), and a disabled optional Telegram Trigger (v1.5).
2. `Research Request (edit values)` Set node extracts from `$json.body` or
   `$json` and applies defaults → `Validate Input JSON` Code node (validates
   topic, bounds, depth, source types, booleans, delivery channel).
3. `1 · Start (Recall + Plan)` → `Planned Queries?` → bounded
   `2 · Research Step (bounded loop)` / `Continue Research Loop?` → `Has Sources?`.
4. `3 · Verify Claims` → `4 · Final Critique` (adversarial) →
   `Critique Feedback Needed? (new)` (edge back to research step or forward) →
   `Approval Required? (new)` → `5 · Write Report` → `6 · Save Report & Memory`.
5. `Follow-up Requested?` → `7 · Answer Follow-up` or skip → `Validate Final JSON`
   → `Delivery Configured? (new)` → optional `NEW · Deliver to Webhook` →
   `NEW · Done (summary output)`.
6. Error handling: every bridge HTTP node has `retryOnFail: true`, `maxTries: 3`,
   explicit `options.timeout` (180–240s), and error output routed to
   `Error Handler (stop with detail)` (StopAndError). Missing queries/sources use
   StopAndError nodes. Approval stop uses StopAndError. The linked Error Workflow
   formats execution errors without exposing secrets.
7. URLs use `$env.RESEARCH_BRIDGE_URL` (fallback `http://127.0.0.1:8788`) and the
   optional delivery URL uses `$env.RESEARCH_DELIVERY_WEBHOOK_URL`. HTTP nodes
   send `Authorization: Bearer <$env.RESEARCH_BRIDGE_TOKEN or ''>`; no tokens,
   credentials, or private IPs are embedded in JSON.
8. Delivery HTTP failure does not fail the run (the report is already saved).
9. Workflow is inactive; do not activate until `RESEARCH_BRIDGE_URL` is set in
   the n8n runtime environment (see `RUNNING.md`).

## Follow-up contract

Follow-ups are answered from the saved report and extracted source excerpts;
memory context is optional and never cited as a source. Answers are stored in
the `followups` table when a `memory_id` is present. Retries can append duplicate
follow-up rows (documented backlog item).
