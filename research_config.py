#!/usr/bin/env python3
"""Configuration for the autonomous research engine.

Only the existing free 9Router model is used by default.  Every operational
limit is configurable so the same code can run on a small laptop or a larger
machine without changing the algorithm.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

FREE_MODEL = "oc/deepseek-v4.1-flash-free"
DEFAULT_ROUTER_URL = "http://127.0.0.1:20128/v1"
DEPTH_PRESETS: dict[str, dict[str, Any]] = {
    "quick": {
        "max_iterations": 1,
        "max_sources": 2,
        "min_sources": 1,
        "max_claims": 8,
        "max_critique_rounds": 1,
        "max_total_tokens": 45000,
        "max_wall_seconds": 240,
    },
    "standard": {
        "max_iterations": 3,
        "max_sources": 4,
        "min_sources": 2,
        "max_claims": 18,
        "max_critique_rounds": 2,
        "max_total_tokens": 120000,
        "max_wall_seconds": 900,
    },
    "deep": {
        "max_iterations": 5,
        "max_sources": 6,
        "min_sources": 3,
        "max_claims": 30,
        "max_critique_rounds": 3,
        "max_total_tokens": 240000,
        "max_wall_seconds": 1800,
    },
}


def _float_env(environ: dict[str, str], name: str, default: float, low: float, high: float) -> float:
    raw = environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = float(str(raw).strip())
    except ValueError:
        return default
    return max(low, min(high, value))


def _list_env(environ: dict[str, str], name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    values = tuple(
        item.strip().lower()
        for item in str(raw).split(",")
        if item.strip()
    )
    return values or default

def _int_env(environ: dict[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        return default
    return max(low, min(high, value))

def _bool_env(environ: dict[str, str], name: str, default: bool) -> bool:
    raw = environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _task_models_env(environ: dict[str, str], name: str = "RESEARCH_TASK_MODELS") -> tuple[tuple[str, str], ...]:
    raw = environ.get(name) or ""
    pairs: list[tuple[str, str]] = []
    for part in str(raw).split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        if key and value:
            pairs.append((key, value))
    return tuple(pairs)

@dataclass(frozen=True, slots=True)
class ResearchConfig:
    """Runtime limits and paths for one research run."""

    model: str = FREE_MODEL
    router_url: str = DEFAULT_ROUTER_URL
    provider: str = "9router"
    llm_base_url: str | None = None
    llm_timeout_seconds: int = 180
    llm_max_retries: int = 3
    execution_mode: str = "engine"
    task_models: tuple[tuple[str, str], ...] = ()
    llm_model: str | None = None
    llm_api_key_env: str | None = None
    ollama_base_url: str | None = None
    max_iterations: int = 3
    max_queries: int = 5
    max_candidates: int = 24
    min_sources: int = 2
    max_sources: int = 4
    max_evidence_per_page: int = 5
    max_claims: int = 18
    outdated_after_days: int = 730
    require_corroboration: bool = True
    cache_ttl_hours: int = 72
    memory_db: str | None = None
    reports_dir: str = "reports"
    cache_dir: str = ".cache/research"
    max_critique_rounds: int = 2
    max_total_tokens: int = 120000
    max_cost_usd: float = 0.0
    max_wall_seconds: int = 900
    min_new_sources: int = 1
    min_new_claims: int = 1
    diminishing_rounds: int = 2
    source_types: tuple[str, ...] = ("web",)
    academic_concurrency: int = 4
    max_academic_results: int = 8
    citation_expansion_k: int = 1
    output_language: str = "English"
    audience: str = "general"
    citation_style: str = "APA"
    cost_per_1k_tokens: float = 0.0
    run_db: str | None = None
    delivery_channels: tuple[str, ...] = ()
    approval_ttl_hours: int = 24

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> ResearchConfig:
        env = dict(os.environ if environ is None else environ)
        model = (env.get("RESEARCH_MODEL") or FREE_MODEL).strip() or FREE_MODEL
        router = (env.get("ROUTER_URL") or DEFAULT_ROUTER_URL).rstrip("/")
        provider = (env.get("RESEARCH_LLM_PROVIDER") or "9router").strip().lower() or "9router"
        llm_base_url = (env.get("RESEARCH_LLM_BASE_URL") or "").strip().rstrip("/") or None
        execution_mode = (env.get("RESEARCH_EXECUTION_MODE") or "engine").strip().lower()
        if execution_mode not in {"engine", "host", "hybrid"}:
            execution_mode = "engine"
        return cls(
            model=model,
            router_url=router,
            provider=provider,
            llm_base_url=llm_base_url,
            llm_timeout_seconds=_int_env(env, "RESEARCH_LLM_TIMEOUT_SECONDS", 180, 1, 3600),
            llm_max_retries=_int_env(env, "RESEARCH_LLM_MAX_RETRIES", 3, 0, 10),
            execution_mode=execution_mode,
            task_models=_task_models_env(env),
            llm_model=(env.get("RESEARCH_LLM_MODEL") or "").strip() or None,
            llm_api_key_env=(env.get("RESEARCH_LLM_API_KEY_ENV") or "").strip() or None,
            ollama_base_url=(env.get("OLLAMA_BASE_URL") or "").strip().rstrip("/") or None,
            max_iterations=_int_env(env, "RESEARCH_MAX_ITERATIONS", 3, 1, 5),
            max_queries=_int_env(env, "RESEARCH_MAX_QUERIES", 5, 1, 8),
            max_candidates=_int_env(env, "RESEARCH_MAX_CANDIDATES", 24, 4, 60),
            min_sources=_int_env(env, "RESEARCH_MIN_SOURCES", 2, 1, 8),
            max_sources=_int_env(env, "RESEARCH_MAX_SOURCES", 4, 1, 8),
            max_evidence_per_page=_int_env(env, "RESEARCH_MAX_EVIDENCE_PER_PAGE", 5, 1, 10),
            max_claims=_int_env(env, "RESEARCH_MAX_CLAIMS", 18, 1, 50),
            outdated_after_days=_int_env(env, "RESEARCH_OUTDATED_AFTER_DAYS", 730, 30, 3650),
            require_corroboration=_bool_env(env, "RESEARCH_REQUIRE_CORROBORATION", True),
            cache_ttl_hours=_int_env(env, "RESEARCH_CACHE_TTL_HOURS", 72, 1, 720),
            memory_db=(env.get("RESEARCH_MEMORY_DB") or None),
            reports_dir=env.get("RESEARCH_REPORTS_DIR", "reports"),
            cache_dir=env.get("RESEARCH_CACHE_DIR", ".cache/research"),
            max_critique_rounds=_int_env(env, "RESEARCH_MAX_CRITIQUE_ROUNDS", 2, 0, 5),
            max_total_tokens=_int_env(env, "RESEARCH_MAX_TOTAL_TOKENS", 120000, 1000, 2_000_000),
            max_cost_usd=_float_env(env, "RESEARCH_MAX_COST_USD", 0.0, 0.0, 1000.0),
            max_wall_seconds=_int_env(env, "RESEARCH_MAX_WALL_SECONDS", 900, 30, 7200),
            min_new_sources=_int_env(env, "RESEARCH_MIN_NEW_SOURCES", 1, 0, 10),
            min_new_claims=_int_env(env, "RESEARCH_MIN_NEW_CLAIMS", 1, 0, 20),
            diminishing_rounds=_int_env(env, "RESEARCH_DIMINISHING_ROUNDS", 2, 1, 5),
            source_types=_list_env(env, "RESEARCH_SOURCE_TYPES", ("web",)),
            academic_concurrency=_int_env(env, "RESEARCH_ACADEMIC_CONCURRENCY", 4, 1, 8),
            max_academic_results=_int_env(env, "RESEARCH_MAX_ACADEMIC_RESULTS", 8, 1, 20),
            citation_expansion_k=_int_env(env, "RESEARCH_CITATION_EXPANSION_K", 1, 0, 5),
            output_language=env.get("RESEARCH_OUTPUT_LANGUAGE", "English"),
            audience=env.get("RESEARCH_AUDIENCE", "general"),
            citation_style=env.get("RESEARCH_CITATION_STYLE", "APA"),
            cost_per_1k_tokens=_float_env(env, "RESEARCH_COST_PER_1K_TOKENS", 0.0, 0.0, 100.0),
            run_db=(env.get("RESEARCH_RUN_DB") or None),
            delivery_channels=_list_env(env, "RESEARCH_DELIVERY_CHANNELS", ()),
            approval_ttl_hours=_int_env(env, "RESEARCH_APPROVAL_TTL_HOURS", 24, 1, 168),
        )

    def with_depth(self, depth: str | None) -> ResearchConfig:
        key = (depth or "standard").strip().lower()
        preset = DEPTH_PRESETS.get(key)
        if not preset:
            return self
        return replace(self, **preset)

    def source_budget(self, plan: dict[str, Any] | None) -> int:
        """Adapt source count to research complexity within configured bounds."""
        plan = plan or {}
        subtopics = plan.get("subtopics") or []
        requirements = plan.get("evidence_requirements") or []
        complexity = len(subtopics) + len(requirements)
        if plan.get("needs_current_information"):
            complexity += 1
        budget = self.min_sources + max(0, complexity - 2) // 2
        return max(self.min_sources, min(self.max_sources, budget))

    def resolved_memory_db(self) -> Path:
        from memory import DEFAULT_DB

        return Path(self.memory_db or DEFAULT_DB).expanduser().resolve()

    def resolved_reports_dir(self) -> Path:
        return Path(self.reports_dir).expanduser().resolve()

    def resolved_cache_dir(self) -> Path:
        return Path(self.cache_dir).expanduser().resolve()

    def resolved_run_db(self) -> Path:
        from run_store import DEFAULT_RUN_DB

        return Path(self.run_db or DEFAULT_RUN_DB).expanduser().resolve()
