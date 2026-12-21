# Phase 2 Workflow Retry / Timeout Audit

Workflow: `workflows/ai-research-assistant-advanced-workflow.json`
(34 nodes, inactive; imported as `pYUsVhJxS5ztuXom`). Node versions were checked
against the live n8n instance (n8n 2.40.5): Wait `typeVersion` 1.3 supports
`resume: "form"`; HTTP Request 4.5; Form Trigger 2.5.

## Retry policy

- **Only idempotent endpoints retry:** `/api/advanced/save` (proved by
  `tests/test_phase2.py` three-call and timeout-then-retry tests) and
  `/api/advanced/followup` (idempotent per `(run_id, follow_up_id)`).
  Both use n8n `retryOnFail: true`, `maxTries: 3`, `waitBetweenTries: 2000` ms.
  n8n's native retry delay is fixed (2 s), **not exponential**; this is a known
  limitation, not described as exponential backoff.
- **Non-idempotent endpoints do not retry:** start, step, verify, critique,
  report, approve, resume. A failure routes to the error output →
  `Error Handler (stop with detail)` (StopAndError) and the linked Error
  Workflow. Retrying them could duplicate model calls or state mutations.
- Optional delivery webhook does not retry (receiver idempotency unverified);
  its failure does not fail the run.

## Per-node worst case (all attempts timing out)

| Node | Timeout/try | Retries | Worst case | Notes |
| --- | --- | --- | --- | --- |
| 1 · Start | 180 s | 1 | 180 s | planning + memory recall |
| 2 · Research Step | 180 s | 1 | 180 s/call | at most `max_iterations` calls (3 standard, 5 deep, 1 quick) |
| 3 · Verify Claims | 180 s | 1 | 180 s/call | can run again after critique feedback (≤ iterations) |
| 4 · Final Critique | 180 s | 1 | 180 s/call | can run again after critique feedback (≤ iterations) |
| 5 · Write Report | 180 s | 1 | 180 s | once |
| 6 · Save Report & Memory | 120 s | 3 (2 s waits) | 364 s | idempotent; proved |
| 7 · Answer Follow-up | 120 s | 3 (2 s waits) | 364 s | idempotent; only when follow_up non-empty |
| Deliver to Webhook | 30 s | 1 | 30 s | optional, non-fatal |
| Approval Decision | 60 s | 1 | 60 s | approval only |
| Resume Approved Run | 540 s | 1 | 540 s | approval only; idempotent endpoint but no retry to keep node < 10 min |

No single node can block more than **9 minutes** (540 s Resume Approved Run);
all other nodes are ≤ 6.1 minutes (364 s Save/Follow-up with retries).

## Whole-run worst-case examples (all nodes timing out)

- **Quick depth, 1 iteration, no follow-up:**
  180 (start) + 180 (step) + 180 (verify) + 180 (critique) + 180 (report) +
  364 (save) + 30 (delivery) = **1,294 s ≈ 21.6 min**.
  With one follow-up: +364 s = **1,658 s ≈ 27.6 min**.
- **Standard depth, 3 iterations, follow-up:**
  180 + 3×180 (step) + 3×180 (verify) + 3×180 (critique) + 180 (report) +
  364 (save) + 364 (follow-up) + 30 (delivery) = **2,738 s ≈ 45.6 min**.
- **Approval path (Wait form is bounded by `limitWaitTime`, default 24 h):**
  start 180 + human wait (≤ `RESEARCH_APPROVAL_WAIT_HOURS`, default 24 h) +
  decision 60 + resume 540 = **780 s ≈ 13 min** plus human wait.
  On Wait timeout the workflow calls approve with `decision="expire"` and ends
  cleanly (no research). Human wait time is excluded from the research
  wall-clock budget because approve/resume resets `budget.started_at`.
  Resume itself is bounded internally by the bridge research budget
  (quick 240 s / standard 900 s / deep 1800 s model wall limit, though an
  in-flight provider call can exceed the budget check until it returns).

Normal measured quick runs were ~103–108 s total end-to-end, far below these
worst cases. The whole-run worst case is bounded by node caps and iteration
limits, not by a separate workflow-level timer.
