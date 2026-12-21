# Phase Report

Working directory: `~/ai-research-assistant-v2` (original
`~/ai-research-assistant` untouched). Only the free configured model
(`oc/deepseek-v4.1-flash-free`) was used; no paid APIs or new local services were
added.

## Phase 0 — Audit and reference study (completed earlier)

- Audited the original project and workflow; findings in
  `docs/EXISTING_PROJECT_AUDIT.md`.
- Studied 8 reference repositories; conclusions in
  `docs/GITHUB_REFERENCE_ANALYSIS.md`.
- Decision: keep an explicit JSON-serialisable state machine (no LangGraph).

## Phase 1 — Core autonomous engine, bridge and workflow v1 (completed earlier)

Delivered structured planner, source evaluation, validated evidence extraction,
five-status claim verification, critic, 11-section report, additive SQLite
memory, cache, CLI, bridge `/api/advanced/*`, legacy routes, and an 18-node
inactive workflow. Earlier verified results: 70 tests, offline benchmark 60/60
vs 24/60, live bridge pipeline and CLI smoke. Those artifacts are preserved and
extended below.

## Phase 2 — This session's changes

### Engine and research quality

- `research_config.py`: depth presets (`quick`/`standard`/`deep`), critique
  rounds, token/cost/wall budgets, diminishing-returns thresholds, academic
  settings, output language/audience/citation style, RunStore path, delivery
  channels, `with_depth`.
- `research_state.py`: `run_id`, budget object, `coverage_map`,
  `diminishing_streak`/`new_unique_history`, critique rounds, source types,
  approval flags, extended normalization.
- `advanced_research.py`:
  - run id generation; budgeted client wrapper (`BudgetedClient`) enforcing
    wall-clock/token/cost limits before model calls;
  - budget checks in the research step and adversarial loop;
  - diminishing-returns stop after consecutive low-yield rounds;
  - academic source integration (abstract-based pages; web and academic can be
    combined; academic-only runs skip web search);
  - coverage map recomputed per iteration; near-duplicate page filtering using
    the lexical embedding helper;
  - fixed candidate title dedupe so generic titles (e.g. "Title 1" in fixtures)
    do not drop distinct URLs;
  - adversarial critique loop (`adversarial_critique_state`) with bounded
    follow-up research rounds, per-round verification, stop conditions
    (iteration cap, no fresh queries, budget, failed follow-up degrades safely),
    and critique logs;
  - `save_state` is idempotent by `run_id`, writes Markdown and exports
    (PDF/BibTeX/RIS), and passes `run_id` to memory;
  - `run_advanced_research` wraps the client, writes RunStore step traces and a
    completed summary.
- `claim_verification.py`: label, heuristic confidence, rationale,
  `source_credibility`, `last_verified`; exact-text prompt-safety neutralisation
  on untrusted source blocks.
- `evidence_extraction.py`, `agent_core.py`, `prompt_safety.py`: shared
  prompt-injection detection/neutralisation and untrusted wrappers.
- `research_critic.py`: `adversarial_critique` with deterministic fallback and
  bounded feedback decision.
- `report_writer.py`: confidence/label columns, citation styles (APA/IEEE/BibTeX),
  output language/audience in prompts, methodology budget/coverage reporting.
- `exporters.py`, `embeddings.py`, `academic_sources.py`: exports, lexical
  feature-hashing vectors, academic connectors.
- `memory.py`: additive `run_id` and `last_verified` columns/index,
  idempotent `save_run`.
- `run_store.py`: persistent run state and step trace; status-only updates
  preserve summaries.

### Bridge (`n8n_bridge.py`)

- Optional `RESEARCH_BRIDGE_TOKEN` bearer authentication (constant-time compare,
  401 responses); `/health` hides sensitive details when auth is required.
- `GET /api/advanced/run/{run_id}` and `.../state` compact/run lookups from
  RunStore; `POST /api/advanced/approve`; approval gate on report/save/follow-up.
- Depth/preset and option passing through `_advanced_config`; advanced step
  persistence with explicit statuses; `/api/advanced/critique` now runs the
  adversarial loop.
- Fixed a bug found in live testing: the post-handler persistence used to
  overwrite a completed RunStore status/summary with `running` and `{}`; fixed in
  `run_store.py` and bridge handlers.

### n8n workflows

- `workflows/build_advanced_workflow.py` now generates:
  - main workflow: 27 nodes, 22 connection sources, 36 valid connections;
    manual + Webhook (v2.1) + Form (v2.5) triggers, disabled optional Telegram
    (v1.5) trigger; dynamic input validation; bounded loop; adversarial critique
    feedback edge; approval gate (StopAndError); StopAndError error branches on
    all bridge HTTP steps; retries 3× and explicit timeouts; optional env-based
    delivery webhook with non-fatal failure; env-based Authorization header;
    follow-up routing; JSON validation; compact final output.
  - error workflow: Error Trigger v1 → formatter Code node (2 nodes).
- Both validate with the n8n MCP validator (0 errors, 0 warnings).
- Imported into local n8n **inactive**:
  - main: `pYUsVhJxS5ztuXom` (updated existing workflow, `active=false`, 27 nodes)
  - error: `48NFx4NRoB2DDGkm` (`active=false`, 2 nodes)
  - main settings link `errorWorkflow` to the error workflow.
- No container environment was modified; the workflow has not executed inside
  n8n. Old workflow `XtPSqHL778FLzFhd` is untouched.

### Evaluation and tests

- `benchmarks/golden_questions.json`: 18 questions × 5 claims = 90 claims.
- `benchmarks/run_evaluation.py`: synthetic before/after verification,
  coverage, citation-precision, contradiction metrics + live RunStore scoring.
- `tests/test_upgrades.py`: 11 new tests (budget, depth, academic-only run,
  adversarial follow-up loop, diminishing returns, idempotent save + exports,
  prompt safety, labels/weakest claims, RunStore summary preservation, bridge
  auth/run lookup/approval gate).
- Updated workflow JSON static tests for the new nodes/edges and error
  workflow.
- Tests now isolate RunStore (`run_db`) to temp directories so unit tests do not
  pollute live run history.

## Verified results (Phase 2)

All were run from `~/ai-research-assistant-v2` in this session:

| Command | Actual result |
| --- | --- |
| `ruff check .` | All checks passed! |
| `python3 -m unittest discover -s tests` | **Ran 84 tests … OK** |
| `python3 -m py_compile advanced_research.py` / test files | OK |
| `python3 benchmarks/run_benchmark.py` (prior 12q/60 claims) | upgraded 60/60, baseline 24/60, unsafe 0/36 vs 24/36 |
| `python3 benchmarks/run_evaluation.py --mode all` | Synthetic: 18q/90 claims, baseline exact 36/90, upgraded 90/90, unsafe 36 vs 0, contradictions 18/18, citation precision 1.0, coverage 0.9445. Live: 2 runs, mean keyword recall 1.0, mean citation precision 1.0, 33,488 tokens, 210.527s total traced latency. |
| OpenAPI/n8n validator via MCP on main workflow | `valid: true`, 27 nodes, 36 valid connections, 0 errors, 0 warnings |
| n8n API create/update/read-back | main `pYUsVhJxS5ztuXom` inactive; error `48NFx4NRoB2DDGkm` inactive; errorWorkflow linked |
| Live bridge run 1 (`/api/advanced/run`, quick, max_iterations=1, follow-up) | HTTP 200 in 107.7s; run_id `20261220T105419Z-e61cfc5b`; 2 pages, 8 verification (6 partial, 2 unsupported), report 10,874 chars, 0 issues, follow-up 768 chars, memory #7, exports md/pdf/bib/ris (Chrome) |
| Live bridge run 2 (quick, max_iterations=1, no follow-up) | HTTP 200 in 103.1s; run_id `20261220T105740Z-56ca3909`; 2 pages, 8 verification (7 partial, 1 unsupported), report 13,117 chars, 0 issues, memory #8, exports all, RunStore status `completed` with populated summary and 6 trace steps |

## Status summary

- **Verified:** unit tests, static checks, synthetic evaluation, two live bridge
  runs, RunStore persistence (after the status bug fix), workflow validation,
  inactive import/update and error-workflow link.
- **Partially Verified:** live answer-quality accuracy (only 2 live runs; live
  scorer uses lexical keyword recall and local citation checks, not human
  grading); n8n workflow behavior beyond validation/import (not executed from
  n8n); delivery webhook and academic connectors (tests/mocks only, not live).
- **Unverified / Blocked:** n8n execution with env vars
  (`RESEARCH_BRIDGE_URL`, optional token/delivery URL; container unchanged
  pending approval); Telegram trigger (disabled, credential not configured);
  approval resume flow; live 10+ question benchmark.
- **Outdated/None:** no fabricated claims; earlier phase metrics remain labelled
  as earlier-phase measurements.

## What to test next

1. With approval, set `RESEARCH_BRIDGE_URL` (and optionally
   `RESEARCH_BRIDGE_TOKEN`, `RESEARCH_DELIVERY_WEBHOOK_URL`) in the n8n container
   and execute the main workflow manually, then Webhook/Form triggers; verify
   StopAndError branches and the Error Workflow receive failures. Keep inactive
   until intentional activation.
2. Run a 10+ question live quick-depth evaluation in a maintenance window (fast
   enough: ~100–110s each); score with `benchmarks/run_evaluation.py --mode
   live-runs` and add human rubric checks for answer correctness.
3. Test a mixed `source_types=["web","academic"]` run and an academic-only run
   live; verify provider rate limits and Unpaywall behavior.
4. Test approval end-to-end once the resume flow is added (backlog P0 #2).
5. Enable bridge token and n8n header auth together; verify 401 without token
   and success with token from n8n.
6. Add a duplicate follow-up retry test/implementation if retries are enabled.
