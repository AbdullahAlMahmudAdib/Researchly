#!/usr/bin/env python3
"""Professional 11-section Markdown report writer with claim-level evidence."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from agent_core import extract_json
from claim_verification import (
    CONFLICTING_EVIDENCE,
    OUTDATED,
    PARTIALLY_VERIFIED,
    UNSUPPORTED,
    VERIFIED,
    verification_counts,
)
from research_config import ResearchConfig

if TYPE_CHECKING:
    from llm_adapter import LLMClient

REQUIRED_SECTIONS = [
    "Executive Summary",
    "Research Objective",
    "Methodology",
    "Topic Overview",
    "Key Findings",
    "Important Facts and Statistics",
    "Claim-Level Evidence Table",
    "Conflicting Evidence",
    "Limitations and Knowledge Gaps",
    "Conclusion",
    "References",
]
FACTUAL_STATUSES = {VERIFIED, PARTIALLY_VERIFIED}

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

def sanitize_model_text(text: str, limit: int = 1600) -> str:
    value = str(text or "")
    value = re.sub(r"https?://\S+", "", value)
    value = re.sub(r"\[[0-9]+\]", "", value)
    value = re.sub(r"^#{1,6}\s+", "", value, flags=re.MULTILINE)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit]

def _allowed_claim_ids(verification: list[dict[str, Any]]) -> set[int]:
    allowed: set[int] = set()
    for item in verification:
        if item.get("status") in FACTUAL_STATUSES:
            try:
                allowed.add(int(item.get("id")))
            except (TypeError, ValueError):
                continue
    return allowed

def _citation_indexes_for_claims(claim_ids: list[int], verification: list[dict[str, Any]]) -> list[int]:
    by_id = {}
    for item in verification:
        try:
            by_id[int(item.get("id"))] = item
        except (TypeError, ValueError):
            continue
    indexes: set[int] = set()
    for claim_id in claim_ids:
        for ref in by_id.get(claim_id, {}).get("supporting_sources", []) or []:
            try:
                index = int(ref.get("source_index"))
            except (TypeError, ValueError):
                continue
            if index > 0:
                indexes.add(index)
    return sorted(indexes)

def _citation_suffix(claim_ids: list[int], verification: list[dict[str, Any]]) -> str:
    indexes = _citation_indexes_for_claims(claim_ids, verification)
    sources = "".join(f"[{index}]" for index in indexes)
    labels = ", ".join(f"Claim C{claim_id}" for claim_id in claim_ids)
    statuses = []
    confidences = []
    by_id = {}
    for item in verification:
        try:
            by_id[int(item.get("id"))] = item
        except (TypeError, ValueError):
            continue
    for claim_id in claim_ids:
        record = by_id.get(claim_id, {})
        status = record.get("status")
        if status:
            statuses.append(status)
        if record.get("confidence") is not None:
            try:
                confidences.append(float(record.get("confidence")))
            except (TypeError, ValueError):
                pass
    status_text = ", ".join(sorted(set(statuses)))
    confidence_text = (
        f"confidence {min(confidences):.2f}" if confidences else ""
    )
    detail = "; ".join(part for part in (status_text, confidence_text, labels) if part)
    pieces = [part for part in (sources, f"({detail})" if detail else "") if part]
    return (" " + " ".join(pieces)) if pieces else ""

def fallback_sections(
    topic: str,
    verification: list[dict[str, Any]],
    critique: dict[str, Any] | None,
    final_critique: dict[str, Any] | None,
) -> dict[str, Any]:
    factual = [item for item in verification if item.get("status") in FACTUAL_STATUSES]
    facts = [item for item in factual if item.get("evidence_type") in ("statistic", "dated_fact")] or factual[:3]
    limitations: list[str] = []
    for source in (critique or {}, final_critique or {}):
        limitations.extend(str(item) for item in (source.get("gaps") or []) if item)
        limitations.extend(str(item) for item in (source.get("weaknesses") or []) if item)
        limitations.extend(str(item) for item in (source.get("unresolved_gaps") or []) if item)
    counts = verification_counts(verification)
    if counts[UNSUPPORTED] or counts[OUTDATED] or counts[CONFLICTING_EVIDENCE]:
        limitations.append(
            "Automatic verification flagged "
            + ", ".join(f"{counts[status]} {status.lower()}" for status in (UNSUPPORTED, OUTDATED, CONFLICTING_EVIDENCE) if counts[status])
            + " claim(s); these are not presented as established facts."
        )
    if not limitations:
        limitations = ["Only the selected sources were checked; evidence may be incomplete."]
    if factual:
        summary = (
            f"This report investigated {topic} using {len(verification)} extracted claim(s). "
            f"Automatic verification classified {counts[VERIFIED]} as Verified, "
            f"{counts[PARTIALLY_VERIFIED]} as Partially Verified, and flagged the remainder. "
            "The findings below are limited to claims with traceable source support."
        )
        overview = factual[0].get("claim", topic)
        conclusion = (
            "The available evidence supports the verified and partially verified claims above, "
            "subject to the limitations and conflicts recorded in this report."
        )
    else:
        summary = (
            f"This report investigated {topic}, but no claim reached the Verified or Partially "
            "Verified threshold. See the claim table and limitations for details."
        )
        overview = f"The selected sources did not yield a sufficiently supported overview of {topic}."
        conclusion = "No factual conclusion is asserted beyond the evidence recorded in this report."
    return {
        "title": f"{topic[:96]}",
        "executive_summary": summary,
        "research_objective": f"Investigate the topic: {topic}",
        "topic_overview": overview,
        "key_findings": [
            {"text": item.get("claim", ""), "claim_ids": [int(item["id"])]}
            for item in factual[:5]
            if item.get("claim")
        ],
        "important_facts": [
            {"text": item.get("claim", ""), "claim_ids": [int(item["id"])]}
            for item in facts[:5]
            if item.get("claim")
        ],
        "limitations": list(dict.fromkeys(limitations))[:8],
        "conclusion": conclusion,
    }

def draft_report_sections(
    client: LLMClient,
    topic: str,
    verification: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    *,
    critique: dict[str, Any] | None = None,
    final_critique: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
    logger: Any = None,
) -> dict[str, Any]:
    allowed = _allowed_claim_ids(verification)
    if not allowed:
        _warn(logger, "No verified/partially verified claims; using conservative fallback report")
        return fallback_sections(topic, verification, critique, final_critique)
    source_lines = []
    for index, page in enumerate(pages, start=1):
        source_lines.append(
            f'[{index}] {page.get("title", "")} | {page.get("url", "")} | '
            f'type={page.get("source_type", "unknown")} | date={page.get("published_date") or "unknown"}'
        )
    state = state or {}
    output_language = str(state.get("output_language") or "English")
    audience = str(state.get("audience") or "general")
    citation_style = str(state.get("citation_style") or "APA")
    prompt = (
        "You are the report writer in an evidence-aware research system. Use ONLY the verified "
        "claims and source list below. Do not invent facts, URLs, citations, numbers, or quotes. "
        "Distinguish uncertainty; do not present Unsupported or Outdated claims as facts.\n\n"
        f"Topic: {topic}\n"
        f"Output language: {output_language}. Audience: {audience}. Citation style: {citation_style}.\n\n"
        "CLAIMS (claim id | verification status | confidence | claim | sources):\n"
        + "\n".join(
            f'C{item.get("id")} | {item.get("status")} | {item.get("confidence")} | '
            f'{item.get("claim")} | sources '
            + ",".join(f"[{ref.get('source_index')}]" for ref in item.get("supporting_sources", []) or [])
            for item in verification
        )
        + "\n\nSOURCES:\n" + "\n".join(source_lines)
        + "\n\nReturn ONLY valid JSON with this shape:\n"
        '{"title": "short title", "executive_summary": "one paragraph", '
        '"research_objective": "one paragraph", "topic_overview": "one or two paragraphs", '
        '"key_findings": [{"text": "...", "claim_ids": [1, 2]}], '
        '"important_facts": [{"text": "...", "claim_ids": [3]}], '
        '"limitations": ["..."], "conclusion": "one paragraph"}\n\n'
        "Rules:\n"
        "- key_findings uses only Verified or Partially Verified claim ids, 3-5 items if available.\n"
        "- important_facts uses only Verified or Partially Verified ids; prefer statistics/dates.\n"
        "- Do not include citation brackets or URLs in the text; the renderer adds citations.\n"
        "- Write the prose in the requested output language.\n"
        "- Output only the JSON object."
    )
    fallback = fallback_sections(topic, verification, critique, final_critique)
    try:
        response = client.chat(
            [
                {"role": "system", "content": "You write concise, strict, evidence-grounded report JSON."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=3200,
            temperature=0.15,
        )
        data = extract_json(response)
        if not isinstance(data, dict):
            raise TypeError("Report draft was not a JSON object")
        result = dict(fallback)
        result["title"] = sanitize_model_text(data.get("title"), 120) or fallback["title"]
        for key in ("executive_summary", "research_objective", "topic_overview", "conclusion"):
            text = sanitize_model_text(data.get(key))
            if text:
                result[key] = text

        def parse_items(raw_items: Any) -> list[dict[str, Any]]:
            items: list[dict[str, Any]] = []
            if not isinstance(raw_items, list):
                return items
            for raw in raw_items:
                if not isinstance(raw, dict):
                    continue
                text = sanitize_model_text(raw.get("text"))
                ids: list[int] = []
                for value in raw.get("claim_ids") if isinstance(raw.get("claim_ids"), list) else []:
                    try:
                        claim_id = int(value)
                    except (TypeError, ValueError):
                        continue
                    if claim_id in allowed and claim_id not in ids:
                        ids.append(claim_id)
                if text and ids:
                    items.append({"text": text, "claim_ids": ids})
            return items[:5]

        key_findings = parse_items(data.get("key_findings"))
        facts = parse_items(data.get("important_facts"))
        if key_findings:
            result["key_findings"] = key_findings
        if facts:
            result["important_facts"] = facts
        raw_limits = data.get("limitations")
        if isinstance(raw_limits, list):
            limits = [sanitize_model_text(item, 400) for item in raw_limits if sanitize_model_text(item, 400)]
            if limits:
                result["limitations"] = list(dict.fromkeys([*limits, *fallback["limitations"]]))[:8]
        return result
    except Exception as exc:  # noqa: BLE001 - deterministic fallback
        _warn(logger, f"Report draft fallback used ({exc})")
        return fallback

def _escape_table(text: Any, limit: int = 220) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip().replace("|", "\\|")
    return value[:limit] + ("..." if len(value) > limit else "")

def _source_cell(refs: list[dict[str, Any]]) -> str:
    if not refs:
        return "-"
    parts = []
    for ref in refs[:4]:
        index = ref.get("source_index")
        date = ref.get("published_date") or "date unknown"
        parts.append(f"[{index}] ({date})")
    return "; ".join(parts)

def _methodology_text(state: dict[str, Any], config: ResearchConfig) -> str:
    plan = state.get("plan") or {}
    queries = state.get("search_history") or []
    pages = state.get("pages") or []
    candidates = state.get("candidates") or []
    iterations = state.get("iteration", 0)
    budget = state.get("budget") or {}
    coverage = state.get("coverage_map") or {}
    covered = sum(1 for item in coverage.values() if isinstance(item, dict) and item.get("covered"))
    tokens = int(budget.get("tokens_used") or 0)
    cost = float(budget.get("cost_usd") or 0.0)
    source_types = state.get("source_types") or list(config.source_types)
    lines = [
        f"- Research model: `{config.model}` via `{getattr(config, 'provider', '9router')}` provider.",
        (f"- Planning produced {len(plan.get('subtopics') or [])} subtopic(s), "
        f"{len(plan.get('queries') or [])} planned queries, and "
        f"{len(plan.get('evidence_requirements') or [])} evidence requirement(s)."),
        f"- Research loop ran {iterations} iteration(s) (configured maximum {state.get('max_iterations', config.max_iterations)}).",
        (f"- Search history records {len(queries)} query attempt(s); "
        f"{len(pages)} source(s) were used from {len(candidates)} candidate(s) across "
        f"{len({page.get('domain') or page.get('url') for page in pages if page.get('url')})} domain(s); "
        f"source types requested: {', '.join(str(item) for item in source_types) or 'web'}."),
        (f"- Coverage map: {covered}/{len(coverage)} planned sub-question(s) covered. "
        f"Budget used: ~{tokens} tokens, ${cost:.4f}, {budget.get('exhausted_reason') or 'within budget'}."),
        "- Claim verification required exact verbatim quotes occurring in extracted page text and checked independent-source corroboration, contradictions, and recency. Confidence values are transparent heuristics (0-1), not calibrated probabilities.",
    ]
    if budget.get("exhausted_reason"):
        lines.append(f"- **Budget cut research short:** {budget.get('exhausted_reason')}.")
    return "\n".join(lines)


def _reference_line(index: int, page: dict[str, Any], style: str) -> str:
    title = re.sub(r"\s+", " ", str(page.get("title") or "Source")).strip() or "Source"
    url = str(page.get("url") or "")
    year = re.search(r"\b(19|20)\d{2}\b", str(page.get("published_date") or ""))
    year_text = year.group(0) if year else "n.d."
    authors = page.get("authors") or page.get("author") or ""
    if isinstance(authors, list):
        authors_text = ", ".join(str(item) for item in authors[:6])
    else:
        authors_text = str(authors).strip()
    venue = str(page.get("venue") or "").strip()
    doi = str(page.get("doi") or "").strip()
    source_type = str(page.get("source_type") or "unknown")
    published = page.get("published_date") or "date unknown"
    if style.upper() == "IEEE":
        author_part = f"{authors_text}, " if authors_text else ""
        venue_part = f", {venue}" if venue else ""
        return f"[{index}] {author_part}\"{title},\"{venue_part} {year_text}. [Online]. Available: {url}"
    if style.upper() == "BIBTEX":
        key = re.sub(r"[^A-Za-z0-9]", "", title)[:20] or f"source{index}"
        fields = [f"title={{{title}}}", f"year={{{year_text}}}", f"url={{{url}}}"]
        if authors_text:
            fields.append(f"author={{{authors_text}}}")
        if doi:
            fields.append(f"doi={{{doi}}}")
        return f"[{index}] @misc{{{key.lower()},{', '.join(fields)}}}"
    author_prefix = f"{authors_text}. " if authors_text else ""
    venue_part = f" {venue}." if venue else ""
    doi_part = f" https://doi.org/{doi}" if doi else ""
    return (
        f"{index}. {author_prefix}({year_text}). {title}.{venue_part} {url}{doi_part} "
        f"— {source_type} source, published {published}."
    )

def render_report(
    sections: dict[str, Any],
    *,
    topic: str,
    pages: list[dict[str, Any]],
    verification: list[dict[str, Any]],
    state: dict[str, Any],
    config: ResearchConfig,
) -> str:
    title = sections.get("title") or topic
    lines: list[str] = [f"# Research Report: {title}", ""]
    lines += ["## Executive Summary", "", sections.get("executive_summary", ""), ""]
    lines += ["## Research Objective", "", sections.get("research_objective", ""), ""]
    lines += ["## Methodology", "", _methodology_text(state, config), ""]
    lines += ["## Topic Overview", "", sections.get("topic_overview", ""), ""]

    lines += ["## Key Findings", ""]
    key_findings = sections.get("key_findings") or []
    if key_findings:
        for index, item in enumerate(key_findings, start=1):
            ids = [int(claim_id) for claim_id in item.get("claim_ids", [])]
            lines.append(
                f"{index}. {item.get('text', '')}{_citation_suffix(ids, verification)}"
            )
    else:
        lines.append("No claim in this run met the Verified or Partially Verified threshold.")
    lines.append("")

    lines += ["## Important Facts and Statistics", ""]
    facts = sections.get("important_facts") or []
    if facts:
        for item in facts:
            ids = [int(claim_id) for claim_id in item.get("claim_ids", [])]
            lines.append(f"- {item.get('text', '')}{_citation_suffix(ids, verification)}")
    else:
        lines.append("- No sufficiently verified statistics or dated facts were extracted.")
    lines.append("")

    lines += [
        "## Claim-Level Evidence Table",
        "",
        ("Statuses: **Verified** = exact support plus independent corroboration; "
        "**Partially Verified** = exact but partial or single-source support; "
        "**Conflicting Evidence** = valid supporting and contradictory quotes; "
        "**Unsupported** = no valid supporting quote; **Outdated** = time-sensitive support outside recency threshold. "
        "Interpretations and uncertain information are kept separate from verified facts."),
        "",
        "| ID | Status | Confidence | Label | Claim | Supporting evidence quote | Contradiction | Sources |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for item in verification:
        lines.append(
            f"| C{item.get('id')} | {item.get('status')} | {item.get('confidence', '-')} | "
            f"{item.get('label', '-')} | {_escape_table(item.get('claim'))} | "
            f"{_escape_table(item.get('supporting_quote')) or '-'} | "
            f"{_escape_table(item.get('contradictory_quote')) or '-'} | "
            f"{_source_cell(item.get('supporting_sources') or [])} |"
        )
    lines.append("")

    lines += ["## Conflicting Evidence", ""]
    conflicting = [item for item in verification if item.get("status") == CONFLICTING_EVIDENCE]
    if conflicting:
        for item in conflicting:
            lines.append(
                f"- **C{item.get('id')}: {item.get('claim')}** — support: \"{item.get('supporting_quote')}\"; "
                f"contradiction: \"{item.get('contradictory_quote')}\" "
                f"({item.get('note') or 'contradictory source evidence'})."
            )
    else:
        lines.append("No conflicting evidence was detected among the extracted claims.")
    outdated = [item for item in verification if item.get("status") == OUTDATED]
    unsupported = [item for item in verification if item.get("status") == UNSUPPORTED]
    if outdated:
        lines += ["", "### Outdated Claims", ""]
        for item in outdated:
            lines.append(f"- **C{item.get('id')}:** {item.get('claim')} — {item.get('note') or 'time-sensitive context is outdated'}.")
    if unsupported:
        lines += ["", "### Unsupported Claims", ""]
        for item in unsupported:
            lines.append(f"- **C{item.get('id')}:** {item.get('claim')} — not presented as a fact.")
    lines.append("")

    lines += ["## Limitations and Knowledge Gaps", ""]
    critic = state.get("critique") or {}
    final_critic = state.get("final_critique") or {}
    limits: list[str] = []
    for source in (sections.get("limitations") or [], critic.get("gaps") or [], critic.get("weaknesses") or [], final_critic.get("unresolved_gaps") or [], final_critic.get("weaknesses") or []):
        limits.extend(str(item) for item in source if item)
    counts = verification_counts(verification)
    limits.append(
        f"Verification counts: Verified={counts[VERIFIED]}, Partially Verified={counts[PARTIALLY_VERIFIED]}, "
        f"Conflicting Evidence={counts[CONFLICTING_EVIDENCE]}, Unsupported={counts[UNSUPPORTED]}, Outdated={counts[OUTDATED]}."
    )
    limits.append(
        "Verification is conservative and based on extracted text; it is not a guarantee of objective truth, "
        "and inaccessible or unindexed sources may be missing."
    )
    budget = state.get("budget") or {}
    if budget.get("exhausted_reason"):
        limits.append(f"Research budget cut the loop short: {budget.get('exhausted_reason')}.")
    uncovered = [
        str(question) for question, covered in (state.get("coverage_map") or {}).items()
        if isinstance(covered, dict) and not covered.get("covered")
    ]
    if uncovered:
        limits.append("Uncovered sub-questions: " + "; ".join(uncovered[:5]))
    for item in list(dict.fromkeys(limits))[:12]:
        lines.append(f"- {item}")
    lines.append("")

    lines += ["## Conclusion", "", sections.get("conclusion", ""), ""]
    lines += ["## References", ""]
    citation_style = str(state.get("citation_style") or config.citation_style or "APA")
    for index, page in enumerate(pages, start=1):
        lines.append(_reference_line(index, page, citation_style))
    return "\n".join(lines).rstrip() + "\n"

def validate_professional_report(
    markdown: str,
    pages: list[dict[str, Any]],
    verification: list[dict[str, Any]],
) -> list[str]:
    issues: list[str] = []
    for section in REQUIRED_SECTIONS:
        if not re.search(rf"^##\s+{re.escape(section)}\s*$", markdown or "", re.MULTILINE | re.IGNORECASE):
            issues.append(f"missing section: {section}")
    for page in pages:
        if str(page.get("url") or "") not in (markdown or ""):
            issues.append(f"missing source URL: {page.get('url', '')}")
    for item in verification:
        if f"C{item.get('id')}" not in (markdown or ""):
            issues.append(f"missing claim in evidence table: C{item.get('id')}")
    return issues

def write_professional_report(
    client: LLMClient,
    state: dict[str, Any],
    *,
    config: ResearchConfig | None = None,
    logger: Any = None,
) -> tuple[str, list[str]]:
    cfg = config or ResearchConfig.from_env()
    topic = str(state.get("topic") or "").strip()
    pages = list(state.get("pages") or [])
    verification = list(state.get("verification") or [])
    sections = draft_report_sections(
        client,
        topic,
        verification,
        pages,
        critique=state.get("critique") if isinstance(state.get("critique"), dict) else None,
        final_critique=state.get("final_critique") if isinstance(state.get("final_critique"), dict) else None,
        state=state,
        logger=logger,
    )
    markdown = render_report(
        sections,
        topic=topic,
        pages=pages,
        verification=verification,
        state=state,
        config=cfg,
    )
    issues = validate_professional_report(markdown, pages, verification)
    for issue in issues:
        _warn(logger, f"Report validation: {issue}")
    _info(logger, f"Report generated ({len(markdown)} chars, {len(verification)} verified claim records)")
    return markdown, issues
