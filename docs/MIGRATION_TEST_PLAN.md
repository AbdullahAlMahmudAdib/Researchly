# Migration and Test Plan

Scope: move from the original `~/ai-research-assistant` and original n8n
workflow (`XtPSqHL778FLzFhd`) to `~/ai-research-assistant-v2` without modifying
or deleting the original project, original workflow, or existing SQLite rows.

## 1. Pre-migration backup

```bash
cd ~/ai-research-assistant-v2
mkdir -p backups
cp -a data/research_memory.sqlite "backups/research_memory.$(date -u +%Y%m%dT%H%M%SZ).sqlite"
# research_runs.sqlite is new in v2; back it up only if it already exists
[ -f data/research_runs.sqlite ] && cp -a data/research_runs.sqlite "backups/research_runs.$(date -u +%Y%m%dT%H%M%SZ).sqlite"
cp -a workflows/ai-research-assistant-advanced-workflow.json backups/ 2>/dev/null || true
```

Do not prune Docker resources or modify original directories. The original
workflow and original project remain untouched.

## 2. Database migration (additive, automatic)

Opening `data/research_memory.sqlite` with the v2 `ResearchMemory` runs
`_init_db()`:

- creates new tables `research_plans`, `search_history`, `sources`, `evidence`,
  `claims`, `iterations`, `followups` with `IF NOT EXISTS`;
- adds `research.run_id` and unique index `idx_research_run_id`;
- adds `claims.last_verified` with `ALTER TABLE ... ADD COLUMN` if missing.

No table, column, or row is dropped or renamed. Existing rows have `run_id`
NULL (allowed by the unique index) and remain readable. Verify:

```bash
python3 - <<'PY'
from memory import ResearchMemory
m = ResearchMemory("data/research_memory.sqlite")
print("records:", m.count())
PY
```

RunStore creates `data/research_runs.sqlite` (or `RESEARCH_RUN_DB`) on first
use with `runs` and `run_steps` tables.

## 3. Engine and bridge rollout

1. Deploy the updated Python files into `~/ai-research-assistant-v2`.
2. Run static checks and tests (section 6).
3. Start/restart the bridge:
   ```bash
   python3 n8n_bridge.py --host 127.0.0.1 --port 8788
   # Docker-hosted n8n (verified pattern):
   python3 n8n_bridge.py --host <host-lan-ip> --port 8788 --allow-cidr 172.17.0.0/16
   ```
4. Optional hardening (recommended): export `RESEARCH_BRIDGE_TOKEN` before
   starting the bridge and set the same variable inside the n8n runtime so HTTP
   nodes send `Authorization: Bearer ...`. Keep the token out of JSON files.
5. Verify `GET /health` and run a quick `/api/advanced/run` request.

## 4. n8n workflow migration

The builder writes two files:

- `workflows/ai-research-assistant-advanced-workflow.json` (main, inactive)
- `workflows/ai-research-assistant-error-workflow.json` (Error Trigger, inactive)

Steps:

1. Import the error workflow first (keep inactive), note its workflow id.
2. Build/import the main workflow with that id linked:
   ```bash
   RESEARCH_ERROR_WORKFLOW_ID=<error-workflow-id> \
     python3 workflows/build_advanced_workflow.py
   ```
   In this environment the imported ids are:
   - main: `pYUsVhJxS5ztuXom` (27 nodes, `active=false`)
   - error: `48NFx4NRoB2DDGkm` (2 nodes, `active=false`)
3. In the n8n runtime environment set:
   - `RESEARCH_BRIDGE_URL=http://<reachable-bridge-host>:8788` (required)
   - `RESEARCH_BRIDGE_TOKEN=<same token as bridge>` (optional but recommended)
   - `RESEARCH_DELIVERY_WEBHOOK_URL=https://...` (optional delivery target)
   Also verify `$env` access is allowed in this n8n version/config (it is not
   changed here without approval).
4. Optional: configure a Header Auth credential on the Webhook Trigger, and a
   Telegram credential if enabling the disabled Telegram Trigger node.
5. Validate the workflow JSON in n8n or with the MCP validator, then run it
   manually with a topic. Do **not** activate it until you intend it to serve
   triggers.
6. Optional human approval: set `require_human_approval=true` on the request.
   Report/save/follow-up are blocked until `POST /api/advanced/approve` with the
   run's `run_id` (then resume). The workflow's approval branch currently stops
   with clear instructions; resuming requires stepping/continuing from the
   saved RunStore state or re-running without the approval flag.

## 5. Original workflow compatibility

- `XtPSqHL778FLzFhd` is not modified.
- Legacy bridge routes (`/api/recall`, `/api/plan`, `/api/search`,
  `/api/select`, `/api/extract`, `/api/report`, `/api/verify-save`,
  `/api/followup`) remain available with their old fields.
- Existing CLI flags remain accepted; new behavior is additive.

## 6. Test plan

### Offline / fast (must pass every change)

```bash
python3 -m unittest discover -s tests -v
ruff check .
python3 -m py_compile *.py benchmarks/*.py workflows/*.py tests/*.py
python3 benchmarks/run_benchmark.py
python3 benchmarks/run_evaluation.py --mode synthetic
```

Expected:
- 84 tests pass; ruff clean; compile OK.
- 12-question verifier benchmark: upgraded 60/60 exact vs baseline 24/60;
  unsafe acceptance 0/36 vs 24/36.
- 18-question synthetic golden evaluation: upgraded 90/90 exact vs baseline
  36/90; unsafe acceptance 0/54 vs 36/54; contradictions detected 18/18;
  citation precision 100%; coverage ~94%.

### Live integration (needs local 9Router + Playwright MCP)

1. `POST /api/advanced/run` with `depth=quick`, `max_iterations=1`, a topic and
   optional follow-up.
2. Confirm HTTP 200, `run_id`, non-empty report, `report_issues=[]`, exports
   created (`.md`, `.pdf`, `.bib`, `.ris`), memory record saved, and follow-up
   answered when requested.
3. `GET /api/advanced/run/{run_id}` shows `status=completed`, populated
   `summary`, and per-step trace.
4. `python3 benchmarks/run_evaluation.py --mode live-runs` scores saved runs.
5. Optional approval test: call `/api/advanced/start` with
   `require_human_approval=true`; `/save` or `/report` must fail with approval
   error until `/api/advanced/approve` is called.

### n8n end-to-end (pending environment approval in this sandbox)

1. Set `RESEARCH_BRIDGE_URL` (and optionally `RESEARCH_BRIDGE_TOKEN`) in the n8n
   container environment; restart only with approval.
2. Run the main workflow manually with a topic and inspect each node output and
   the RunStore trace.
3. Trigger the Webhook and Form paths; verify validation errors route to
   StopAndError and the linked Error Workflow receives failures.

### Optional security checks

```bash
semgrep --config auto .   # if available
```

Do not log secrets or commit tokens. The bridge uses plain HTTP and should stay
on localhost/trusted networks.

## 7. Rollback

1. Deactivate/stop using the new workflow; the original workflow
   `XtPSqHL778FLzFhd` was untouched and can still be used with legacy routes.
2. Restore the bridge code or stop the v2 bridge; the original project directory
   is intact.
3. If a memory backup is needed, restore the backed-up
   `data/research_memory.sqlite` after stopping processes that use it. Because
   migrations were additive, old code can still read the original tables; new
   tables/columns are harmless. `data/research_runs.sqlite` can simply be
   removed if RunStore history is not needed.
