# Known Limitations and Unverified Areas

## Verification and confidence guarantees

- Verification is conservative but not proof of objective truth. It checks that
  quotes occur verbatim in extracted text, whether two independent domain groups
  contain a supporting quote, whether a validated contradictory quote exists, and
  whether time-sensitive support is old.
- Semantic entailment is still judged by the model. A paraphrased claim with an
  exact but only partly relevant quote can be marked `Partially Verified`.
- `confidence` values are transparent heuristics (0–1), **not calibrated
  probabilities**. `source_credibility` is also heuristic.
- The deterministic fallback used when the model fails only checks exact text
  presence. It cannot detect contradictions or paraphrase differences and records
  the model failure in each claim's `note`.
- Source-quality signals (authority, recency, relevance, evidence quality) and
  source-type detection are regex/heuristic, not guarantees.
- Date parsing and author extraction are regex heuristics and can miss or
  mis-parse non-ISO dates.
- Prompt-injection detection (`prompt_safety.py`) uses marker regexes; it can
  miss novel phrasings or over-neutralize legitimate quotations. Untrusted source
  text is wrapped for prompts, and source blocks neutralise detected markers.

## Duplicates and embeddings

- Candidate/page dedupe uses canonical URL, a content signature, and a
  deterministic feature-hashing lexical vector. `embeddings.py` is **lexical**,
  not neural/semantic; near-duplicate threshold 0.98 can still miss paraphrased
  duplicates.
- Generic short titles are intentionally excluded from title dedupe to avoid
  dropping distinct search results; duplicate detection relies on URL/DOI/
  signature/vector.

## Live model and search reliability

- The free route occasionally returns an empty response or non-JSON output. The
  client retries (3 attempts, exponential backoff) and modules fall back
  deterministically. Fallback output is weaker than a successful model response.
- Search engines through Playwright MCP are inconsistent: in earlier live runs
  SearXNG returned zero results for some queries and Marginalia supplied
  candidates. Relevance scoring is simple token overlap and can select
  off-topic pages.
- Pages are truncated to 7,000 characters; paywalled, JS-only, blocked, or
  bot-challenge pages may be skipped (thin pages under 300 chars are rejected).
- Only a single browser session runs sequentially; no parallel page fetching.
- Token budgets use character-based estimates (chars/4), not a real tokenizer.
  `cost_usd` is 0 unless `RESEARCH_COST_PER_1K_TOKENS` is configured; the default
  free model remains free.

## Loop, planning, academic sources and budgets

- Maximum iterations default 3, hard-clamped 1–5. Additional iterations require
  critic gaps, remaining iteration budget, and fresh non-repeated queries.
- Diminishing returns stop after consecutive low-yield rounds (default 2); an
  iteration that finds no new unique pages ends the loop without incrementing
  `iteration`.
- Adversarial critique follow-up rounds are bounded by critique rounds,
  iteration cap, fresh queries, and budget. If a follow-up research step fails,
  the error is recorded and existing verified findings continue.
- Academic connectors (OpenAlex, Crossref, arXiv, Semantic Scholar, optional
  Unpaywall, citation expansion) are implemented and covered by an offline mocked
  test, but **no live academic-source run** was performed. Rate limits, network
  failures, and mixed `web`+`academic` behavior remain unverified live.
- Depth presets adjust limits but do not guarantee better answers for every
  topic.

## Memory, cache and RunStore

- Memory relevance is token-overlap based, not semantic. Duplicate topics are
  warned about but not blocked or merged; no delete/retention API exists.
- Prior memory is context only and never evidence or a citation source.
- SQLite schema relationships (`research_id`) are logical; no foreign keys or
  cascading deletes exist. Additive migration adds null `run_id`/`last_verified`
  columns/indexes without altering existing rows.
- File cache stores search results, pages, and academic responses keyed by query
  or URL, TTL default 72h; it does not cache model calls and is not manually
  invalidated by the app.
- RunStore (`data/research_runs.sqlite`) persists states and step traces. There
  is no retention/pruning. Status-only updates preserve summaries, but test
  fixtures must use temporary run databases (now enforced in tests).
- Report save is idempotent by `run_id`; follow-up persistence is **not**
  idempotent and a retry can append duplicate follow-up rows.

## Evaluation scope

- The 12-question / 60-claim legacy benchmark and the 18-question / 90-claim
  golden evaluation use scripted adversarial model output to isolate verifier
  rules; they do not measure live search or real LLM reasoning accuracy.
- Live scoring currently covers **2 actual quick-depth runs**, using lexical
  keyword recall and local citation-precision checks, not human-graded answers.
  A 10+ question live answer benchmark remains backlog.
- Benchmark/evaluation outputs are JSON + Markdown under `benchmarks/results/`.

## n8n workflow status

- Main workflow (`pYUsVhJxS5ztuXom`, 34 nodes, inactive at rest) and Error
  Workflow (`48NFx4NRoB2DDGkm`, 2 nodes, **active**, linked via
  `settings.errorWorkflow`) passed validation and were exercised live in n8n
  2.40.5.
- The Error Workflow must stay active: n8n 2.x only executes an error workflow
  that has an `activeVersion`. It contains only an Error Trigger and cannot
  start research; the main workflow remains inactive except during approved test
  windows.
- Verified live: manual execution, Webhook trigger, Form trigger (field mapping
  and approval checkbox checked/unchecked), approval pause, approve with edited
  queries, reject, malformed/missing-decision fail-closed expiry, Wait timeout
  expiry, validation errors (empty topic, >2000-char topic, `max_iterations`
  outside 1–5, invalid `depth`), error branch with bridge down, linked Error
  Workflow firing, bearer-token auth, and `$env` access in expressions.
- Human approval gate: report/save/follow-up are blocked until approval; the
  Wait form resumes the same execution. Human wait time no longer consumes the
  research wall-clock budget (budget start is reset on approve/resume).
- Not verified live: Telegram Trigger (disabled, no credential configured),
  optional generic delivery (`RESEARCH_DELIVERY_WEBHOOK_URL` unset), and live
  n8n-native retry of Save/Follow-up (idempotency is proved by unit tests and
  the live duplicate-save probe).
- Free-model quota (`HTTP 429 FreeUsageLimitError`) forced deterministic
  fallbacks in several live runs; report quality remains Partial, not a
  model-written evaluation.
- Legacy bridge routes remain for the original workflow and are not all rewired
  to the new engine (e.g. `/api/verify-save` still uses `verification.py`).

## Bridge security and operations

- Bearer-token authentication is optional and disabled unless
  `RESEARCH_BRIDGE_TOKEN` is set. Without it, security relies on bind address and
  IP CIDR allow-list. The bridge uses plain HTTP (no TLS), no rate limiting, and
  must stay on localhost/trusted networks.
- Request bodies are capped at 5 MiB.
- Bridge and CLI are synchronous; long model calls take tens of seconds to
  minutes. There is no job queue beyond caller-held JSON state and RunStore.
- Logs are plain stdout; no secret values are printed by the code, but operators
  should avoid placing secrets in request payloads.

## Environment notes

- GNOME window targeting previously needed a logout/login for the accessibility
  extension; this work did not depend on it.
- The n8n container environment was not modified; Docker resources were not
  pruned; no changes were made to `~/ai-research-assistant`.
