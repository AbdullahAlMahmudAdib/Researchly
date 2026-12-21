# Prioritized Backlog (Unimplemented / Partially Implemented)

Statuses reflect this session's evidence. Nothing here is claimed as complete.
No paid APIs or new local model services are proposed; items requiring container
changes or network exposure are marked as needing approval.

## P0 — needed before calling the system production-ready

1. **n8n end-to-end execution with real env vars** — *Verified live (n8n
   2.40.5).* Main workflow (34 nodes, inactive at rest) and linked Error
   Workflow (2 nodes, active — n8n requires an activeVersion to run error
   workflows; it only has an Error Trigger). Verified: manual, Webhook, Form
   trigger (including approval checkbox checked/unchecked), approval
   approve/reject/expire/timeout with edited queries, validation errors, error
   branch with bridge down, and Error Workflow firing. Telegram Trigger and
   optional delivery webhook remain unverified.
2. **Human-approval resume flow** — *Verified live.* Wait form pauses the same
   execution; approve applies edited queries/sub-questions and resumes from
   RunStore; reject and expired/timeout end cleanly; missing/unknown decision
   fails closed as expired; approve/resume resets the wall-clock budget start so
   human wait time does not consume the research budget.
3. **Live 10+ question accuracy benchmark** — *Partial.* Synthetic 18-question
   evaluation and 2 real live quick-depth runs are scored; there is no 10+
   question real-answer benchmark yet. `benchmarks/run_evaluation.py --mode
   live-runs` can score it; run under a maintenance window because each quick run
   took ~103–108s. Need human or rubric-based answer labels, not only lexical
   keyword recall.
4. **Bridge auth enabled end-to-end** — *Verified live.* Bearer token on the
   bridge and `RESEARCH_BRIDGE_TOKEN` in the n8n container; no token / wrong
   token 401, correct token 200/404, minimal `/health` without token, no token
   echo, constant-time compare. Trigger-level (Webhook/Form) auth credentials
   are still not configured.

## P1 — important quality and reliability gaps

5. **Live academic-source verification** — *Unverified live.* Academic connectors
   (OpenAlex, Crossref, arXiv, Semantic Scholar, optional Unpaywall/PyPI-style
   helpers) have code and an offline mocked integration test, but no live
   academic-source run was performed. Test rate limits, network failures,
   citation expansion, `UNPAYWALL_EMAIL`, and mixed `web`+`academic` runs.
6. **Real delivery channels** — *Partial.* Markdown/PDF/BibTeX/RIS files and an
   optional generic webhook delivery switch exist; email/Slack/Telegram delivery
   with credentials is not implemented. `RESEARCH_DELIVERY_WEBHOOK_URL` path is
   untested because the env variable is unset.
7. **Follow-up idempotency** — *Verified (unit tests + live duplicate probe).*
   `/api/advanced/followup` is idempotent per `(run_id, follow_up_id)` with a
   unique index; a retry returns the stored answer without calling the model or
   inserting a second row. The n8n Follow-up node retries 3x (fixed 2 s).
8. **Structured evaluation and regression gates** — *Partial.* 18-question
   synthetic validation + 2 live runs are scored; add versioned result snapshots,
   baseline comparisons for live answer quality, and a CI-style pass/fail gate.
9. **Token/cost accounting fidelity** — *Partial.* Budget uses character-based
   token estimates (chars/4); cost is 0 unless `RESEARCH_COST_PER_1K_TOKENS` is
   configured. If the free route exposes usage fields, parse real usage; keep
   free-model default.
10. **n8n trigger testing** — *Partial.* Webhook `lastNode` response, Form
    Trigger v2.5 field mapping, approval checkbox, Wait form fields, validation
    errors, and linked Error Workflow were exercised live. Telegram Trigger
    remains disabled/unconfigured, and trigger-level Webhook/Form auth
    credentials are not set up.
11. **Report/delivery payload size** — *Partial.* Delivery payload uses a
    1,200-char report excerpt; full-report delivery/attachment behavior and
    retries for large reports are not implemented.

## P2 — enhancements and polish

12. **Semantic embeddings** — *Partial by constraint.* `embeddings.py` is a
    deterministic feature-hashing lexical vector used for near-duplicate checks;
    not neural. A local embedding model was not added (resource/free-only
    constraint); request approval before changing.
13. **Contradiction clustering and explanation** — *Partial.* Exact validated
    contradictory quotes are detected per claim; multi-source conflict grouping
    and human-readable explanations are limited.
14. **Memory management** — *Not implemented.* No delete/retention API, no merge
    of duplicate topics, token-overlap relevance only.
15. **Parallel fetching** — *Not implemented.* Single Playwright browser session,
    sequential fetches; academic connectors do bounded parallel HTTP only.
16. **Citation formatting completeness** — *Partial.* APA/IEEE/BibTeX report
    styles and BibTeX/RIS export are heuristic; no full CSL engine, no locale
    variants.
17. **Full localization** — *Partial.* `output_language` is passed to prompts,
    but section headings/templates remain English and validation assumes English
    section titles.
18. **Operational hardening** — *Partial.* Bridge has optional token auth and IP
    allow-list but no rate limiting/TLS; RunStore has no retention/rotation;
    logs are plain stdout.
19. **Workflow maintainability** — *Not implemented.* Workflow is one main
    process plus an error workflow; splitting long HTTP steps into sub-workflows
    or modularizing error handling remains a nice-to-have.
20. **More golden datasets** — *Partial.* 18-question golden set covers technical
    and AI topics; add domain-specific sets and multilingual fixtures.
