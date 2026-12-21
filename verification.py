#!/usr/bin/env python3
"""Check AI-generated findings against the extracted source text."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from agent_core import ensure_source_urls, extract_json

if TYPE_CHECKING:
    from llm_adapter import LLMClient

ALLOWED_STATUSES = {"supported", "partial", "unsupported"}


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


def _section(markdown: str, title: str) -> str:
    match = re.search(
        rf"^##\s+{re.escape(title)}\s*$(.*?)(?=^##\s+|\Z)",
        markdown,
        re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    return match.group(1) if match else ""


def extract_findings(markdown: str) -> list[str]:
    """Return the numbered items from the 5 Key Findings section."""
    section = _section(markdown, "5 Key Findings")
    if not section:
        return []
    findings: list[str] = []
    current: list[str] = []
    for line in section.splitlines():
        match = re.match(r"^\s*\d+[.)]\s+(.*)", line)
        if match:
            if current:
                findings.append(" ".join(current).strip())
            current = [match.group(1).strip()]
        elif current and line.strip() and not line.lstrip().startswith("#"):
            current.append(line.strip())
    if current:
        findings.append(" ".join(current).strip())
    return [finding for finding in findings if finding]


def normalize_for_match(text: str) -> str:
    text = (text or "").lower().replace("\u2019", "'")
    text = re.sub(r"\[\d+\]", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def evidence_supported(evidence: str, pages: list[dict[str, Any]]) -> bool:
    """Return True only when the evidence quote occurs in an extracted page."""
    normalized = normalize_for_match(evidence)
    if len(normalized) < 20:
        return False
    parts = [
        part
        for part in re.split(r"\.{3,}|\u2026", evidence)
        if len(normalize_for_match(part)) >= 20
    ]
    if not parts:
        parts = [evidence]
    for page in pages:
        source = normalize_for_match(page.get("text", ""))
        if source and all(normalize_for_match(part) in source for part in parts):
            return True
    return False


def find_evidence_source(evidence: str, pages: list[dict[str, Any]]) -> int:
    """Return the 1-based source index containing the quote, or 0."""
    for index, page in enumerate(pages, start=1):
        if evidence_supported(evidence, [page]):
            return index
    return 0


def verify_findings(
    client: LLMClient,
    findings: list[str],
    pages: list[dict[str, Any]],
    logger: Any = None,
) -> list[dict[str, Any]]:
    if not findings:
        return []
    source_blocks = []
    for index, page in enumerate(pages, start=1):
        text = re.sub(r"\s+", " ", page.get("text", "")).strip()[:4500]
        source_blocks.append(
            f"[{index}] {page.get('title', 'Source')} - {page['url']}\nTEXT: {text}"
        )
    sources = "\n\n".join(source_blocks)
    listing = "\n".join(f"{index}. {finding}" for index, finding in enumerate(findings, start=1))
    prompt = (
        "Verify whether each numbered finding is supported by the extracted source texts.\n"
        "Use only the source texts, never outside knowledge.\n\n"
        f"FINDINGS:\n{listing}\n\n"
        f"SOURCES:\n{sources}\n\n"
        "For every finding return an object with:\n"
        '- "index": the finding number\n'
        '- "status": "supported", "partial", or "unsupported"\n'
        '- "evidence": a short EXACT quote (20-300 chars) copied verbatim from a source, '
        "or an empty string when unsupported\n"
        '- "source": the 1-based source number containing the quote, or 0\n'
        '- "note": one short sentence explaining the decision\n\n'
        'Return ONLY valid JSON: {"findings": [{"index": 1, "status": "...", '
        '"evidence": "...", "source": 1, "note": "..."}]}'
    )
    try:
        response = client.chat(
            [
                {
                    "role": "system",
                    "content": "You are a strict source verifier. You output strict JSON and quote sources exactly.",
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=6000,
            temperature=0.1,
        )
        data = extract_json(response)
        raw_items = data.get("findings", []) if isinstance(data, dict) else []
        by_index: dict[int, dict[str, Any]] = {}
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            try:
                index = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            by_index[index] = item

        results: list[dict[str, Any]] = []
        for index, finding in enumerate(findings, start=1):
            item = by_index.get(index, {})
            status = str(item.get("status", "unverified")).strip().lower()
            if status not in ALLOWED_STATUSES:
                status = "unverified"
            evidence = str(item.get("evidence") or "").strip()
            note = str(item.get("note") or "").strip()
            source_index = 0
            try:
                source_index = int(item.get("source") or 0)
            except (TypeError, ValueError):
                source_index = 0

            if status in {"supported", "partial"}:
                found_source = find_evidence_source(evidence, pages)
                if found_source:
                    source_index = found_source
                else:
                    note = (
                        note + " Evidence quote was not found in the extracted source text."
                    ).strip()
                    status = "unsupported" if status == "supported" else "unverified"
                    source_index = 0
            else:
                source_index = 0
                evidence = ""

            results.append(
                {
                    "index": index,
                    "finding": finding,
                    "status": status,
                    "evidence": evidence,
                    "source": source_index,
                    "note": note,
                }
            )

        counts = {status: 0 for status in ("supported", "partial", "unsupported", "unverified")}
        for result in results:
            counts[result["status"]] += 1
        _info(
            logger,
            "Verification result: "
            f"{counts['supported']} supported, {counts['partial']} partial, "
            f"{counts['unsupported']} unsupported, {counts['unverified']} unverified",
        )
        return results
    except Exception as exc:  # noqa: BLE001 - verification must not abort the report
        _warn(logger, f"Source verification failed ({exc}); findings marked unverified")
        return [
            {
                "index": index,
                "finding": finding,
                "status": "unverified",
                "evidence": "",
                "source": 0,
                "note": f"Automatic verification failed: {exc}",
            }
            for index, finding in enumerate(findings, start=1)
        ]


def _escape_table(text: str, limit: int = 180) -> str:
    text = re.sub(r"\s+", " ", text or "").strip().replace("|", "\\|")
    return text[:limit] + ("..." if len(text) > limit else "")


def apply_verification(
    markdown: str,
    findings: list[str],
    results: list[dict[str, Any]],
) -> str:
    """Replace unsupported findings and append a Source Verification table."""
    by_index = {int(result.get("index", 0)): result for result in results}
    finding_lines = []
    for index, finding in enumerate(findings, start=1):
        result = by_index.get(index, {})
        status = result.get("status", "unverified")
        if status == "unsupported":
            text = "No direct support for this claim was found in the selected sources."
        elif status == "partial":
            text = f"{finding} *(partially verified; see Source Verification)*"
        elif status == "unverified":
            text = f"{finding} *(not automatically verified)*"
        else:
            text = finding
        finding_lines.append(f"{index}. {text}")

    findings_section = "## 5 Key Findings\n" + "\n".join(finding_lines) + "\n"
    pattern = re.compile(
        r"^##\s+5 Key Findings\s*$(.*?)(?=^##\s+|\Z)",
        re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    if pattern.search(markdown):
        markdown = pattern.sub(findings_section + "\n", markdown, count=1)
    else:
        markdown = markdown.rstrip() + "\n\n" + findings_section

    rows = []
    for index, finding in enumerate(findings, start=1):
        result = by_index.get(index, {})
        status = str(result.get("status", "unverified"))
        evidence = _escape_table(str(result.get("evidence", ""))) or "-"
        source_index = result.get("source", 0)
        try:
            source_index = int(source_index)
        except (TypeError, ValueError):
            source_index = 0
        if source_index > 0:
            source_cell = f"[{source_index}]"
        else:
            source_cell = "-"
        rows.append(f"| {index} | {status} | {evidence} | {source_cell} |")

    verification_section = (
        "## Source Verification\n"
        "Automatic check of each key finding against the extracted source text. "
        "Unsupported findings were replaced rather than kept as claims.\n\n"
        "| # | Status | Evidence | Source |\n"
        "|---|--------|----------|--------|\n"
        + "\n".join(rows)
        + "\n"
    )

    verification_pattern = re.compile(
        r"^##\s+Source Verification\s*$(.*?)(?=^##\s+|\Z)",
        re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    if verification_pattern.search(markdown):
        markdown = verification_pattern.sub(verification_section + "\n", markdown, count=1)
    else:
        conclusion = re.search(
            r"^##\s+Short Conclusion\s*$", markdown, re.MULTILINE | re.IGNORECASE
        )
        if conclusion:
            markdown = (
                markdown[: conclusion.start()].rstrip()
                + "\n\n"
                + verification_section
                + "\n"
                + markdown[conclusion.start() :]
            )
        else:
            markdown = markdown.rstrip() + "\n\n" + verification_section
    return markdown.rstrip() + "\n"


def verify_report(
    client: LLMClient,
    topic: str,
    markdown: str,
    pages: list[dict[str, Any]],
    logger: Any = None,
) -> tuple[str, list[dict[str, Any]]]:
    findings = extract_findings(markdown)
    if not findings:
        _warn(logger, "No numbered findings found; source verification skipped")
        return markdown, []
    if len(findings) != 5:
        _warn(logger, f"Expected 5 findings for verification, found {len(findings)}")
    results = verify_findings(client, findings, pages, logger)
    verified = apply_verification(markdown, findings, results)
    verified = ensure_source_urls(verified, pages)
    return verified, results
