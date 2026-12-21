#!/usr/bin/env python3
"""Coverage critic and final report critic for the autonomous loop."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agent_core import extract_json
from claim_verification import weakest_claims
from research_planner import clean_strings, filter_new_queries
from source_evaluation import domain_of

if TYPE_CHECKING:
    from llm_adapter import LLMClient


def _info(logger: Any, message: str) -> None:
    if logger is not None and hasattr(logger, "info"):
        logger.info(message)
    else:
        print(f"  -> {message}", flush=True)

def _warn(logger: Any, message: str) -> None:
    if logger is not None and hasattr(logger, "warning"):
        logger.warning(message)
    else:
        print(f"  !! {message}", flush=True)

def _fallback_queries(topic: str, gaps: list[str]) -> list[str]:
    candidates = [f"{topic} {gap}" for gap in gaps[:3]]
    candidates += [f"{topic} independent analysis", f"{topic} official documentation", f"{topic} limitations"]
    return clean_strings(candidates, limit=4)

def deterministic_critique(
    topic: str,
    evidence: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    *,
    iteration: int,
    max_iterations: int,
    history: list[dict[str, Any]],
    needs_current: bool,
) -> dict[str, Any]:
    domains = {domain_of(str(page.get("url") or "")) for page in pages if page.get("url")}
    claims = {str(item.get("claim") or "").strip().lower() for item in evidence if item.get("claim")}
    dated_sources = [page for page in pages if page.get("published_date")]
    gaps: list[str] = []
    if len(domains) < 2:
        gaps.append("independent source from a different domain")
    if len(claims) < 5:
        gaps.append("more specific factual evidence")
    if needs_current and not dated_sources:
        gaps.append("dated current-information evidence")
    sufficient = not gaps
    raw_queries = [] if sufficient else _fallback_queries(topic, gaps)
    fresh = filter_new_queries(history, raw_queries)
    can_continue = iteration < max_iterations
    needs_more = (not sufficient) and can_continue and bool(fresh)
    if sufficient:
        reason = "evidence appears sufficient for a grounded report"
        stop_reason = "sufficient"
    elif not can_continue:
        reason = "iteration cap reached"
        stop_reason = "iteration_cap"
    elif not fresh:
        reason = "no new non-repeated queries available"
        stop_reason = "no_new_queries"
    else:
        reason = "gaps remain: " + "; ".join(gaps)
        stop_reason = "gaps_remain"
    return {
        "sufficient": sufficient,
        "needs_more_research": needs_more,
        "gaps": gaps,
        "weaknesses": list(gaps),
        "additional_queries": fresh,
        "reason": reason,
        "stop_reason": stop_reason,
        "iteration_completed": iteration,
        "max_iterations": max_iterations,
        "used_fallback": True,
    }

def critique_research(
    client: LLMClient,
    topic: str,
    evidence: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    *,
    iteration: int,
    max_iterations: int,
    history: list[dict[str, Any]],
    needs_current: bool = False,
    logger: Any = None,
) -> dict[str, Any]:
    """Ask whether evidence is sufficient; always apply hard stop conditions."""
    if not evidence:
        return deterministic_critique(
            topic, evidence, pages,
            iteration=iteration, max_iterations=max_iterations,
            history=history, needs_current=needs_current,
        )
    compact_evidence = []
    for item in evidence[:18]:
        compact_evidence.append(
            f'- source [{item.get("source_index")}] {item.get("source_title", "")}: '
            f'CLAIM: {item.get("claim", "")} | PASSAGE: {str(item.get("passage", ""))[:260]}'
        )
    sources = []
    for index, page in enumerate(pages, start=1):
        sources.append(
            f'[{index}] {page.get("title", "")} | {page.get("url", "")} | '
            f'type={page.get("source_type", "unknown")} | date={page.get("published_date") or "unknown"}'
        )
    prompt = (
        "You are the research critic in an autonomous research system.\n"
        f"Topic: {topic}\n"
        f"Iteration just completed: {iteration} of {max_iterations}\n"
        f"Recency requirement: {bool(needs_current)}\n\n"
        "Collected evidence:\n" + "\n".join(compact_evidence) + "\n\n"
        "Sources:\n" + "\n".join(sources) + "\n\n"
        "Decide if the evidence is sufficient for a reliable report. Identify concrete gaps "
        "and, if another iteration is needed, 1-3 new search queries that target the gaps. "
        "Do not repeat already used queries. Return ONLY valid JSON:\n"
        '{"sufficient": true|false, "gaps": ["..."], "weaknesses": ["..."], '
        '"additional_queries": ["..."], "reason": "..."}'
    )
    used_fallback = False
    try:
        response = client.chat(
            [
                {
                    "role": "system",
                    "content": "You are a strict research coverage critic. Output strict JSON.",
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=1000,
            temperature=0.1,
        )
        data = extract_json(response)
        if not isinstance(data, dict):
            raise TypeError("Critic response was not an object")
        gaps = clean_strings(data.get("gaps"), limit=6)
        weaknesses = clean_strings(data.get("weaknesses"), limit=6)
        raw_queries = clean_strings(data.get("additional_queries"), limit=3)
        if not raw_queries and gaps:
            raw_queries = _fallback_queries(topic, gaps)
        fresh = filter_new_queries(history, raw_queries)
        sufficient = bool(data.get("sufficient"))
        if iteration >= max_iterations and not sufficient:
            sufficient = False
        reason = str(data.get("reason") or "").strip()[:500]
    except Exception as exc:  # noqa: BLE001 - deterministic safety fallback
        _warn(logger, f"Critic fallback used ({exc})")
        result = deterministic_critique(
            topic, evidence, pages,
            iteration=iteration, max_iterations=max_iterations,
            history=history, needs_current=needs_current,
        )
        result["fallback_error"] = str(exc)
        return result

    if sufficient:
        gaps = []
        weaknesses = weaknesses or []
        fresh = []
        reason = reason or "evidence judged sufficient"
    can_continue = iteration < max_iterations
    needs_more = (not sufficient) and can_continue and bool(fresh)
    if sufficient:
        stop_reason = "sufficient"
    elif not can_continue:
        stop_reason = "iteration_cap"
    elif not fresh:
        stop_reason = "no_new_queries"
    else:
        stop_reason = "gaps_remain"
        if not reason:
            reason = "gaps remain: " + "; ".join(gaps)
    _info(
        logger,
        f"Critic after iteration {iteration}: sufficient={sufficient}, needs_more={needs_more}, "
        f"reason={reason or stop_reason}",
    )
    return {
        "sufficient": sufficient,
        "needs_more_research": needs_more,
        "gaps": gaps,
        "weaknesses": weaknesses,
        "additional_queries": fresh if needs_more else [],
        "reason": reason or stop_reason,
        "stop_reason": stop_reason,
        "iteration_completed": iteration,
        "max_iterations": max_iterations,
        "used_fallback": used_fallback,
    }

def adversarial_critique(
    client: LLMClient,
    topic: str,
    verification: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    *,
    critique_round: int = 0,
    max_critique_rounds: int = 2,
    history: list[dict[str, Any]] | None = None,
    coverage_map: dict[str, Any] | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    """Adversarial final critique with structured gaps and a feedback decision."""
    history = history or []
    weak = weakest_claims(verification, limit=5)
    counts = {status: 0 for status in ("Verified", "Partially Verified", "Conflicting Evidence", "Unsupported", "Outdated")}
    for item in verification:
        status = str(item.get("status") or "Unsupported")
        if status in counts:
            counts[status] += 1
    citation_problems: list[str] = []
    for item in verification:
        if item.get("status") in ("Verified", "Partially Verified") and not item.get("supporting_quote"):
            citation_problems.append(f"C{item.get('id')} has no exact supporting quote")
        if item.get("status") in ("Verified", "Partially Verified") and not item.get("supporting_sources"):
            citation_problems.append(f"C{item.get('id')} has no validated source reference")
    uncovered = [
        str(question) for question, covered in (coverage_map or {}).items()
        if isinstance(covered, dict) and not covered.get("covered")
    ]
    compact = [
        f'- C{item.get("id")} [{item.get("status")} | {item.get("label")} | conf={item.get("confidence")}]: '
        f'{item.get("claim")} | note={item.get("note", "")}'
        for item in verification[:24]
    ]
    prompt = (
        "You are an adversarial research critic. Try to falsify the report's main conclusions "
        "using only the claim verdicts and source list below. Do not invent facts.\n"
        f"Topic: {topic}\nCritique round: {critique_round} of {max_critique_rounds}\n\n"
        "CLAIM VERDICTS:\n" + "\n".join(compact)
        + "\n\nSOURCES:\n"
        + "\n".join(
            f'[{index}] {page.get("title", "")} | {page.get("url", "")} | '
            f'type={page.get("source_type", "unknown")} | date={page.get("published_date") or "unknown"}'
            for index, page in enumerate(pages, start=1)
        )
        + "\n\nUncovered sub-questions: " + ("; ".join(uncovered) if uncovered else "none")
        + "\n\nReturn ONLY strict JSON:\n"
        '{"critical_gaps": ["..."], "weak_claims": [{"id": 1, "claim": "...", "issue": "..."}], '
        '"missing_perspectives": ["..."], "citation_problems": ["..."], '
        '"severity": "none|low|medium|high", "falsification_attempts": ["..."], '
        '"additional_queries": ["new non-repeated search queries"], "reason": "..."}'
    )
    used_fallback = False
    try:
        response = client.chat(
            [
                {"role": "system", "content": "You are a strict adversarial research critic. Output strict JSON."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=1200,
            temperature=0.1,
        )
        data = extract_json(response)
        if not isinstance(data, dict):
            raise TypeError("Adversarial critique response was not an object")
        critical_gaps = clean_strings(data.get("critical_gaps"), limit=6)
        missing = clean_strings(data.get("missing_perspectives"), limit=6)
        citation_issues = clean_strings(data.get("citation_problems"), limit=6)
        attempts = clean_strings(data.get("falsification_attempts"), limit=6)
        raw_queries = clean_strings(data.get("additional_queries"), limit=4)
        severity = str(data.get("severity") or "medium").strip().lower()
        if severity not in {"none", "low", "medium", "high"}:
            severity = "medium"
        raw_weak = data.get("weak_claims")
        if isinstance(raw_weak, list) and raw_weak:
            weak = [
                item for item in raw_weak[:5] if isinstance(item, dict)
            ] or weak
        reason = str(data.get("reason") or "").strip()[:500]
    except Exception as exc:  # noqa: BLE001 - deterministic adversarial fallback
        used_fallback = True
        _warn(logger, f"Adversarial critique fallback used ({exc})")
        critical_gaps = []
        if counts["Conflicting Evidence"]:
            critical_gaps.append("Resolve claims with conflicting evidence.")
        if counts["Unsupported"]:
            critical_gaps.append("Find evidence for unsupported claims or remove them.")
        if counts["Outdated"]:
            critical_gaps.append("Update time-sensitive claims backed by old sources.")
        if len({domain_of(str(page.get("url") or "")) for page in pages if page.get("url")}) < 2:
            critical_gaps.append("Add an independent source from a different domain.")
        for question in uncovered[:2]:
            critical_gaps.append(f"Cover sub-question: {question}")
        missing = uncovered[:4]
        citation_issues = citation_problems[:4]
        attempts = ["Deterministic fallback checked claim statuses, source diversity, and citation completeness."]
        severity = "high" if counts["Conflicting Evidence"] else ("medium" if critical_gaps else "none")
        raw_queries = _fallback_queries(topic, critical_gaps) if critical_gaps else []
        reason = "; ".join(critical_gaps) if critical_gaps else "no critical gaps found"

    fresh = filter_new_queries(history, raw_queries)
    can_continue = critique_round < max_critique_rounds
    needs_more = bool(critical_gaps or citation_issues) and can_continue and bool(fresh)
    if not needs_more:
        fresh = []
    if not critical_gaps and not citation_issues and not missing and severity == "none":
        reason = reason or "no critical gaps found"
    result = {
        "critical_gaps": critical_gaps,
        "weak_claims": weak,
        "missing_perspectives": missing,
        "citation_problems": citation_issues,
        "severity": severity,
        "falsification_attempts": attempts,
        "additional_queries": fresh,
        "needs_more_research": needs_more,
        "reason": reason,
        "critique_round": critique_round,
        "max_critique_rounds": max_critique_rounds,
        "verification_counts": counts,
        "used_fallback": used_fallback,
    }
    _info(
        logger,
        f"Adversarial critique round {critique_round}: severity={severity}, needs_more={needs_more}, "
        f"gaps={len(critical_gaps)}, weak_claims={len(weak)}",
    )
    return result


def final_critique(
    client: LLMClient,
    topic: str,
    verification: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    *,
    logger: Any = None,
) -> dict[str, Any]:
    """Review verified claims before the report is finalized (no more research)."""
    statuses = [str(item.get("status") or "Unsupported") for item in verification]
    weaknesses: list[str] = []
    if any(status in ("Unsupported", "Outdated", "Conflicting Evidence") for status in statuses):
        weaknesses.append("Some claims remain unsupported, outdated, or conflicting.")
    domains = {domain_of(str(page.get("url") or "")) for page in pages if page.get("url")}
    if len(domains) < 2:
        weaknesses.append("Source diversity is low (fewer than two independent domains).")
    if not verification:
        weaknesses.append("No claims were verified.")
    compact = [
        f'- {item.get("status")}: {item.get("claim")} [{item.get("note", "")}]'
        for item in verification[:18]
    ]
    prompt = (
        "You are the final research critic. Review these claim verdicts before report writing.\n"
        f"Topic: {topic}\n\n" + "\n".join(compact) + "\n\n"
        "List remaining weaknesses and knowledge gaps. Do not invent new evidence. "
        "Return ONLY JSON: {\"strengths\": [\"...\"], \"weaknesses\": [\"...\"], "
        "\"unresolved_gaps\": [\"...\"], \"assessment\": \"...\"}"
    )
    try:
        response = client.chat(
            [
                {"role": "system", "content": "You are a concise, conservative research critic. Output strict JSON."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=600,
            temperature=0.1,
        )
        data = extract_json(response)
        if not isinstance(data, dict):
            raise TypeError("Final critique response was not an object")
        return {
            "strengths": clean_strings(data.get("strengths"), limit=5),
            "weaknesses": clean_strings(data.get("weaknesses"), limit=6) or weaknesses,
            "unresolved_gaps": clean_strings(data.get("unresolved_gaps"), limit=6),
            "assessment": str(data.get("assessment") or "").strip()[:500],
            "used_fallback": False,
        }
    except Exception as exc:  # noqa: BLE001 - heuristic fallback
        _warn(logger, f"Final critic fallback used ({exc})")
        return {
            "strengths": [],
            "weaknesses": weaknesses,
            "unresolved_gaps": weaknesses,
            "assessment": "Deterministic review based on claim verification statuses.",
            "used_fallback": True,
        }
