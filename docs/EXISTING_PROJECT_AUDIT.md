# Existing Project Audit — AI Research Assistant

Date: 2026-12-20
Audited snapshot: copied from `~/ai-research-assistant` into the working directory
`~/ai-research-assistant-v2` (original left untouched). The exported workflow
`workflows/ai-research-assistant-full-workflow.json` was also inspected.

## 1. Current Architecture (verified from code)

The project is standard-library Python with one model route:
`oc/deepseek-v4.1-flash-free` via local 9Router (`agent_core.py:20-24`).

Pipeline in `research_agent.py`:

1. Optional SQLite memory recall (`memory.py`).
2. DeepSeek search plan: 2-3 queries (`agent_core.py:176-224`).
3. Playwright MCP web search over SearXNG/Marginalia/Bing
   (`browser_tools.py:45-119`, `search_web` at `browser_tools.py:259`).
4. DeepSeek selects 3 candidate pages (`agent_core.py:226-294`).
5. Playwright MCP fetches 3 readable pages, max 7000 chars each
   (`browser_tools.py:331-388`).
6. DeepSeek writes a short report with 5 findings (`agent_core.py:296-430`).
7. Verification checks each of the 5 findings for an exact evidence quote
   (`verification.py:69-227`).
8. Save Markdown to `reports/` and record to SQLite (`memory.py:100-160`).
9. Optional follow-up answers from report + page excerpts
   (`agent_core.py:432-534`).

Current tests: 32 tests in 5 files pass; `ruff check .` passes. Existing public
helpers/CLI/n8n bridge routes are covered and must be preserved.

## 2. Strengths Worth Preserving

- One explicit free model only; provider key resolved without logging secrets
  (`agent_core.py:41-63`).
- Playwright MCP for all browser work; no paid APIs, no extra dependencies.
- Exact-quote evidence check currently rejects fabricated evidence
  (`verification.py:81-120`).
- SQLite memory survives across runs and is used as context, not as a source.
- n8n bridge exposes visible step-by-step HTTP routes and an existing exposed
  workflow (`n8n_bridge.py`, `workflows/`).
- Tests and a runnable visual workflow page exist.

## 3. Weaknesses and Gaps

### Architecture / orchestration
- Strictly linear pipeline; no research loop, no gap detection, no re-planning,
  no repeated-query detection, no stop/iteration reason logging.
- `agent_core.make_search_plan` caps at 3 queries, no subtopics, no evidence
  requirements, no current-information requirement detection.
- Only one model and one LLM pass per role; no separate critic/reflection stage.
- `research_agent.py` top-level function is monolithic; hard to reuse outside
  CLI/n8n bridge.

### Search / source coverage
- Max 3 selected pages (`agent_core.py:276`, `browser_tools.py:31`); source count
  does not adapt to topic complexity.
- Candidates from up to 12 results (`browser_tools.py:30`); no primary-source
  preference beyond LLM selection, no source metadata (publication date, author,
  source type, independence).
- No duplicate/syndicated-content detection beyond canonical URL keys.
- Search engines are scraped; no per-source caching.

### Evidence extraction / verification
- Only 5 numbered key findings are verified (`verification.py:69-120`);
  important facts, overview claims, and other factual claims are not checked.
- Statuses limited to `supported`, `partial`, `unsupported`, `unverified`.
  No `Conflicting Evidence` or `Outdated` detection.
- No claim extraction from raw pages; no support/contradiction retrieval step;
  no independent corroboration check; no date/context checks.
- Exact substring check is good but not entailment; no evidence table with
  source titles/dates/sections; no untrusted-content instruction warning.
- Verification prompt sends truncated page text (4500 chars) and only the
  finding; it cannot search for contradictory passages.

### Report quality
- Report sections limited to Topic Overview, 5 Key Findings, Important Facts,
  Source URLs, Short Conclusion (`agent_core.py:27-33`).
- No Executive Summary, Research Objective, Methodology, Claim-Level Evidence
  Table, Conflicting Evidence, Limitations/Knowledge Gaps, or References.
- Verification table uses `## Source Verification` (not claim-level with
  claim IDs and quotes/dates); interpretations/uncertainty not explicitly
  separated from facts.

### Memory
- Single `research` table: topic, report, sources JSON (title+url), model,
  created_at (`memory.py:104-115`).
- Does not store plans, search history, source metadata, extracted evidence,
  verified claims, iterations, or follow-up conversations.
- No duplicate-research detection beyond relevance overlap; prior report text
  is included in prompt context (marked context-only) but not structured.
- No migration/versioning for new tables.

### Error handling / resources
- Router retries 3 times with backoff; search falls through engines; pages skip
  thin/challenge pages. Good basics, but:
  - No request cache; repeated research redoes search/extraction/model calls.
  - No configurable iteration/budget guards because there is no loop.
  - No input length limit, no prompt-injection indicator, no explicit
    untrusted-content delimiter in extraction.
  - n8n bridge has no timeout/error metadata beyond 500 JSON; no retry/error
    branches in workflow.

### n8n integration
- Workflow has 10 nodes: Manual trigger → Set topic/follow-up → 8 HTTP Request
  nodes to hardcoded `http://192.168.0.125:8788/api/...`
  (`workflows/ai-research-assistant-full-workflow.json`).
- No dynamic form/chat input, no conditional loop, no error branches, no retry
  settings, no follow-up routing/IF, no env-based URL.
- Live workflow is marked `availableInMCP: true` and instance-level MCP is
  enabled with 0 connected clients (security note, not changed here).
- Bridge binds to a LAN-facing host IP in the old setup because Docker
  container could reach the host LAN IP but not `172.17.0.1`; this is fragile and
  must be replaced by an env-configured URL + documented host networking.

## 4. Capability Matrix: Existing vs Target

| Capability | Existing | Target |
|---|---|---|
| Planning | 2-3 queries | subtopics, diverse queries, evidence requirements, current-info flag |
| Search | 3 pages, 12 candidates | multi-query, primary preference, metadata, dedupe/syndication, adaptive count |
| Evidence | report findings only | claim + passage + source + date + section + context |
| Source eval | LLM selection only | deterministic authority/recency/relevance/quality/independence signals |
| Verification | 3 statuses, 5 findings | claim-level statuses Verified/Partially Verified/Conflicting Evidence/Unsupported/Outdated + corroboration/contradiction |
| Loop | none | bounded autonomous plan→search→extract→analyze→gaps→research again→verify→critic→report (max 3) |
| Memory | topics/reports/sources | topics, plans, search history, source metadata, evidence, verified claims, reports, follow-ups |
| Report | 5 sections | 11 professional sections + claim-level evidence table |
| Evaluation | none | 10-question benchmark harness; comparative baseline vs upgraded |
| n8n | linear hardcoded HTTP | env URLs, form input, loop/IF, error branches, retry, follow-up route |
| Tests | 32 unit tests | unit + integration + benchmark + n8n JSON validation |

## 5. Risks / Constraints Found

- Environment has ~7.4 GiB RAM with low free memory; avoid new services, heavy
  frameworks, or parallel browser processes. Standard-library Python + reuse of
  existing Playwright MCP is the right path.
- Existing `data/research_memory.sqlite` has 6 records from prior runs; schema
  migration must be additive (`CREATE TABLE IF NOT EXISTS`) and preserve old
  records/tests.
- 9Router free model can occasionally return empty content; retries and
  deterministic fallbacks are required, and failures must be reported honestly.
- The existing workflow is exposed to MCP and uses hardcoded LAN IP. Updated JSON
  must use env-based URLs and no private IP; do not auto-activate it.
- Do not claim accuracy improvement without comparative evidence. Benchmarks
  must report actual run scope and any unverified/limited areas.
