# Architecture — AI Research Assistant v2

## System diagram

![Architecture diagram](architecture.svg)

Source: [`architecture.d2`](architecture.d2). It is rendered locally with D2.

## Design goals

- **Verifiable over persuasive:** every factual finding must trace to an exact
  passage that occurs in extracted page text. The model proposes; code validates.
- **Bounded autonomy:** the research loop has hard caps (iterations, source
  budget, repeated-query filtering) that model output cannot override.
- **Honest statuses:** five explicit statuses (`Verified`, `Partially Verified`,
  `Conflicting Evidence`, `Unsupported`, `Outdated`) instead of confidence
  scores or a single binary supported/unsupported flag.
- **Lightweight:** standard-library Python only; no LangGraph or extra services;
  the existing local 9Router free model and Playwright MCP are reused.
- **Additive upgrade:** original `~/ai-research-assistant` is untouched and the
  SQLite migration only adds tables, preserving old `research` rows.

## Component map

| Layer | Module | Responsibility |
| --- | --- | --- |
| CLI | `research_agent.py` | Arg parsing, logging, runs engine, interactive/flag follow-ups |
| HTTP bridge | `n8n_bridge.py` | `/api/advanced/*` routes (step/run/approve/run lookup) + legacy routes; optional bearer auth |
| Orchestrator | `advanced_research.py` | Explicit state machine: budgeted loop, academic sources, diminishing returns, adversarial critique loop, exports, RunStore trace |
| Config | `research_config.py` | Env-configurable limits, depth presets, budget/critique/academic/run-store settings |
| State | `research_state.py` | JSON-serialisable state, normalization, budget object, coverage map |
| Planner | `research_planner.py` | Structured topic plan, subquestions, coverage map, gap queries, repeated-query filter |
| Browser | `browser_tools.py`, `mcp_client.py` | Playwright MCP stdio client, search engines, page text |
| Academic sources | `academic_sources.py` | OpenAlex/Crossref/arXiv/Semantic Scholar connectors, optional Unpaywall, citation expansion |
| Cache | `research_cache.py` | TTL JSON cache for search results and extracted pages |
| Source signals | `source_evaluation.py` | Authority, recency, relevance, quality, canonical URLs, dedupe/ranking |
| Embeddings | `embeddings.py` | Deterministic feature-hashing lexical vectors for near-duplicate detection (not neural) |
| Prompt safety | `prompt_safety.py` | Injection marker detection/neutralisation for untrusted source text |
| Evidence | `evidence_extraction.py` | Untrusted-source wrapping, exact passage validation, deterministic fallback |
| Verification | `claim_verification.py` | Five statuses, exact quote validation, corroboration, conflict, recency, labels/confidence/rationale, deterministic fallback |
| Critics | `research_critic.py` | Coverage critic with hard stops; adversarial critique with bounded follow-up decisions |
| Report | `report_writer.py` | 11-section Markdown report, claim-level table with label/confidence, citation styles, methodology/limitations |
| Exporters | `exporters.py` | Markdown, PDF (headless Chrome, minimal fallback), BibTeX, RIS exports |
| Memory | `memory.py` | Additive SQLite records for research runs (`run_id`), plans, searches, sources, evidence, claims (`last_verified`), iterations, follow-ups |
| RunStore | `run_store.py` | Persistent run state, status, summary and per-step trace (`data/research_runs.sqlite`) |
| LLM client | `agent_core.py` | 9Router chat client, retries, JSON extraction, follow-up answering |
| Legacy verifier | `verification.py` | Original finding verifier kept for compatibility/tests/benchmark baseline |

## Pipeline (state machine)

1. **Start / recall / plan** (`start_research`)
   - Generates `run_id`, applies the depth preset (`quick`/`standard`/`deep`),
     and initializes budget/critique counters and a RunStore record.
   - Recall up to two related memories and a duplicate-topic warning. Memory is
     context only and is never treated as evidence or cited.
   - Ask the model for a structured plan: subtopics, 2–5 queries, evidence
     requirements, `needs_current_information`. Invalid/empty output falls back
     to a deterministic plan.
   - Initialize `pending_queries` with fresh queries only.

2. **Research loop** (`while iterations < max_iterations`)
   - Every model call is guarded by `BudgetedClient` (wall-clock/token/cost
     budget); budget exhaustion stops the loop before a call.
   - Each `run_research_step`:
     - filters out already-used queries (case/whitespace normalised);
     - searches via cache, Playwright MCP, and/or academic connectors
       (OpenAlex/Crossref/arXiv/Semantic Scholar, optional Unpaywall/citation
       expansion) depending on `source_types`; academic results become
       abstract-based pages; academic-only runs skip web search;
     - ranks candidates by authority/relevance/primary bonus with per-domain
       diversity; skips already-selected URLs;
     - visits selected pages via cache or Playwright MCP (max source budget);
     - rejects duplicate/canonical URL and near-duplicate content signatures
       (lexical feature-hashing vectors);
     - extracts validated evidence (LLM proposal accepted only if its passage
       occurs in page text; deterministic sentence fallback otherwise);
     - runs the coverage critic; if gaps remain it proposes fresh gap queries;
     - recomputes the coverage map and tracks consecutive low-yield rounds for
       diminishing-returns stop.
   - Hard stops: iteration cap, source budget, no fresh queries, no new
     candidates/pages, repeated query set, diminishing returns, budget, or
     critic says sufficient.
   - Every decision is appended to `state["iteration_log"]`.

3. **Verification** (`verify_state`)
   - Claims from evidence are sent with source text to the model for one verdict
     per claim. Every supporting/contradictory quote must exactly occur in
     extracted page text.
   - Verified requires independent corroboration when configured; single-source
     support is downgraded to Partially Verified; validated contradictions force
     Conflicting Evidence; time-sensitive claims supported only by old sources
     become Outdated; missing/invalid quotes become Unsupported.
   - Each claim also receives a `label`, heuristic `confidence` (0–1),
     `rationale`, `source_credibility` and `last_verified`; these are
     transparency heuristics, not calibrated probabilities.
   - If the model fails/returns empty, a deterministic exact-text fallback still
     requires verbatim source text (single source downgraded, old time-sensitive
     claims marked Outdated) and records the failure in `note`.

4. **Adversarial critique loop** (`adversarial_critique_state`)
   - Up to `max_critique_rounds` critique rounds identify weaknesses and fresh
     follow-up queries; bounded follow-up research/verification rounds run only
     while iteration budget, fresh queries, and budget remain. If a follow-up
     search fails the error is recorded and existing findings are kept.
   - Produces `critique_rounds_log`, `final_critique`, `weakest_claims` and
     `verification_counts`.

5. **Report** (`report_state`)
   - Drafts report JSON from verified/partially verified claims only, then code
     renders all 11 required sections, the claim-level evidence table (label,
     confidence, citations), and citations derived from each claim's
     `supporting_sources` (never from model text). URLs in model prose are
     stripped; citations are generated in code in the requested style
     (APA/IEEE/BibTeX).
   - `validate_professional_report` checks required sections, all source URLs,
     and every claim id.

6. **Save** (`save_state`) — writes Markdown report file, PDF/BibTeX/RIS
   exports, and saves a full run to SQLite (plan, search history, source
   metadata, evidence, claims, iterations) idempotently by `run_id`, plus
   optional follow-up records. RunStore step traces are recorded throughout.

7. **Follow-up** (`followup_state`) — answers from the saved report and extracted
   source excerpts, then persists the Q/A under the run id.

## Claim status semantics

| Status | Rule enforced in code |
| --- | --- |
| `Verified` | Valid exact supporting quote found and (when required) at least two independent domain groups corroborate. |
| `Partially Verified` | Valid exact supporting quote but single-source when corroboration is required, or partial support per model and verified quote. |
| `Conflicting Evidence` | Valid exact supporting quote plus a validated contradictory quote in extracted text. |
| `Unsupported` | No valid supporting quote (invented/missing quote or model failure without exact fallback match). |
| `Outdated` | Time-sensitive claim whose validated support all comes from sources older than threshold (default 730 days). |

`label` and heuristic `confidence`/`source_credibility` values are added for
transparency and report columns; they are deterministic heuristics, not
calibrated probabilities, and never override the five status rules above.

## Run persistence and trace

- `RunStore` (`run_store.py`, `data/research_runs.sqlite`) stores full state,
  status, compact summary and a per-step trace (`plan`, `research_iteration_N`,
  `verify`, `critique`, `report`, `save`, `followup`) with duration, estimated
  tokens and cost.
- Status-only updates preserve an existing summary (regression-tested).
- `GET /api/advanced/run/{run_id}` and `.../state` expose persisted runs;
  `POST /api/advanced/approve` records human approval when the gate is enabled.

## Resource efficiency

- Standard library only; no new local model, database service, or Docker service.
- Reuses the existing 9Router free route and Playwright MCP command.
- Bounded sources/evidence/claims; max iterations default 3 (max 5 enforced).
- Single browser session, sequential requests (bounded concurrency = 1) to keep
  laptop memory use modest.
- Search results and extracted pages cached for `RESEARCH_CACHE_TTL_HOURS`
  (default 72) under `RESEARCH_CACHE_DIR` (default `.cache/research`).

## Reference insights adopted

See [`GITHUB_REFERENCE_ANALYSIS.md`](GITHUB_REFERENCE_ANALYSIS.md) and
[`EXISTING_PROJECT_AUDIT.md`](EXISTING_PROJECT_AUDIT.md). Adopted patterns
include structured planning/subtopics, gap-driven iterative refinement,
source-quality signals, critic loops with stop conditions, claim/evidence
separation, and state/memory separation. Heavy frameworks (LangGraph) and
pattern-only features from the reference READMEs were not copied blindly.
