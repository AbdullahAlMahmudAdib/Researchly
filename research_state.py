#!/usr/bin/env python3
"""JSON-serialisable state for the lightweight autonomous research machine."""
from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from research_config import ResearchConfig


def _initial_budget(config: ResearchConfig) -> dict[str, Any]:
    return {
        "started_at": time.time(),
        "started_at_iso": datetime.now(UTC).isoformat(timespec="seconds"),
        "max_total_tokens": int(config.max_total_tokens),
        "max_cost_usd": float(config.max_cost_usd),
        "max_wall_seconds": int(config.max_wall_seconds),
        "tokens_used": 0,
        "cost_usd": 0.0,
        "exhausted_reason": "",
    }


def new_state(topic: str, follow_up: str = "", config: ResearchConfig | None = None) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    return {
        "topic": (topic or "").strip(),
        "follow_up": (follow_up or "").strip(),
        "follow_up_id": "",
        "run_id": "",
        "max_iterations": cfg.max_iterations,
        "iteration": 0,
        "plan": {},
        "prior": [],
        "memory_context": "",
        "search_history": [],
        "pending_queries": [],
        "candidates": [],
        "selected": [],
        "pages": [],
        "evidence": [],
        "claims": [],
        "verification": [],
        "critique": {},
        "final_critique": {},
        "gaps": [],
        "iteration_log": [],
        "needs_more_research": False,
        "report": "",
        "report_issues": [],
        "issues": [],
        "memory_id": None,
        "memory_count": None,
        "follow_up_answer": "",
        "followup_history": [],
        "step_ok": "",
        "source_types": list(cfg.source_types),
        "domains_allow": [],
        "domains_deny": [],
        "date_range": {},
        "output_language": cfg.output_language,
        "audience": cfg.audience,
        "citation_style": cfg.citation_style,
        "require_human_approval": False,
        "approved": True,
        "approval_status": "",
        "approval_requested_at": "",
        "approval_expires_at": "",
        "approved_at": "",
        "paused": False,
        "rejected": False,
        "edited_queries": [],
        "edited_subquestions": [],
        "depth": "standard",
        "critique_round": 0,
        "max_critique_rounds": cfg.max_critique_rounds,
        "budget": _initial_budget(cfg),
        "coverage_map": {},
        "diminishing_streak": 0,
        "new_unique_history": [],
        "exports": {},
        "delivery_channel": "none",
        "delivery_result": {},
        "auto_followup_research": True,
    }


def normalize_state(state: dict[str, Any], config: ResearchConfig | None = None) -> dict[str, Any]:
    cfg = config or ResearchConfig.from_env()
    base = new_state(str(state.get("topic") or ""), str(state.get("follow_up") or ""), cfg)
    for key, value in base.items():
        if key not in state or state[key] is None:
            state[key] = value
    if not isinstance(state.get("iteration"), int):
        try:
            state["iteration"] = int(state.get("iteration") or 0)
        except (TypeError, ValueError):
            state["iteration"] = 0
    if not isinstance(state.get("max_iterations"), int):
        state["max_iterations"] = cfg.max_iterations
    state["max_iterations"] = max(1, min(5, int(state["max_iterations"])))
    if not isinstance(state.get("critique_round"), int):
        state["critique_round"] = 0
    if not isinstance(state.get("max_critique_rounds"), int):
        state["max_critique_rounds"] = cfg.max_critique_rounds
    state["max_critique_rounds"] = max(0, min(5, int(state["max_critique_rounds"])))
    for key in (
        "search_history", "pending_queries", "candidates", "selected", "pages", "evidence",
        "claims", "verification", "gaps", "iteration_log", "issues", "report_issues",
        "source_types", "domains_allow", "domains_deny", "followup_history", "new_unique_history",
        "edited_queries", "edited_subquestions",
    ):
        if not isinstance(state.get(key), list):
            state[key] = []
    for key in (
        "plan", "critique", "final_critique", "date_range", "budget", "coverage_map",
        "exports", "delivery_result",
    ):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    if not state["budget"]:
        state["budget"] = _initial_budget(cfg)
    for key, value in _initial_budget(cfg).items():
        state["budget"].setdefault(key, value)
    if not isinstance(state.get("diminishing_streak"), int):
        state["diminishing_streak"] = 0
    return state


def record_iteration(
    state: dict[str, Any],
    *,
    decision: str,
    reason: str,
    gaps: list[str] | None = None,
    queries: list[str] | None = None,
    source_count: int | None = None,
    claim_count: int | None = None,
) -> None:
    state.setdefault("iteration_log", []).append(
        {
            "iteration": state.get("iteration", 0),
            "decision": decision,
            "reason": reason,
            "gaps": list(gaps or []),
            "queries": list(queries or []),
            "source_count": source_count,
            "claim_count": claim_count,
        }
    )


def state_summary(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "topic": state.get("topic", ""),
        "run_id": state.get("run_id", ""),
        "iteration": state.get("iteration", 0),
        "max_iterations": state.get("max_iterations", 0),
        "sources": len(state.get("pages") or []),
        "evidence": len(state.get("evidence") or []),
        "claims": len(state.get("claims") or []),
        "needs_more_research": bool(state.get("needs_more_research")),
        "report_chars": len(state.get("report") or ""),
        "memory_id": state.get("memory_id"),
    }
