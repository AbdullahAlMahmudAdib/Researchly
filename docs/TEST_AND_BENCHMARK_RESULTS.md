# Test and Benchmark Results

Date: 2026-12-20 (UTC output timestamps; local UTC+6). All results below are from
actual commands run in `~/ai-research-assistant-v2`; no results were fabricated.

> **Latest results:** Phase 2 (depth/budget/academic/adversarial/run-store/
> workflow/evaluation) results are recorded in **section 7** below. Sections 1–6
> are the earlier verified measurements kept for before/after history.

## 1. Unit tests and static checks

Commands:

```bash
python3 -m unittest discover -s tests
ruff check .
python3 -m py_compile *.py benchmarks/*.py workflows/*.py tests/*.py
```

Observed results:

- Unit tests: **70 tests, OK** (`Ran 70 tests in 1.564s`).
- `ruff check .`: **All checks passed!**
- `py_compile`: **OK**.
- Resource-warning run (`python3 -W error::ResourceWarning -m unittest discover -s tests`):
  passed after closing SQLite connections in `memory.py`.

Test coverage includes:

- Original 32 tests preserved (memory, verification, follow-ups, research helpers,
  bridge basics).
- New engine: config bounds, state normalization, planner/repeat filter, source
  evaluation/dedupe/ranking, evidence exact-passage validation/injection flag,
  all five verification statuses, contradicting/invented quote handling,
  corroboration, outdated rule, critic hard stops, deterministic fallbacks,
  bounded loop, follow-up persistence, cache TTL/corruption.
- Additive SQLite migration test (legacy DB preserved, new tables created).
- Bridge HTTP round-trip for `/api/advanced/run` and error path.
- Static validation of the 18-node n8n workflow JSON (env URL, retries, error
  branches, loop condition, follow-up routing, JSON validation, no creds/IPs).

## 2. Offline accuracy benchmark (before vs after)

Command:

```bash
python3 benchmarks/run_benchmark.py
```

Files generated:

- `benchmarks/results/benchmark_results.json`
- `benchmarks/results/BENCHMARK_RESULTS.md`

Dataset: **12 questions × 5 claims = 60 claims**, labelled with the five statuses
(`Verified`, `Partially Verified`, `Conflicting Evidence`, `Unsupported`,
`Outdated`). Both the legacy verifier and upgraded verifier received identical
fixture pages and identical adversarial model behaviour (the model over-claims
every claim as supported/verified; validators must correct it).

Observed results:

| Metric | Baseline (legacy `verification.py`) | Upgraded (`claim_verification.py`) |
| --- | --- | --- |
| Exact status accuracy | 24/60 (40.0%) | **60/60 (100.0%)** |
| Unsafe acceptance of non-factual claims | 24/36 (66.7%) | **0/36 (0.0%)** |
| False rejection of supportable claims | 0/24 (0.0%) | 0/24 (0.0%) |
| Questions fully correct | 0/12 | **12/12** |

Accepted-as-factual counts by gold status:

| Gold status | Count | Baseline accepted | Upgraded accepted |
| --- | --- | --- | --- |
| Verified | 12 | 12 | 12 |
| Partially Verified | 12 | 12 | 12 |
| Unsupported | 12 | 0 | 0 |
| Conflicting Evidence | 12 | 12 | 0 |
| Outdated | 12 | 12 | 0 |

Caveat (also stated in the benchmark output): this is an **offline
verification-layer benchmark with scripted model output**. It isolates exact
quote validation, corroboration, conflict/recency rules, and status taxonomy; it
does not measure live search quality or real LLM reasoning accuracy.

Note: an early benchmark run exposed a real false positive in the
time-sensitivity regex (`version` matched "version control system"). The regex
was narrowed, a regression test was added, and the benchmark was rerun to the
60/60 result above.

## 3. Live integration run (9Router + Playwright MCP + SQLite + bridge APIs)

Setup: bridge restarted from v2 as
`python3 n8n_bridge.py --host <host-lan-ip> --port 8788 --allow-cidr 172.17.0.0/16`;
model `oc/deepseek-v4.1-flash-free` via local 9Router; temporary DB
`/tmp/opencode/live-memory.sqlite` and output `/tmp/opencode/live-reports`.

| Step (bridge endpoint) | Observed result |
| --- | --- |
| `/api/advanced/start` | 9.8s; plan with 5 subtopics, 5 queries, 4 evidence requirements; 0 prior records in fresh temp DB |
| `/api/advanced/step` | 83.6s; 5 queries searched (SearXNG returned 0 for 3, Marginalia supplied results; 24 unique candidates); 4 pages extracted (4, 7, 7, 2.8k chars); 19 validated evidence items -> 18 claims; 1 iteration; critic fallback warning shown ("Critic response was not an object") |
| `/api/advanced/verify` | 52.0s; model retried an empty response; **10 Partially Verified, 8 Unsupported**, 0 Verified/Conflicting/Outdated; validation issues `[]` (all stored quotes occur in extracted text) |
| `/api/advanced/critique` | 25.2s; model returned empty on all 3 attempts -> deterministic final critique fallback explicitly recorded |
| `/api/advanced/report` | 11.2s; 14,472 chars; 11/11 required sections present; validation issues `[]` |
| `/api/advanced/save` | Report saved; SQLite record #1 created |
| `/api/advanced/followup` | 4.8s; 1,184-char grounded answer; persisted 1 row in `followups` |

Report copy: `reports/live-demo-report.md`.

SQLite row counts from the live run:

| Table | Rows |
| --- | --- |
| research | 1 |
| research_plans | 1 |
| search_history | 5 |
| sources | 4 |
| evidence | 18 |
| claims | 18 |
| iterations | 1 |
| followups | 1 |

Why no `Verified` in this live run: the model response for claims was largely
single-source or lacked exact verifiable quotes, so the conservative validator
downgraded to `Partially Verified` or `Unsupported`. This is expected behavior
of the corroboration/quote rules; it is not a test failure.

## 4. Live CLI smoke run (final code, cached path)

Command:

```bash
python3 research_agent.py \
  --topic "Model Context Protocol (MCP) overview" \
  --max-iterations 1 \
  --out /tmp/opencode/cli-reports \
  --no-memory --no-verify \
  --follow-up "What is JSON-RPC used for in MCP?"
```

Observed:

- Exit code: **0**.
- Steps completed in **58.2s**; 4 source pages; report written to
  `/tmp/opencode/cli-reports/model-context-protocol-mcp-overview-advanced-20261220-161400.md`.
- Validation warning (expected because `--no-verify`): `verification disabled by no_verify flag`.
- Follow-up answered with citations from the saved report/sources (JSON-RPC 2.0
  message framing quote with source marker `[2]`).
- Cache smoke via bridge: after one live step (87.6s), replaying the same step
  with a fresh state used search/page cache hits and completed in 33.5s with
  the same 4 pages and 18 evidence items; 8 cache-hit log lines observed; cache
  size ~68 KB.

## 5. n8n integration

- `docker ps`: `n8n Up` on `127.0.0.1:5678->5678/tcp` (n8n 2.40.5, host volume reused; no container changes).
- `GET http://127.0.0.1:5678/healthz`: HTTP 200.
- n8n public API `GET /api/v1/workflows`: 2 existing workflows returned
  (`OpenCode MCP Demo`, `AI Research Assistant — Full Workflow`, both inactive);
  original workflow `XtPSqHL778FLzFhd` was not modified.
- Generated workflow: `workflows/ai-research-assistant-advanced-workflow.json`
  (18 nodes, 16 connection sources, 7 HTTP nodes).
- Created inactive through n8n API; read-back verified workflow id
  `pYUsVhJxS5ztuXom`, `active=false`, 18 nodes, 16 connection sources; n8n
  accepted the workflow schema.
- Not activated and not executed from inside n8n (needs `RESEARCH_BRIDGE_URL`
  in n8n runtime environment; not set without approval). Backend endpoints used
  by the workflow were executed live directly in section 3.

## 6. Commands summary

| Command | Result |
| --- | --- |
| `python3 -m unittest discover -s tests` | 70 tests OK |
| `ruff check .` | All checks passed |
| `python3 -m py_compile ...` | OK |
| `python3 benchmarks/run_benchmark.py` | upgraded 60/60 (100%) vs baseline 24/60 (40%); unsafe accepts 0/36 vs 24/36 |
| Live bridge pipeline | completed; report validation 0 issues, follow-up persisted |
| Live CLI smoke | exit 0, 58.2s, report + follow-up produced |
| n8n API create/readback | inactive workflow accepted, 18 nodes, active=false |

## 7. Phase 2 results (latest)

All command outputs below were observed in this workspace on 2026-12-20.

### 7.1 Tests and static checks

| Command | Observed result |
| --- | --- |
| `ruff check .` | `All checks passed!` |
| `python3 -m unittest discover -s tests` | `Ran 84 tests in 6.1s` — **OK** |
| `python3 -m py_compile ...` | exit 0 |

New tests (11) cover budget enforcement, depth presets, academic-only runs,
adversarial follow-up research, diminishing returns, idempotent save/exports,
prompt-safety neutralisation, verification labels/weakest claims, RunStore
summary preservation, bridge auth, run lookup and approval gating. Existing 70
tests remain and now isolate RunStore to temporary databases so tests do not
pollute live run history.

### 7.2 Offline verification benchmark (12 questions / 60 claims)

`python3 benchmarks/run_benchmark.py`:

- Upgraded exact status accuracy **60/60 (100%)** vs baseline **24/60 (40%)**.
- Unsafe acceptance of non-factual claims **0/36** vs **24/36**.
- This is scripted-model verification-layer testing, not live LLM accuracy.

### 7.3 Golden evaluation (18 questions / 90 claims) + live scoring

Command: `python3 benchmarks/run_evaluation.py --mode all`

Synthetic (scripted adversarial outputs):

| Metric | Baseline | Upgraded |
| --- | --- | --- |
| Exact status accuracy | 36/90 (40.0%) | **90/90 (100.0%)** |
| Support rate on gold-factual claims | 36/36 (100%) | 36/36 (100%) |
| Unsafe acceptance of non-factual claims | 36/54 (66.7%) | **0/54 (0.0%)** |
| Contradiction detection | — | **18/18 (100%)** |
| Contradiction false positives | — | 0 |
| Citation precision (local exact-quote/source validation) | not measurable (legacy has no local quote validation) | **100%** |
| Mean sub-question coverage | not measured | **94.45%** |

Live scoring from RunStore (only actual saved runs, after removing 53 test
fixture runs and repairing the first live record affected by the fixed status
overwrite bug):

- Scored runs: **2** (topic 1 MCP question with follow-up; topic 2 RAG question).
- Mean keyword recall: **1.0** (lexical keyword presence in report text).
- Mean citation precision: **1.0** (factual verdicts with validated exact
  quote + source reference).
- Total estimated tokens: **33,488**; total traced latency: **210.527s**.
- Outputs: `benchmarks/results/evaluation_synthetic.{json,md}` and
  `benchmarks/results/evaluation_live_runs.{json,md}` (filenames:
  `evaluation_synthetic.json`, `EVALUATION_SYNTHETIC.md`,
  `evaluation_live_runs.json`, `EVALUATION_LIVE_RUNS.md`).

Caveat: synthetic numbers isolate validator rules. Live numbers cover only 2
runs and keyword recall is not semantic answer grading (tracked in backlog).

### 7.4 Live bridge runs (Phase 2 code)

Bridge: `python3 n8n_bridge.py --host <host-lan-ip> --port 8788 --allow-cidr 172.17.0.0/16`
(health returned 17 routes, `auth_required=false`, model
`oc/deepseek-v4.1-flash-free`).

Run 1 (`POST /api/advanced/run`, depth `quick`, `max_iterations=1`, follow-up):

- HTTP 200 in **107.7s**; `run_id=20261220T105419Z-e61cfc5b`.
- Sources: 2 pages; verification: 8 (6 Partially Verified, 2 Unsupported);
  report: **10,874 chars**, `report_issues=[]`.
- Critique rounds: 1, severity medium; follow-up answer: 768 chars.
- Exports: Markdown, PDF (Chrome engine), BibTeX, RIS all created.
- Memory record #7; budget tokens_used 19,134 (estimated), wall 240s cap.
- The run was initially saved as `running` with empty summary due to a bridge
  post-handler persistence bug; fixed and the record repaired to `completed`.

Run 2 (quick, `max_iterations=1`, no follow-up, RAG topic) after the fix:

- HTTP 200 in **103.1s**; `run_id=20261220T105740Z-56ca3909`.
- Sources: 2 pages; verification: 8 (7 Partially Verified, 1 Unsupported);
  report: **13,117 chars**, `report_issues=[]`; critique rounds: 1, severity
  medium; exports all created; memory record #8.
- `GET /api/advanced/run/{run_id}` returned `status=completed` with populated
  summary (`iteration=1`, `sources=2`, `report_chars=13117`, `memory_id=8`,
  `verification_counts`) and trace steps `plan`, `research_iteration_1`,
  `verify`, `critique`, `report`, `save` all `ok`.

### 7.5 n8n validation and import

- n8n MCP validator on main workflow: `valid: true`, 27 nodes, 26 enabled, 4
  triggers, **36 valid connections, 0 invalid, 0 errors, 0 warnings**.
- Error workflow validator: valid, 2 nodes, 1 valid connection, 0 errors.
- Created error workflow via n8n API: id `48NFx4NRoB2DDGkm`, `active=false`.
- Updated main workflow via n8n API: id `pYUsVhJxS5ztuXom`, `active=false`,
  27 nodes, settings `errorWorkflow=48NFx4NRoB2DDGkm`.
- Read-back confirmed inactive status, node names, and settings.
- Not executed from inside n8n: `RESEARCH_BRIDGE_URL` is not set in the n8n
  container and the container environment was not changed without approval.

### 7.6 Commands summary (Phase 2)

| Command | Result |
| --- | --- |
| `ruff check .` | All checks passed |
| `python3 -m unittest discover -s tests` | 84 tests OK |
| `python3 benchmarks/run_benchmark.py` | 60/60 vs 24/60; unsafe 0/36 vs 24/36 |
| `python3 benchmarks/run_evaluation.py --mode all` | 18q/90 claims: 90/90 vs 36/90; unsafe 0 vs 36; contradictions 18/18; citation precision 1.0; coverage 0.9445; live 2 runs, tokens 33,488, latency 210.527s |
| Live `/api/advanced/run` | 2 runs HTTP 200 (107.7s, 103.1s), reports 0 issues, exports, completed RunStore records |
| n8n workflow validation/import | main 27 nodes + error 2 nodes, both inactive, `errorWorkflow` linked |

### 7.7 Phase 2 hardening + live n8n execution (2026-12-20)

| Command / scenario | Result |
| --- | --- |
| `ruff check .` | All checks passed |
| `python3 -m unittest discover -s tests` | **99 tests OK** |
| Live n8n manual execution | exec 12 `success`, report saved |
| Bridge-down error path | exec 13 `error` at Error Handler; main workflow error branch verified |
| Webhook quick run | exec 14 `success` in 80 s, report saved |
| Approval pause + approve + edited query | exec 30 `success` in 76.4 s, edited query used, report saved |
| Approval reject | exec 17 `success`, RunStore `rejected`, 0 report files |
| Wait timeout expiry (temp 36 s workflow) | exec 32 `waiting` → `success`, RunStore `expired`, no report |
| Fail-closed missing decision | exec 31 `success`, RunStore `expired`, no research |
| Form checkbox checked / unchecked | exec 30 paused+resumed / exec 33 ran without pause |
| Validation: empty topic, >2000 topic, max_iterations=99, invalid depth | exec 20, 18, 22, 23 all `error` with expected messages |
| Linked Error Workflow | exec 21, 24, 25 `success` (mode `error`) for exec 20, 22, 23 |
| Wall-clock budget reset on approval | exec 34 with patched old/exhausted budget → `success`, report saved |
| Pipeline failure marks RunStore `failed` | unit test; stale exec 28 row repaired to `failed` |
| Final workflow state | main `pYUsVhJxS5ztuXom` inactive (34 nodes); error `48NFx4NRoB2DDGkm` active (required by n8n 2.x) |

Details and the bug list are in `docs/PHASE2_BUGFIXES.md`. Live report quality
remains Partial because free-model `HTTP 429 FreeUsageLimitError` forced
deterministic fallbacks in several runs.
