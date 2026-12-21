#!/usr/bin/env python3
"""Research planning: subtopics, diverse queries, evidence requirements, gaps."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from agent_core import extract_json

if TYPE_CHECKING:
    from llm_adapter import LLMClient

CURRENT_INFO_RE = re.compile(
    r"\b(latest|current|today|now|news|recent|this year|2025|2026|pricing|price|"
    r"release date|new release|release schedule|state of the art|as of)\b",
    re.IGNORECASE,
)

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

def clean_strings(values: Any, limit: int = 8, max_chars: int = 240) -> list[str]:
    if not isinstance(values, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        if not text or len(text) > max_chars:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
        if len(result) >= limit:
            break
    return result

def is_current_info_topic(topic: str) -> bool:
    return bool(CURRENT_INFO_RE.search(topic or ""))

def filter_new_queries(history: list[dict[str, Any]], queries: list[str]) -> list[str]:
    used = {
        re.sub(r"\s+", " ", str(item.get("query") or "")).strip().lower()
        for item in history
        if isinstance(item, dict)
    }
    fresh: list[str] = []
    for query in queries:
        normalized = re.sub(r"\s+", " ", str(query or "")).strip()
        if normalized and normalized.lower() not in used:
            used.add(normalized.lower())
            fresh.append(normalized)
    return fresh

def fallback_plan(topic: str, max_queries: int) -> dict[str, Any]:
    topic = (topic or "").strip()
    queries = [
        topic,
        f"{topic} official documentation specification",
        f"{topic} academic research evidence review",
        f"{topic} limitations and criticism",
        f"{topic} recent news analysis",
    ]
    return {
        "subtopics": [topic, "Definitions and scope", "Evidence and limitations"],
        "subquestions": [
            f"What is {topic} and what problem does it solve?",
            f"What evidence supports the main claims about {topic}?",
            f"What are the limitations, disagreements, and open questions about {topic}?",
        ],
        "queries": clean_strings(queries, limit=max_queries),
        "evidence_requirements": [
            "A primary or official explanation of the topic",
            "Independent evidence for important factual claims",
            "Known limitations, disagreements, or missing information",
        ],
        "needs_current_information": is_current_info_topic(topic),
        "planning_notes": "Deterministic fallback plan.",
    }


def build_coverage_map(
    subquestions: list[str] | None,
    evidence: list[dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    """Map each planned sub-question to lexical coverage by extracted evidence."""
    questions = [str(item).strip() for item in (subquestions or []) if str(item).strip()]
    if not questions:
        return {}
    corpus_tokens: set[str] = set()
    for item in evidence or []:
        if not isinstance(item, dict):
            continue
        text = f"{item.get('claim', '')} {item.get('passage', '')}"
        for word in re.findall(r"[a-z0-9][a-z0-9+.#-]*", text.lower()):
            if len(word) > 2:
                corpus_tokens.add(word)
    coverage: dict[str, dict[str, Any]] = {}
    for question in questions:
        tokens = {
            word for word in re.findall(r"[a-z0-9][a-z0-9+.#-]*", question.lower())
            if len(word) > 3 and word not in {"what", "which", "where", "when", "does", "about", "with", "from", "that", "this"}
        }
        if not tokens:
            covered = False
            ratio = 0.0
        else:
            overlap = tokens & corpus_tokens
            ratio = round(len(overlap) / len(tokens), 3)
            covered = ratio >= 0.25
        coverage[question] = {
            "covered": covered,
            "overlap_ratio": ratio,
            "matched_terms": sorted(tokens & corpus_tokens)[:8],
        }
    return coverage


def make_research_plan(
    client: LLMClient,
    topic: str,
    *,
    logger: Any = None,
    max_queries: int = 5,
    prior: list[dict[str, Any]] | None = None,
    source_types: list[str] | tuple[str, ...] | None = None,
    date_range: dict[str, Any] | None = None,
    output_language: str = "English",
    audience: str = "general",
    domains_allow: list[str] | None = None,
    domains_deny: list[str] | None = None,
) -> dict[str, Any]:
    """Ask the free model for a structured research plan, with a safe fallback."""
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("Research topic must not be empty")
    prior_titles = [str(item.get("topic") or "") for item in (prior or []) if isinstance(item, dict)]
    prior_note = ""
    if prior_titles:
        prior_note = "Prior research topics (context only, never evidence): " + "; ".join(prior_titles[:3])
    source_note = ", ".join(str(item) for item in (source_types or ["web"]))
    date_note = json.dumps(date_range or {}, ensure_ascii=False)
    domain_note = ""
    if domains_allow:
        domain_note += f" Prefer only these domains: {', '.join(domains_allow[:10])}."
    if domains_deny:
        domain_note += f" Exclude these domains: {', '.join(domains_deny[:10])}."
    prompt = (
        "You are the planning component of a careful autonomous research system.\n"
        f"Research topic: {topic!r}\n"
        f"Requested source types: {source_note}\n"
        f"Date range: {date_note}\n"
        f"Output language: {output_language}; Audience: {audience}.{domain_note}\n"
        f"{prior_note}\n\n"
        "Create a focused research plan. Return ONLY valid JSON with this shape:\n"
        '{"subtopics": ["..."], "subquestions": ["..."], "queries": ["..."], '
        '"evidence_requirements": ["..."], "needs_current_information": false}\n\n'
        "Rules:\n"
        "- 2 to 5 subtopics and 2 to 5 answerable sub-questions that cover the topic.\n"
        f"- 2 to {max_queries} diverse plain-text web/academic search queries.\n"
        "- The first query should use the topic nearly verbatim.\n"
        "- Generate queries from multiple perspectives: academic/research, practitioner, "
        "official documentation, and skeptic/limitations.\n"
        "- Include queries for primary/official sources and for independent evidence.\n"
        "- evidence_requirements must state what evidence would settle important claims.\n"
        "- needs_current_information is true only when recency matters.\n"
        "- Output only the JSON object, no markdown or commentary."
    )
    try:
        response = client.chat(
            [
                {"role": "system", "content": "You produce strict JSON research plans."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=1000,
            temperature=0.1,
        )
        data = extract_json(response)
        if not isinstance(data, dict):
            raise TypeError("Plan was not a JSON object")
        fallback = fallback_plan(topic, max_queries)
        plan = {
            "subtopics": clean_strings(data.get("subtopics"), limit=6) or fallback["subtopics"],
            "subquestions": clean_strings(data.get("subquestions"), limit=6) or fallback["subquestions"],
            "queries": clean_strings(data.get("queries"), limit=max_queries),
            "evidence_requirements": clean_strings(data.get("evidence_requirements"), limit=6)
            or fallback["evidence_requirements"],
            "needs_current_information": bool(
                data.get("needs_current_information", is_current_info_topic(topic))
            ),
        }
        if not plan["queries"]:
            raise ValueError("Plan returned no search queries")
        _info(logger, f"Research plan: {len(plan['subtopics'])} subtopics, {len(plan['queries'])} queries")
        return plan
    except Exception as exc:  # noqa: BLE001 - deterministic fallback keeps the run alive
        _warn(logger, f"Research-plan fallback used ({exc})")
        return fallback_plan(topic, max_queries)

def plan_additional_queries(
    client: LLMClient,
    topic: str,
    gaps: list[str],
    history: list[dict[str, Any]],
    *,
    logger: Any = None,
    max_queries: int = 3,
) -> list[str]:
    """Turn critic gaps into new, non-repeated search queries."""
    gaps = clean_strings(gaps, limit=6)
    if not gaps:
        return []
    prompt = (
        "You are refining a research plan after a coverage critique.\n"
        f"Topic: {topic}\n\n"
        "Gaps still needing evidence:\n"
        + "\n".join(f"- {gap}" for gap in gaps)
        + "\n\n"
        "Already-used queries:\n"
        + "\n".join(f"- {item.get('query')}" for item in history[-20:] if isinstance(item, dict))
        + f"\n\nReturn ONLY JSON: {{\"queries\": [\"...\"]}} with 1 to {max_queries} NEW queries "
        "that target the gaps and do not repeat the already-used queries."
    )
    queries: list[str] = []
    try:
        response = client.chat(
            [
                {"role": "system", "content": "You write non-repeated gap-focused search queries as strict JSON."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=500,
            temperature=0.15,
        )
        data = extract_json(response)
        raw = data.get("queries") if isinstance(data, dict) else []
        queries = clean_strings(raw, limit=max_queries)
    except Exception as exc:  # noqa: BLE001 - deterministic fallback
        _warn(logger, f"Gap-query fallback used ({exc})")
    if not queries:
        queries = [f"{topic} {gap}" for gap in gaps[:max_queries]]
    fresh = filter_new_queries(history, queries)
    if fresh:
        _info(logger, f"Gap queries ({len(fresh)}): " + " | ".join(fresh))
    else:
        _warn(logger, "No new gap queries remain; stopping the research loop")
    return fresh
