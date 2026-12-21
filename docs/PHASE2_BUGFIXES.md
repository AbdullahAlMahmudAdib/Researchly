# Phase 2 Live Bugfixes (2026-12-20)

All items below were found during live headful n8n runs (n8n 2.40.5) and fixed.
Tests: `python3 -m unittest discover -s tests` → **99 tests OK**; `ruff check .`
→ clean.

## Bugs fixed

1. **Approval form field keys (label vs fieldName).** n8n Wait/Form submissions
   arrive keyed by `fieldLabel` (`Decision`, `Edited queries ...`), not
   `fieldName` (`decision`). The old code read `form.decision`, got `undefined`,
   and defaulted to `approve`; selecting `reject` in the form approved the run
   instead (exec 16). Fixed in `Approval Request (new)` with label/field
   fallbacks; verified reject clean close in exec 17 (RunStore `rejected`, zero
   report files).
2. **Wait form field indices and fail-closed decision.** The Wait form fields
   are `field-0` (Decision), `field-1` (queries), `field-2` (sub-questions).
   A missing/unknown decision used to default to `approve`. Now only
   `approve`/`reject` are accepted; anything else becomes `expire` (fail
   closed). Verified: exec 31 (malformed submission without Decision) →
   `approval_status=expired`, execution `success`, no research.
3. **Unbounded Wait + timeout auto-approve risk.** The Wait node had no
   `limitWaitTime`, so an abandoned approval execution stayed `waiting` forever;
   on a timeout the original pre-wait item would also have looked like
   "no decision". Added `limitWaitTime` (`afterTimeInterval`, default 24 h,
   build-time `RESEARCH_APPROVAL_WAIT_HOURS`), and non-submitted input now maps
   to `decision="expire"`. Verified with a temporary 36 s-wait workflow:
   exec 32 `waiting` → `success`, RunStore `expired`, no report.
4. **Error workflow never fired.** n8n 2.x only executes an error workflow that
   has an `activeVersion`; the linked error workflow was inactive, so every
   failure logged "not active and cannot be executed". Activated the error
   workflow (2 nodes, only an Error Trigger; it cannot start research). Verified:
   exec 20 failure → error workflow exec 21 `success` with failed workflow id,
   execution id, last node, and message; also exec 22→24 and exec 23→25.
5. **Explicit empty topic replaced by the default topic.** The Set node used
   `||` fallbacks, so `{"topic": ""}` became the default MCP topic and ran a full
   research job (exec 19). Changed fallbacks to `??` so an explicit empty string
   reaches validation; verified exec 20 → `Validation failed: topic must be a
   non-empty string` + error workflow.
6. **Out-of-range input silently clamped.** `max_iterations=99` was clamped to 5
   and an unknown `depth` defaulted to `standard`. `Validate Input JSON` now
   rejects `max_iterations` outside integer 1–5 and `depth` outside
   `quick|standard|deep`. Verified exec 22 (max_iterations) and exec 23 (depth),
   with error workflow 24/25.
7. **Form Trigger approval checkbox broken.** The checkbox field had no
   `fieldOptions`, so the form rendered an empty option and sent `[""]`; the
   truthy check read it as false even when ticked. Added
   `fieldOptions.values=[{"option":"yes"}]` and a truthy check that handles
   boolean, string, and single-element array values. Verified: exec 30 (checked)
   paused after planning and resumed to a saved report; exec 33 (unchecked)
   had `require_human_approval=false`, `paused=false`, and completed normally.
8. **Human approval wait consumed the wall-clock research budget.** The budget
   `started_at` was set at planning, so approving after the wall-clock limit
   (e.g. >240 s for quick) made resume stop immediately with "wall-clock limit
   exceeded" (exec 28). `_adv_approve`/`_adv_resume` now reset `budget.started_at`
   and clear a wall-clock exhausted reason when approval is granted/resumed.
   Verified live: exec 34 with a paused run whose stored budget was patched to an
   old `started_at` and a wall-clock exhausted reason → approve → resume
   completed in 46.7 s with a saved report. Also covered by two unit tests.

9. **Pipeline failure left RunStore status `running`.** A failure after the
   research loop (the no-pages check in `_execute_planned_pipeline`) raised
   without updating RunStore, leaving exec 28 at `running` despite the n8n
   execution erroring. `run_advanced_research` and `resume_research` now call
   `_mark_run_failed` on any unhandled pipeline exception (idempotent with the
   per-step error trace). Added a unit test; the stale exec 28 row was repaired
   to `failed`.

## Live scenario table (main workflow `pYUsVhJxS5ztuXom` unless noted)

| Exec | Scenario | Result | Status |
| --- | --- | --- | --- |
| 12 | Manual full run | success, report saved | Verified |
| 13 | Bridge down error path | error at Error Handler ("service refused") | Verified |
| 14 | Webhook quick | success in 80 s, report saved | Verified |
| 15 | Approval approve (pre-label-fix) | waiting → resumed → success | Verified (edited queries not applied due to bug 1) |
| 16 | Approval reject (pre-fix) | **bug:** approved instead of rejected | Bug found |
| 17 | Approval reject (post-fix) | success, RunStore `rejected`, 0 report files | Verified |
| 18 | Form trigger huge topic (>2000) | error, `topic too long` | Verified |
| 19 | Webhook `topic:""` (pre-fix) | **bug:** default topic ran full research | Bug found |
| 20 | Webhook `topic:""` (post-fix) | error, `topic must be a non-empty string` | Verified |
| 21 | Error workflow for exec 20 | success (mode `error`), failure details captured | Verified |
| 22 | Form `max_iterations=99` | error, validation message | Verified |
| 23 | Form `depth=banana` | error, validation message | Verified |
| 24, 25 | Error workflow for 22, 23 | success (mode `error`) | Verified |
| 26 | Malformed Wait form submission (pre-fix) | **bug:** missing decision auto-approved; garbage edited query; resume failed | Bug found |
| 28 | Approval with edited query (pre-wallclock-fix) | approved with edits, then resume failed on wall-clock budget; RunStore status left `running` (bug 9) | Bug found; status repaired |
| 30 | Form checked → pause → approve + edited query | success in 76.4 s, edited query used, report saved | Verified |
| 31 | Wait form missing Decision (fail-closed) | success, RunStore `expired`, no research | Verified |
| 32 | Temp workflow 36 s Wait timeout | waiting → success, RunStore `expired`, no report | Verified |
| 33 | Form unchecked checkbox | `require_human_approval=false`, full quick run success | Verified |
| 34 | Approval with patched old/exhausted wall-clock budget | success in 46.7 s, report saved | Verified |

## Final runtime state

- Main workflow `pYUsVhJxS5ztuXom`: **inactive** (read back `active=false`, 34
  nodes), `errorWorkflow=48NFx4NRoB2DDGkm`.
- Error workflow `48NFx4NRoB2DDGkm`: **active** (required by n8n 2.x to execute
  error workflows; Error Trigger only).
- Bridge: `192.168.0.125:8788`, token auth enabled (18 routes).
- Temporary timeout test workflow deleted.

## Remaining unverified items

- Telegram Trigger (disabled, no credential).
- Optional delivery webhook (`RESEARCH_DELIVERY_WEBHOOK_URL` unset).
- Live n8n-native retry of Save/Follow-up (idempotency is proved by unit tests
  and the live duplicate-save probe).
- Free-model quota (`HTTP 429 FreeUsageLimitError`) forced deterministic
  fallbacks in several live runs; report quality is Partial, not model-written
  evaluation.
