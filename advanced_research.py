#!/usr/bin/env python3
"""Lightweight autonomous research state machine (no LangGraph dependency).

Logical components: Supervisor (pipeline), Planner, Search Agent, Source
Evaluation Engine, Content Extraction Engine, Evidence Manager, Claim
Verification Engine, Research Critic, Report Writer, Memory Manager.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from academic_sources import (
    academic_record_to_candidate,
    academic_record_to_page,
    search_academic_sources,
)
from agent_core import answer_follow_up, extract_json, slugify
from browser_tools import BrowserSession, fetch_pages, search_web
from claim_verification import (
    validate_claim_results,
    verification_counts,
    verification_summary_line,
    weakest_claims,
)
from embeddings import cosine_similarity, embed_text
from evidence_extraction import claims_from_evidence, extract_evidence
from exporters import export_all
from llm_adapter import (
    HealthStatus,
    LLMCapabilities,
    LLMClient,
    LLMResponse,
    LLMResponseError,
    LLMUnsupportedCapabilityError,
    LLMUsage,
    ModelInfo,
    create_llm_client,
)
from memory import ResearchMemory, format_memory_context
from report_writer import write_professional_report
from research_cache import ResearchCache
from research_config import ResearchConfig
from research_critic import adversarial_critique, critique_research, final_critique
from research_planner import (
    build_coverage_map,
    filter_new_queries,
    make_research_plan,
    plan_additional_queries,
)
from research_state import new_state, normalize_state, record_iteration
from source_evaluation import (
    canonical_url,
    content_signature,
    domain_of,
    evaluate_source,
    select_new_candidates,
)


class ResearchLogger:
    def __init__(self) -> None:
        self.step_number = 0
        import time

        self.start = time.monotonic()

    def step(self, title: str) -> None:
        self.step_number += 1
        import time

        elapsed = time.monotonic() - self.start
        print(f"\n[STEP {self.step_number} | {elapsed:5.1f}s] {title}", flush=True)

    def info(self, message: str) -> None:
        print(f"  -> {message}", flush=True)

    def warning(self, message: str) -> None:
        print(f"  !! {message}", flush=True)

def _compact_prior(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": record.get("id"),
            "topic": record.get("topic"),
            "created_at": record.get("created_at"),
            "score": record.get("score"),
        }
        for record in records
    ]

class BudgetExceeded(RuntimeError):
    """Raised before an LLM call when a configured run budget is exhausted."""


class BudgetedClient:
    """Wrap an LLM client to enforce token/cost/wall-clock budgets per run.

    Retry ownership: BudgetedClient never retries. It calls the inner
    adapter chat() exactly once; transport retries belong to the adapter.
    """

    def __init__(self, inner: LLMClient, state: dict[str, Any], config: ResearchConfig):
        self.inner = inner
        self.state = state
        self.config = config
        self.model = getattr(inner, "model", config.model)

    def chat(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        budget = self.state.setdefault("budget", {})
        if budget.get("exhausted_reason"):
            raise BudgetExceeded(str(budget["exhausted_reason"]))
        started = float(budget.get("started_at") or time.time())
        wall_limit = int(budget.get("max_wall_seconds") or self.config.max_wall_seconds)
        if wall_limit > 0 and time.time() - started > wall_limit:
            budget["exhausted_reason"] = f"wall-clock limit exceeded ({wall_limit}s)"
            raise BudgetExceeded(str(budget["exhausted_reason"]))
        input_chars = sum(len(str(message.get("content") or "")) for message in messages)
        estimated_input = max(1, input_chars // 4)
        tokens_used = int(budget.get("tokens_used") or 0)
        token_limit = int(budget.get("max_total_tokens") or self.config.max_total_tokens)
        if token_limit > 0 and tokens_used + estimated_input > token_limit:
            budget["exhausted_reason"] = f"token budget limit exceeded ({token_limit} estimated tokens)"
            raise BudgetExceeded(str(budget["exhausted_reason"]))
        max_cost = float(budget.get("max_cost_usd") or self.config.max_cost_usd)
        if max_cost > 0 and self.config.cost_per_1k_tokens > 0:
            projected_cost = (tokens_used + estimated_input) / 1000.0 * self.config.cost_per_1k_tokens
            if projected_cost > max_cost:
                budget["exhausted_reason"] = f"cost budget limit exceeded (${max_cost})"
                raise BudgetExceeded(str(budget["exhausted_reason"]))
        response = self.inner.chat(messages, **kwargs)
        estimated_output = max(1, len(str(response)) // 4)
        budget["tokens_used"] = tokens_used + estimated_input + estimated_output
        budget["cost_usd"] = round(
            float(budget["tokens_used"]) / 1000.0 * self.config.cost_per_1k_tokens, 6
        )
        if max_cost > 0 and float(budget["cost_usd"]) > max_cost:
            budget["exhausted_reason"] = f"cost budget limit exceeded (${max_cost})"
        return response

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> LLMResponse:
        before = int((self.state.get("budget") or {}).get("tokens_used") or 0)
        text = self.chat(messages, max_tokens=max_tokens, temperature=temperature, retries=retries)
        after = int((self.state.get("budget") or {}).get("tokens_used") or 0)
        info = self.get_model_info()
        usage = LLMUsage(total_tokens=max(0, after - before), estimated=True)
        return LLMResponse(text=text, model=self.model, provider=info.provider, usage=usage)

    def generate_structured(
        self,
        messages: list[dict[str, str]],
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int = 2500,
        temperature: float = 0.2,
        retries: int = 3,
    ) -> Any:
        response = self.generate(
            messages, max_tokens=max_tokens, temperature=temperature, retries=retries
        )
        try:
            data = extract_json(response.text)
        except Exception as exc:
            raise LLMResponseError("model response is not valid structured JSON") from exc
        if schema:
            expected = schema.get("type")
            if expected == "object" and not isinstance(data, dict):
                raise LLMResponseError("structured response is not an object")
            if expected == "array" and not isinstance(data, list):
                raise LLMResponseError("structured response is not an array")
            required = schema.get("required")
            if isinstance(required, (list, tuple)) and isinstance(data, dict) and any(
                key not in data for key in required
            ):
                raise LLMResponseError("structured response is missing required keys")
        return data

    def stream(self, messages: list[dict[str, str]], **kwargs: Any):
        raise LLMUnsupportedCapabilityError(
            "streaming is not supported through BudgetedClient in Phase 2"
        )

    def tool_call(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
        **kwargs: Any,
    ) -> LLMResponse:
        raise LLMUnsupportedCapabilityError(
            "tool calling is not supported through BudgetedClient in Phase 2"
        )

    def get_model_info(self) -> ModelInfo:
        getter = getattr(self.inner, "get_model_info", None)
        if callable(getter):
            try:
                return getter()
            except Exception:  # noqa: BLE001, S110 - passthrough falls back to a safe default
                pass
        return ModelInfo(
            provider=str(getattr(self.config, "provider", "9router") or "9router"),
            model=self.model,
            adapter="budgeted",
            execution_mode=str(getattr(self.config, "execution_mode", "engine") or "engine"),
        )

    def get_capabilities(self) -> LLMCapabilities:
        getter = getattr(self.inner, "get_capabilities", None)
        if callable(getter):
            try:
                return getter()
            except Exception:  # noqa: BLE001, S110 - passthrough falls back to a safe default
                pass
        info = self.get_model_info()
        return LLMCapabilities(
            provider=info.provider,
            adapter=info.adapter,
            execution_mode=info.execution_mode,
            text_generation=True,
            structured_json=True,
            native_structured_json=False,
            streaming=False,
            tool_calling=False,
            usage_reporting=False,
            context_window=None,
        )

    def health_check(self, *, probe: bool = False) -> HealthStatus:
        getter = getattr(self.inner, "health_check", None)
        if callable(getter):
            try:
                return getter(probe=probe)
            except Exception:  # noqa: BLE001 - health passthrough reports failure safely
                return HealthStatus(
                    ok=False,
                    provider=self.get_model_info().provider,
                    model=self.model,
                    detail="probe failed" if probe else "health check failed",
                    probed=probe,
                )
        info = self.get_model_info()
        if probe:
            return HealthStatus(
                ok=False,
                provider=info.provider,
                model=self.model,
                detail="probe not supported by inner client",
                probed=True,
            )
        return HealthStatus(
            ok=bool(self.model),
            provider=info.provider,
            model=self.model,
            detail="configured (not probed)",
            probed=False,
        )


def ensure_budgeted_client(
    client: LLMClient | None,
    state: dict[str, Any],
    config: ResearchConfig,
    logger: Any = None,
) -> BudgetedClient:
    if isinstance(client, BudgetedClient):
        return client
    if client is None:
        client = create_llm_client(config, logger=logger)
    return BudgetedClient(client, state, config)


def _check_budget(state: dict[str, Any], config: ResearchConfig) -> str:
    budget = state.setdefault("budget", {})
    if budget.get("exhausted_reason"):
        return str(budget["exhausted_reason"])
    started = float(budget.get("started_at") or time.time())
    wall_limit = int(budget.get("max_wall_seconds") or config.max_wall_seconds)
    if wall_limit > 0 and time.time() - started > wall_limit:
        budget["exhausted_reason"] = f"wall-clock limit exceeded ({wall_limit}s)"
    return str(budget.get("exhausted_reason") or "")


def _domain_matches(domain: str, pattern: str) -> bool:
    pattern = str(pattern or "").strip().lower().removeprefix("www.")
    domain = str(domain or "").strip().lower().removeprefix("www.")
    if not pattern:
        return False
    return domain == pattern or domain.endswith("." + pattern)


def _domain_allowed(url: str, allow: list[str], deny: list[str]) -> bool:
    domain = domain_of(url)
    if deny and any(_domain_matches(domain, item) for item in deny):
        return False
    return not (allow and not any(_domain_matches(domain, item) for item in allow))


def _date_range_bounds(date_range: Any) -> tuple[str, str]:
    if isinstance(date_range, dict):
        start = str(date_range.get("from") or date_range.get("start") or "").strip()
        end = str(date_range.get("to") or date_range.get("end") or "").strip()
    elif isinstance(date_range, str) and date_range.strip():
        parts = [part.strip() for part in date_range.replace("..", "-").split("-") if part.strip()]
        start = parts[0] if parts else ""
        end = parts[-1] if len(parts) > 1 else ""
    else:
        start, end = "", ""
    return start, end


def _academic_records(
    topic: str,
    queries: list[str],
    state: dict[str, Any],
    config: ResearchConfig,
    logger: Any = None,
) -> list[dict[str, Any]]:
    source_types = [str(item).lower() for item in (state.get("source_types") or config.source_types)]
    if "academic" not in source_types:
        return []
    date_from, date_to = _date_range_bounds(state.get("date_range"))
    cache = ResearchCache(config.resolved_cache_dir(), config.cache_ttl_hours)
    records = search_academic_sources(
        topic,
        queries,
        max_results=config.max_academic_results,
        concurrency=config.academic_concurrency,
        date_from=date_from,
        date_to=date_to,
        citation_expansion_k=config.citation_expansion_k,
        cache=cache,
        logger=logger,
    )
    allow = [str(item) for item in (state.get("domains_allow") or [])]
    deny = [str(item) for item in (state.get("domains_deny") or [])]
    kept: list[dict[str, Any]] = []
    for record in records:
        url = str(record.get("url") or (f"https://doi.org/{record['doi']}" if record.get("doi") else record.get("pdf_url") or ""))
        if not _domain_allowed(url, allow, deny):
            continue
        kept.append(record)
    if kept and logger:
        logger.info(f"Academic sources found: {len(kept)} candidate(s)")
    return kept


def _academic_candidates(
    topic: str,
    queries: list[str],
    state: dict[str, Any],
    config: ResearchConfig,
    logger: Any = None,
) -> list[dict[str, Any]]:
    return [
        academic_record_to_candidate(record)
        for record in _academic_records(topic, queries, state, config, logger=logger)
    ]


def start_research(
    client: Any,
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    state = normalize_state(state, cfg)
    if not str(state.get("run_id") or "").strip():
        state["run_id"] = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    ai = ensure_budgeted_client(client, state, cfg)
    topic = str(state.get("topic") or "").strip()
    if not topic:
        raise ValueError("Research topic must not be empty")
    memory = None
    if not state.get("no_memory"):
        try:
            memory = ResearchMemory(cfg.resolved_memory_db())
            prior = memory.find_relevant(topic, limit=2)
            state["prior"] = _compact_prior(prior)
            state["memory_context"] = format_memory_context(prior) if prior else ""
            duplicate = memory.find_exact_topic(topic)
            if duplicate:
                state["duplicate_research_id"] = duplicate.get("id")
                if logger:
                    logger.warning(
                        f"Exact topic already researched in memory record #{duplicate.get('id')}; "
                        "continuing fresh because prior reports are not evidence"
                    )
            if prior and logger:
                logger.info(f"Recalled {len(prior)} relevant prior record(s) as context only")
        except Exception as exc:  # noqa: BLE001 - memory is optional
            if logger:
                logger.warning(f"Memory recall failed ({exc}); continuing without memory")
            state.setdefault("issues", []).append(f"memory recall failed: {exc}")
    state["plan"] = make_research_plan(
        ai,
        topic,
        logger=logger,
        max_queries=cfg.max_queries,
        prior=state.get("prior") or [],
        source_types=state.get("source_types") or list(cfg.source_types),
        date_range=state.get("date_range") or {},
        output_language=str(state.get("output_language") or cfg.output_language),
        audience=str(state.get("audience") or cfg.audience),
        domains_allow=[str(item) for item in (state.get("domains_allow") or [])],
        domains_deny=[str(item) for item in (state.get("domains_deny") or [])],
    )
    state["coverage_map"] = build_coverage_map(
        list(state["plan"].get("subquestions") or state["plan"].get("subtopics") or []),
        [],
    )
    state["pending_queries"] = filter_new_queries([], list(state["plan"].get("queries") or []))
    state["needs_more_research"] = bool(state["pending_queries"])
    if state.get("require_human_approval") and not state.get("approved"):
        now = datetime.now(UTC)
        state["paused"] = True
        state["approval_status"] = "pending"
        state["approval_requested_at"] = now.isoformat(timespec="seconds")
        state["approval_expires_at"] = (
            now + timedelta(hours=int(cfg.approval_ttl_hours))
        ).isoformat(timespec="seconds")
        state["approved"] = False
        if logger:
            logger.info(
                f"Run {state.get('run_id')} paused after planning for human approval "
                f"(expires {state['approval_expires_at']})"
            )
    if logger:
        logger.info(
            f"Planned {len(state['plan'].get('subtopics') or [])} subtopic(s), "
            f"{len(state['pending_queries'])} query(ies), source budget {cfg.source_budget(state['plan'])}"
        )
    return state

def _distinct_title_key(title: Any) -> str:
    """Only dedupe by title when it is specific enough to be a real headline."""
    key = " ".join(str(title or "").lower().split())
    if len(key) < 20 or len(key.split()) < 4:
        return ""
    return key


def _merge_candidates(existing: list[dict[str, Any]], incoming: list[dict[str, Any]], limit: int) -> int:
    seen = {canonical_url(str(item.get("url") or "")) for item in existing}
    seen_dois = {
        str((item.get("academic") or {}).get("doi") or item.get("doi") or "").lower()
        for item in existing
        if (item.get("academic") or {}).get("doi") or item.get("doi")
    }
    seen_titles = {
        " ".join(str(item.get("title") or "").lower().split())
        for item in existing
        if _distinct_title_key(item.get("title"))
    }
    added = 0
    for item in incoming:
        url = canonical_url(str(item.get("url") or ""))
        academic = item.get("academic") if isinstance(item.get("academic"), dict) else {}
        doi = str(academic.get("doi") or item.get("doi") or "").lower().strip()
        title_key = _distinct_title_key(item.get("title"))
        if not url or url in seen or (doi and doi in seen_dois) or (title_key and title_key in seen_titles):
            continue
        seen.add(url)
        if doi:
            seen_dois.add(doi)
        if title_key:
            seen_titles.add(title_key)
        existing.append(item)
        added += 1
        if len(existing) >= limit:
            break
    return added

def _record_search_history(
    state: dict[str, Any],
    queries: list[str],
    candidates: list[dict[str, Any]],
    iteration: int,
) -> None:
    for query in queries:
        matching = [item for item in candidates if str(item.get("query") or "") == query]
        engines = sorted({str(item.get("engine") or "") for item in matching if item.get("engine")})
        state["search_history"].append(
            {
                "iteration": iteration,
                "query": query,
                "engine": ", ".join(engines),
                "result_count": len(matching),
                "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )

def _cached_search(
    browser: Any,
    queries: list[str],
    config: ResearchConfig,
    cache: ResearchCache,
    logger: Any = None,
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for query in queries:
        cached = cache.get("search", query)
        if isinstance(cached, list):
            rows = cached
            if logger:
                logger.info(f"Search cache hit for: {query} ({len(rows)} result(s))")
        else:
            try:
                rows = search_web(browser, [query], logger=logger, limit=config.max_candidates)
            except Exception as exc:  # noqa: BLE001 - one failed query should not kill cached/other queries
                if logger:
                    logger.warning(f"Search failed for {query!r}: {str(exc)[:200]}")
                continue
            cache.set("search", query, rows)
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = canonical_url(str(row.get("url") or ""))
            if not url or url in seen:
                continue
            seen.add(url)
            merged.append(row)
            if len(merged) >= config.max_candidates:
                return merged
    if not merged:
        raise RuntimeError("Web search failed: no usable candidates were returned by any engine.")
    return merged


def _cached_fetch(
    browser: Any,
    selected: list[dict[str, Any]],
    desired_pages: int,
    cache: ResearchCache,
    logger: Any = None,
) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    to_fetch: list[dict[str, Any]] = []
    for candidate in selected:
        if len(pages) >= desired_pages:
            break
        url = canonical_url(str(candidate.get("url") or ""))
        cached = cache.get("page", url)
        if isinstance(cached, dict) and isinstance(cached.get("text"), str) and cached.get("text"):
            pages.append(cached)
            if logger:
                logger.info(f"Page cache hit: {cached.get('url') or url}")
        else:
            to_fetch.append(candidate)
    remaining = max(0, desired_pages - len(pages))
    if to_fetch and remaining > 0:
        fetched = fetch_pages(browser, to_fetch, logger=logger, max_pages=remaining)
        for page in fetched:
            url = canonical_url(str(page.get("url") or ""))
            if url:
                cache.set("page", url, page)
            pages.append(page)
    if not pages:
        raise RuntimeError("No webpage content could be extracted from the candidate URLs.")
    return pages


def run_research_step(
    client: Any,
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
    browser_factory: Any = None,
) -> dict[str, Any]:
    """Run one search/select/extract/evidence/critic iteration."""
    cfg = config or ResearchConfig.from_env()
    state = normalize_state(state, cfg)
    topic = str(state.get("topic") or "").strip()
    if not topic:
        raise ValueError("Research topic must not be empty")
    max_iterations = int(state.get("max_iterations") or cfg.max_iterations)
    if int(state.get("iteration") or 0) >= max_iterations:
        state["needs_more_research"] = False
        state["pending_queries"] = []
        record_iteration(state, decision="stop", reason="iteration cap reached before search", gaps=state.get("gaps") or [])
        return state
    exhausted = _check_budget(state, cfg)
    if exhausted:
        state["needs_more_research"] = False
        state["pending_queries"] = []
        record_iteration(state, decision="stop", reason=f"budget exhausted: {exhausted}", gaps=state.get("gaps") or [])
        return state

    queries = filter_new_queries(
        state.get("search_history") or [],
        [str(q) for q in (state.get("pending_queries") or [])],
    )
    if not queries:
        state["needs_more_research"] = False
        state["pending_queries"] = []
        record_iteration(state, decision="stop", reason="no new non-repeated search queries", gaps=state.get("gaps") or [])
        return state

    iteration_no = int(state.get("iteration") or 0) + 1
    plan = state.get("plan") or {}
    source_target = cfg.source_budget(plan)
    old_page_count = len(state.get("pages") or [])
    remaining_source_budget = max(0, cfg.max_sources - old_page_count)
    if remaining_source_budget <= 0:
        state["needs_more_research"] = False
        state["pending_queries"] = []
        record_iteration(state, decision="stop", reason="source budget cap reached", gaps=state.get("gaps") or [], source_count=old_page_count)
        return state
    desired_pages = min(remaining_source_budget, source_target if old_page_count == 0 else max(1, min(2, source_target)))
    source_types = [str(item).lower() for item in (state.get("source_types") or cfg.source_types)]
    use_web = (not source_types) or ("web" in source_types)
    use_academic = "academic" in source_types
    if logger:
        logger.step(f"Research iteration {iteration_no}: search {len(queries)} query(ies)")
        logger.info("Queries: " + " | ".join(queries))

    browser_ctx = (browser_factory or BrowserSession)(logger=logger)
    cache = ResearchCache(cfg.resolved_cache_dir(), cfg.cache_ttl_hours)
    fresh_candidates: list[dict[str, Any]] = []
    academic_records: list[dict[str, Any]] = []
    with browser_ctx as browser:
        if use_web:
            try:
                fresh_candidates = _cached_search(browser, queries, cfg, cache, logger=logger)
            except Exception as exc:
                if not use_academic:
                    raise
                if logger:
                    logger.warning(f"Web search failed ({exc}); relying on academic sources")
        if use_academic:
            try:
                academic_records = _academic_records(topic, queries, state, cfg, logger=logger)
            except Exception as exc:
                if not fresh_candidates:
                    raise
                if logger:
                    logger.warning(f"Academic search failed ({exc}); continuing with web sources")
        if not fresh_candidates and not academic_records:
            raise RuntimeError("No usable search candidates were returned by the configured source types.")
        _record_search_history(state, queries, fresh_candidates, iteration_no)
        _merge_candidates(state["candidates"], fresh_candidates, cfg.max_candidates)
        academic_candidates = [
            academic_record_to_candidate(record) for record in academic_records
        ]
        if academic_candidates:
            _merge_candidates(state["candidates"], academic_candidates, cfg.max_candidates)
            records_log = state.setdefault("academic_records", [])
            existing_dois = {
                str(record.get("doi") or "").lower().strip()
                for record in records_log
                if isinstance(record, dict)
            }
            for record in academic_records:
                doi = str(record.get("doi") or "").lower().strip()
                if doi and doi in existing_dois:
                    continue
                if doi:
                    existing_dois.add(doi)
                records_log.append(record)

        selected_urls = {canonical_url(str(page.get("url") or "")) for page in state.get("pages") or []}
        web_candidates = [
            item for item in (state.get("candidates") or [])
            if str(item.get("source_type") or "") != "academic"
        ]
        selected = select_new_candidates(
            topic,
            web_candidates,
            selected_urls=selected_urls,
            limit=desired_pages,
        )
        fetched: list[dict[str, Any]] = []
        if selected:
            if logger:
                logger.info("Selected candidates: " + " | ".join(str(item.get("url") or "") for item in selected))
            fetched = _cached_fetch(browser, selected, desired_pages, cache, logger=logger)
        # Academic records provide abstract-based pages without needing to bypass paywalls.
        fetched_urls = {canonical_url(str(item.get("url") or "")) for item in fetched}
        fetched_dois = {
            str(item.get("doi") or (item.get("academic") or {}).get("doi") or "").lower().strip()
            for item in fetched
        }
        selected_keys = {canonical_url(str(item.get("url") or "")) for item in selected}
        for record in academic_records:
            if len(fetched) >= desired_pages:
                break
            page = academic_record_to_page(record)
            url = canonical_url(str(page.get("url") or ""))
            doi = str(page.get("doi") or "").lower().strip()
            if (url and (url in fetched_urls or url in selected_keys)) or (doi and doi in fetched_dois):
                continue
            fetched.append(page)
            if url:
                fetched_urls.add(url)
            if doi:
                fetched_dois.add(doi)
        if not fetched:
            state["needs_more_research"] = False
            state["pending_queries"] = []
            record_iteration(
                state,
                decision="stop",
                reason="no new candidate sources available",
                gaps=state.get("gaps") or [],
                queries=queries,
                source_count=old_page_count,
                claim_count=len(state.get("evidence") or []),
            )
            return state

    existing_urls = {canonical_url(str(page.get("url") or "")) for page in state.get("pages") or []}
    existing_signatures = {str(page.get("content_signature") or content_signature(str(page.get("text") or ""))) for page in state.get("pages") or []}
    existing_vectors = [
        embed_text(str(page.get("text") or "")[:2000]) for page in (state.get("pages") or [])
    ]
    new_pages: list[dict[str, Any]] = []
    for page in fetched:
        evaluated = evaluate_source(page, topic)
        url = str(evaluated.get("canonical_url") or canonical_url(str(evaluated.get("url") or "")))
        signature = str(evaluated.get("content_signature") or content_signature(str(evaluated.get("text") or "")))
        if url in existing_urls or signature in existing_signatures:
            if logger:
                logger.warning(f"Skipped duplicate or syndicated page: {evaluated.get('url')}")
            continue
        vector = embed_text(str(evaluated.get("text") or "")[:2000])
        if existing_vectors and any(cosine_similarity(vector, prior) >= 0.98 for prior in existing_vectors):
            if logger:
                logger.warning(f"Skipped near-duplicate page: {evaluated.get('url')}")
            continue
        existing_urls.add(url)
        existing_signatures.add(signature)
        existing_vectors.append(vector)
        evaluated["source_index"] = old_page_count + len(new_pages) + 1
        new_pages.append(evaluated)
    if not new_pages:
        state["needs_more_research"] = False
        state["pending_queries"] = []
        record_iteration(
            state,
            decision="stop",
            reason="no new unique pages after duplicate/syndication filtering",
            gaps=state.get("gaps") or [],
            queries=queries,
            source_count=old_page_count,
            claim_count=len(state.get("evidence") or []),
        )
        return state

    state["selected"].extend(selected)
    new_evidence = extract_evidence(
        client,
        topic,
        new_pages,
        start_index=old_page_count,
        max_per_page=cfg.max_evidence_per_page,
        max_items=cfg.max_claims,
        logger=logger,
    )
    state["pages"].extend(new_pages)
    existing_evidence_keys = {
        f"{item.get('source_index')}|{item.get('claim')}|{item.get('passage')}"
        for item in state.get("evidence") or []
    }
    added_evidence = 0
    for item in new_evidence:
        key = f"{item.get('source_index')}|{item.get('claim')}|{item.get('passage')}"
        if key not in existing_evidence_keys:
            state["evidence"].append(item)
            existing_evidence_keys.add(key)
            added_evidence += 1
    state["claims"] = claims_from_evidence(state.get("evidence") or [], max_claims=cfg.max_claims)
    state["iteration"] = iteration_no
    state["coverage_map"] = build_coverage_map(
        list((state.get("plan") or {}).get("subquestions") or (state.get("plan") or {}).get("subtopics") or []),
        state.get("evidence") or [],
    )
    state.setdefault("new_unique_history", []).append(
        {
            "iteration": iteration_no,
            "new_sources": len(new_pages),
            "new_claims": added_evidence,
        }
    )
    low_yield = (
        len(new_pages) < int(cfg.min_new_sources)
        or added_evidence < int(cfg.min_new_claims)
    )
    if low_yield:
        state["diminishing_streak"] = int(state.get("diminishing_streak") or 0) + 1
    else:
        state["diminishing_streak"] = 0
    diminishing_stop = int(state["diminishing_streak"]) >= max(1, int(cfg.diminishing_rounds))
    if logger:
        logger.info(
            f"After iteration {iteration_no}: {len(state['pages'])} source(s), "
            f"{len(state['evidence'])} evidence item(s), {len(state['claims'])} candidate claim(s)"
        )
        if diminishing_stop:
            logger.info(
                f"Stopping early: {state['diminishing_streak']} consecutive low-yield iteration(s) "
                f"(threshold {cfg.diminishing_rounds})"
            )

    critique = critique_research(
        client,
        topic,
        state.get("evidence") or [],
        state.get("pages") or [],
        iteration=iteration_no,
        max_iterations=max_iterations,
        history=state.get("search_history") or [],
        needs_current=bool(plan.get("needs_current_information")),
        logger=logger,
    )
    state["critique"] = critique
    state["gaps"] = list(critique.get("gaps") or [])
    state["needs_more_research"] = bool(critique.get("needs_more_research"))
    pending = list(critique.get("additional_queries") or [])
    if state["needs_more_research"] and not pending and state["gaps"]:
        pending = plan_additional_queries(
            client,
            topic,
            state["gaps"],
            state.get("search_history") or [],
            logger=logger,
            max_queries=min(3, cfg.max_queries),
        )
        state["needs_more_research"] = bool(pending)
    reason = str(critique.get("reason") or critique.get("stop_reason") or "")
    if diminishing_stop:
        state["needs_more_research"] = False
        reason = (
            f"diminishing returns: {state['diminishing_streak']} consecutive low-yield "
            f"iteration(s) (threshold {cfg.diminishing_rounds})"
        )
    state["pending_queries"] = pending if state["needs_more_research"] else []
    record_iteration(
        state,
        decision="continue" if state["needs_more_research"] else "stop",
        reason=reason,
        gaps=state.get("gaps") or [],
        queries=state.get("pending_queries") or [],
        source_count=len(state["pages"]),
        claim_count=len(state["claims"]),
    )
    return state

def verify_state(
    client: Any,
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    state = normalize_state(state, cfg)
    topic = str(state.get("topic") or "").strip()
    pages = list(state.get("pages") or [])
    claims = claims_from_evidence(state.get("evidence") or [], max_claims=cfg.max_claims)
    if state.get("no_verify"):
        state["verification"] = []
        state.setdefault("issues", []).append("verification disabled by no_verify flag")
        return state
    if not claims or not pages:
        state["verification"] = []
        state.setdefault("issues", []).append("no claims/pages available for verification")
        return state
    # Import here to keep the public call above easy to monkeypatch in tests.
    from claim_verification import verify_claims

    results = verify_claims(
        client,
        topic,
        claims,
        pages,
        needs_current=bool((state.get("plan") or {}).get("needs_current_information")),
        require_corroboration=cfg.require_corroboration,
        outdated_after_days=cfg.outdated_after_days,
        max_claims=cfg.max_claims,
        logger=logger,
    )
    state["verification"] = results
    state["issues"] = list(dict.fromkeys([*(state.get("issues") or []), *validate_claim_results(results, pages)]))
    if logger:
        logger.info(verification_summary_line(results))
    return state

def critique_state(
    client: Any,
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    state = normalize_state(state, cfg)
    state["final_critique"] = final_critique(
        client,
        str(state.get("topic") or ""),
        list(state.get("verification") or []),
        list(state.get("pages") or []),
        logger=logger,
    )
    return state


def adversarial_critique_state(
    client: Any,
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
    browser_factory: Any = None,
) -> dict[str, Any]:
    """Run adversarial critique rounds that can trigger follow-up research."""
    cfg = config or ResearchConfig.from_env()
    state = normalize_state(state, cfg)
    topic = str(state.get("topic") or "").strip()
    max_rounds = max(
        0,
        min(
            5,
            int(state.get("max_critique_rounds") if state.get("max_critique_rounds") is not None else cfg.max_critique_rounds),
        ),
    )
    max_iterations = int(state.get("max_iterations") or cfg.max_iterations)
    rounds_log: list[dict[str, Any]] = []
    last_result: dict[str, Any] = {}
    for round_no in range(1, max_rounds + 1):
        result = adversarial_critique(
            client,
            topic,
            list(state.get("verification") or []),
            list(state.get("pages") or []),
            critique_round=round_no - 1,
            max_critique_rounds=max_rounds,
            history=state.get("search_history") or [],
            coverage_map=state.get("coverage_map") or {},
            logger=logger,
        )
        last_result = result
        state["critique_round"] = round_no - 1
        rounds_log.append(result)
        if not result.get("needs_more_research"):
            break
        queries = filter_new_queries(
            state.get("search_history") or [],
            list(result.get("additional_queries") or []),
        )
        exhausted = _check_budget(state, cfg)
        if not queries:
            result["needs_more_research"] = False
            result["stop_reason"] = "no_new_queries"
            break
        if int(state.get("iteration") or 0) >= max_iterations:
            result["needs_more_research"] = False
            result["stop_reason"] = "iteration_cap"
            break
        if exhausted:
            result["needs_more_research"] = False
            result["stop_reason"] = f"budget_exhausted: {exhausted}"
            break
        if logger:
            logger.step(
                f"Adversarial critique round {round_no}: follow-up research "
                f"({len(queries)} query(ies))"
            )
        state["pending_queries"] = queries
        state["needs_more_research"] = True
        try:
            state = run_research_step(
                client, state, cfg, logger=logger, browser_factory=browser_factory
            )
            state = verify_state(client, state, cfg, logger=logger)
        except Exception as exc:  # noqa: BLE001 - keep existing verified findings
            result["needs_more_research"] = False
            result["stop_reason"] = f"follow_up_failed: {type(exc).__name__}"
            result["follow_up_error"] = str(exc)[:300]
            state.setdefault("issues", []).append(f"adversarial follow-up research failed: {exc}")
            if logger:
                logger.warning(
                    f"Adversarial follow-up research failed ({exc}); continuing with existing evidence"
                )
            break
    state["needs_more_research"] = False
    state["adversarial_critique"] = last_result
    state["critique_rounds_log"] = rounds_log
    state["final_critique"] = final_critique(
        client,
        topic,
        list(state.get("verification") or []),
        list(state.get("pages") or []),
        logger=logger,
    )
    state["critique"] = last_result if last_result else (state.get("critique") or {})
    state["gaps"] = list(last_result.get("critical_gaps") or state.get("gaps") or [])
    weak = weakest_claims(list(state.get("verification") or []), limit=5)
    state["weakest_claims"] = weak
    state["verification_counts"] = verification_counts(list(state.get("verification") or []))
    if logger:
        logger.info(
            f"Critique complete: rounds={len(rounds_log)}, "
            f"severity={last_result.get('severity', 'unknown')}, weakest={len(weak)}"
        )
    return state

def report_state(
    client: Any,
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    state = normalize_state(state, cfg)
    markdown, issues = write_professional_report(client, state, config=cfg, logger=logger)
    state["report"] = markdown
    state["report_issues"] = issues
    state["issues"] = list(dict.fromkeys([*(state.get("issues") or []), *issues]))
    return state

def save_state(
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    state = normalize_state(state, cfg)
    topic = str(state.get("topic") or "").strip()
    markdown = str(state.get("report") or "").strip()
    if not markdown:
        raise ValueError("state.report must be non-empty before saving")
    if not str(state.get("run_id") or "").strip():
        state["run_id"] = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    run_id = str(state["run_id"])
    out_dir = cfg.resolved_reports_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / f"{slugify(topic)}-advanced-{run_id}.md"
    report_path.write_text(markdown.rstrip() + "\n", encoding="utf-8")
    state["report_path"] = str(report_path)
    try:
        state["exports"] = export_all(state, out_dir, stem=report_path.stem)
    except Exception as exc:  # noqa: BLE001 - markdown report still saved
        state.setdefault("issues", []).append(f"export failed: {exc}")
        if logger:
            logger.warning(f"Export failed ({exc}); markdown report is still available")
    if logger:
        logger.info(f"Report saved: {report_path}")
    if state.get("no_memory"):
        return state
    try:
        memory = ResearchMemory(cfg.resolved_memory_db())
        memory_id = memory.save_run(
            topic,
            markdown,
            sources=list(state.get("pages") or []),
            model=cfg.model,
            plan=state.get("plan") or {},
            search_history=list(state.get("search_history") or []),
            evidence=list(state.get("evidence") or []),
            claims=list(state.get("verification") or []),
            iterations=list(state.get("iteration_log") or []),
            run_id=run_id,
        )
        state["memory_id"] = memory_id
        state["memory_count"] = memory.count()
        if logger:
            logger.info(f"Saved to SQLite memory: record #{memory_id} ({state['memory_count']} total)")
    except Exception as exc:  # noqa: BLE001 - report file is already saved
        state.setdefault("issues", []).append(f"memory save failed: {exc}")
        if logger:
            logger.warning(f"Could not save to memory ({exc}); report file is still available")
    return state

def followup_state(
    client: Any,
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    state = normalize_state(state, cfg)
    question = str(state.get("follow_up") or "").strip()
    if not question:
        state["follow_up_answer"] = ""
        return state
    topic = str(state.get("topic") or "").strip()
    report = str(state.get("report") or state.get("verified_report") or "").strip()
    if not report:
        raise ValueError("No report available for follow-up")
    follow_up_id = str(state.get("follow_up_id") or "").strip()
    if not follow_up_id:
        follow_up_id = "q-" + hashlib.sha256(question.encode("utf-8")).hexdigest()[:16]
    state["follow_up_id"] = follow_up_id
    memory_id = state.get("memory_id")
    memory: ResearchMemory | None = None
    if memory_id and not state.get("no_memory"):
        try:
            memory = ResearchMemory(cfg.resolved_memory_db())
            existing = memory.find_followup(int(memory_id), follow_up_id)
            if existing and str(existing.get("answer") or "").strip():
                state["follow_up_answer"] = str(existing["answer"])
                if logger:
                    logger.info(
                        f"Follow-up {follow_up_id} already stored for memory #{memory_id}; returning saved answer"
                    )
                return state
        except Exception as exc:  # noqa: BLE001 - continue with fresh answer
            state.setdefault("issues", []).append(f"follow-up lookup failed: {exc}")
            if logger:
                logger.warning(f"Could not look up existing follow-up ({exc})")
    answer = answer_follow_up(
        client,
        topic,
        report,
        question,
        pages=list(state.get("pages") or []),
        memory_context=str(state.get("memory_context") or "") or None,
        logger=logger,
    )
    state["follow_up_answer"] = answer
    if memory_id and not state.get("no_memory"):
        try:
            memory = memory or ResearchMemory(cfg.resolved_memory_db())
            memory.record_followup(
                int(memory_id), question, answer, topic, follow_up_id=follow_up_id
            )
        except Exception as exc:  # noqa: BLE001 - follow-up answer already produced
            state.setdefault("issues", []).append(f"follow-up memory save failed: {exc}")
            if logger:
                logger.warning(f"Could not persist follow-up ({exc})")
    return state

def _mark_run_failed(store: Any, run_id: str, log: Any) -> None:
    if store is None:
        return
    try:
        store.update_status(run_id, "failed")
    except Exception as exc:  # noqa: BLE001 - trace failure must not mask the original error
        log.warning(f"Failed to mark run {run_id} as failed ({exc})")


def _execute_planned_pipeline(
    state: dict[str, Any],
    cfg: ResearchConfig,
    log: Any,
    ai: Any,
    store: Any,
    browser_factory: Any = None,
    *,
    plan_step: Any = None,
) -> dict[str, Any]:
    run_id = state["run_id"]

    def _run_step(name: str, function: Any) -> dict[str, Any]:
        started = time.monotonic()
        before_tokens = int((state.get("budget") or {}).get("tokens_used") or 0)
        try:
            result = function()
        except Exception as exc:
            if store is not None:
                try:
                    store.log_step(
                        run_id,
                        name,
                        status="error",
                        duration_ms=int((time.monotonic() - started) * 1000),
                        detail={"error": str(exc)[:500]},
                    )
                    store.update_status(run_id, "failed")
                except Exception as trace_exc:  # noqa: BLE001 - best-effort trace
                    log.warning(f"Failed to record error trace for {name} ({trace_exc})")
            raise
        if store is not None:
            try:
                budget = result.get("budget") or {}
                store.log_step(
                    run_id,
                    name,
                    status="ok",
                    duration_ms=int((time.monotonic() - started) * 1000),
                    tokens_estimate=max(0, int(budget.get("tokens_used") or 0) - before_tokens),
                    cost_usd=float(budget.get("cost_usd") or 0.0),
                    detail={
                        "iteration": result.get("iteration", 0),
                        "sources": len(result.get("pages") or []),
                        "claims": len(result.get("verification") or []),
                    },
                )
                store.save_run(
                    run_id,
                    result,
                    status="running",
                    summary={
                        "topic": result.get("topic", ""),
                        "iteration": result.get("iteration", 0),
                        "sources": len(result.get("pages") or []),
                        "report_chars": len(result.get("report") or ""),
                    },
                )
            except Exception as exc:  # noqa: BLE001 - trace failures must not abort research
                log.warning(f"Run trace failed for {name} ({exc})")
        return result

    if plan_step is not None:
        log.step("Recalling prior research and planning")
        state = _run_step("plan", lambda: plan_step(state))
    while int(state.get("iteration") or 0) < int(state.get("max_iterations") or cfg.max_iterations):
        if _check_budget(state, cfg):
            log.warning(f"Budget stopped research loop: {state['budget'].get('exhausted_reason')}")
            break
        if not state.get("needs_more_research") and state.get("pages"):
            break
        if not state.get("pending_queries") and state.get("pages"):
            break
        state = _run_step(
            f"research_iteration_{int(state.get('iteration') or 0) + 1}",
            lambda current=state: run_research_step(
                ai, current, cfg, logger=log, browser_factory=browser_factory
            ),
        )
        if not state.get("needs_more_research") and state.get("pages"):
            break
    if not state.get("pages"):
        raise RuntimeError("No webpage content could be extracted; cannot continue")
    if not state.get("verification"):
        log.step("Verifying claims and checking conflicts/recency")
        state = _run_step("verify", lambda: verify_state(ai, state, cfg, logger=log))
    if not (state.get("critique_rounds_log") or state.get("final_critique")):
        log.step("Running adversarial critique")
        state = _run_step(
            "critique",
            lambda: adversarial_critique_state(
                ai, state, cfg, logger=log, browser_factory=browser_factory
            ),
        )
    if not str(state.get("report") or "").strip():
        log.step("Writing claim-level research report")
        state = _run_step("report", lambda: report_state(ai, state, cfg, logger=log))
    if not state.get("report_path"):
        log.step("Saving report and memory")
        state = _run_step("save", lambda: save_state(state, cfg, logger=log))
    if str(state.get("follow_up") or "").strip() and not state.get("follow_up_answer"):
        log.step("Answering follow-up from the report and sources")
        state = _run_step("followup", lambda: followup_state(ai, state, cfg, logger=log))
    counts = verification_counts(list(state.get("verification") or []))
    state["verification_counts"] = counts
    if store is not None:
        try:
            store.save_run(
                run_id,
                state,
                status="completed",
                summary={
                    "topic": state.get("topic", ""),
                    "iteration": state.get("iteration", 0),
                    "sources": len(state.get("pages") or []),
                    "report_chars": len(state.get("report") or ""),
                    "memory_id": state.get("memory_id"),
                    "verification_counts": counts,
                    "run_id": run_id,
                    "report_path": state.get("report_path", ""),
                    "exports": state.get("exports") or {},
                },
            )
        except Exception as exc:  # noqa: BLE001
            log.warning(f"Run completion trace failed ({exc})")
    return state


def run_advanced_research(
    topic: str,
    *,
    follow_up: str = "",
    config: ResearchConfig | None = None,
    no_memory: bool = False,
    no_verify: bool = False,
    max_iterations: int | None = None,
    logger: Any = None,
    client: Any = None,
    browser_factory: Any = None,
) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    log = logger or ResearchLogger()
    state = new_state(topic, follow_up, cfg)
    state["no_memory"] = no_memory
    state["no_verify"] = no_verify
    if max_iterations is not None:
        state["max_iterations"] = max(1, min(5, int(max_iterations)))
    state["run_id"] = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    run_id = state["run_id"]
    ai = ensure_budgeted_client(client, state, cfg, logger=log)
    store: Any = None
    try:
        from run_store import RunStore

        store = RunStore(cfg.resolved_run_db())
        store.save_run(run_id, state, status="running", summary={"topic": topic})
    except Exception as exc:  # noqa: BLE001 - observability must not block research
        log.warning(f"Run store unavailable ({exc}); continuing without step trace")
        store = None
    try:
        return _execute_planned_pipeline(
            state,
            cfg,
            log,
            ai,
            store,
            browser_factory=browser_factory,
            plan_step=lambda current: start_research(ai, current, cfg, logger=log),
        )
    except Exception:
        _mark_run_failed(store, run_id, log)
        raise


def resume_research(
    client: Any,
    state: dict[str, Any],
    config: ResearchConfig | None = None,
    logger: Any = None,
    browser_factory: Any = None,
) -> dict[str, Any]:
    """Resume a persisted run from its stored state (no re-planning)."""
    cfg = config or ResearchConfig.from_env()
    log = logger or ResearchLogger()
    state = normalize_state(state, cfg)
    if not str(state.get("topic") or "").strip():
        raise ValueError("cannot resume: state.topic is empty")
    run_id = str(state.get("run_id") or "").strip()
    if not run_id:
        raise ValueError("cannot resume: state.run_id is required")
    if state.get("require_human_approval") and not state.get("approved"):
        raise ValueError("cannot resume: human approval has not been granted")
    if state.get("rejected"):
        raise ValueError("cannot resume: run was rejected")
    if str(state.get("approval_status") or "") == "expired":
        raise ValueError("cannot resume: approval request expired")
    state["paused"] = False
    ai = ensure_budgeted_client(client, state, cfg, logger=log)
    store: Any = None
    try:
        from run_store import RunStore

        store = RunStore(cfg.resolved_run_db())
        record = store.get_run(run_id)
        if record is not None:
            if record["status"] == "completed" and str(record["state"].get("report") or "").strip():
                log.info(f"Run {run_id} already completed; returning stored state")
                return record["state"]
            if record["status"] in {"rejected", "expired"}:
                raise ValueError(f"cannot resume: run status is {record['status']}")
            existing_summary = record.get("summary") or {"topic": state.get("topic", "")}
        else:
            existing_summary = {"topic": state.get("topic", "")}
        store.save_run(run_id, state, status="running", summary=existing_summary)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - observability must not block resume
        log.warning(f"Run store unavailable ({exc}); continuing without step trace")
        store = None
    try:
        return _execute_planned_pipeline(
            state,
            cfg,
            log,
            ai,
            store,
            browser_factory=browser_factory,
        )
    except Exception:
        _mark_run_failed(store, run_id, log)
        raise
