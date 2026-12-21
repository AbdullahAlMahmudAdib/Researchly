#!/usr/bin/env python3
"""Deterministic source metadata and quality signals.

These signals help choose what to read and how to describe a source.  They are
not factual proof: a high-authority domain can still publish a wrong statement,
and a low-authority domain can publish a correct primary observation.
"""
from __future__ import annotations

import hashlib
import re
import urllib.parse
from datetime import UTC, datetime
from typing import Any

PRIMARY_DOMAINS = {
    "modelcontextprotocol.io",
    "www.w3.org",
    "w3.org",
    "ietf.org",
    "www.ietf.org",
    "arxiv.org",
    "pubmed.ncbi.nlm.nih.gov",
    "ncbi.nlm.nih.gov",
    "who.int",
    "www.who.int",
    "un.org",
    "worldbank.org",
    "imf.org",
    "oecd.org",
    "europa.eu",
    "nist.gov",
}
HIGH_AUTHORITY_DOMAINS = {
    **{domain: 9.0 for domain in PRIMARY_DOMAINS},
    "nature.com": 9.0,
    "science.org": 9.0,
    "ieee.org": 8.5,
    "acm.org": 8.5,
    "nih.gov": 9.0,
    "cdc.gov": 9.0,
    "reuters.com": 8.0,
    "apnews.com": 8.0,
    "bbc.com": 7.5,
    "bbc.co.uk": 7.5,
    "wikipedia.org": 5.5,
}
SECONDARY_DOMAINS = {
    "wikipedia.org",
    "britannica.com",
    "medium.com",
    "dev.to",
    "substack.com",
    "reddit.com",
    "news.ycombinator.com",
}
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
WORD_RE = re.compile(r"[a-z0-9][a-z0-9+.#-]*")
ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
MONTH_DATE_RE = re.compile(
    r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})\b",
    re.IGNORECASE,
)
AUTHOR_RE = re.compile(r"\bBy\s+([A-Z][A-Za-z .'\-]{2,70})", re.IGNORECASE)

def normalize_for_match(text: str) -> str:
    text = (text or "").lower().replace("\u2019", "'")
    text = re.sub(r"\[\d+\]", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()

def tokenize(text: str) -> set[str]:
    return {word for word in WORD_RE.findall((text or "").lower()) if len(word) > 2}

def domain_of(url: str) -> str:
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return host.removeprefix("www.")

def canonical_url(url: str) -> str:
    parts = urllib.parse.urlsplit((url or "").strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    return urllib.parse.urlunsplit((parts.scheme or "https", host, parts.path.rstrip("/"), parts.query, ""))

def parse_date(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    match = ISO_DATE_RE.search(text)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=UTC).date().isoformat()
        except ValueError:
            return None
    match = MONTH_DATE_RE.search(text)
    if match:
        try:
            month = MONTHS[match.group(1).lower()]
            return datetime(int(match.group(3)), month, int(match.group(2)), tzinfo=UTC).date().isoformat()
        except ValueError:
            return None
    return None

def extract_published_date(text: str, title: str = "") -> str | None:
    head = (text or "")[:4000]
    for pattern in (
        r"(?:published|updated|last updated|date)\s*[:\-]?\s*([^\n]{4,40})",
        r"\b(20\d{2}-\d{2}-\d{2})\b",
    ):
        match = re.search(pattern, head, re.IGNORECASE)
        if match:
            parsed = parse_date(match.group(1))
            if parsed:
                return parsed
    parsed = parse_date(title)
    if parsed:
        return parsed
    return parse_date(head[:800])

def extract_author(text: str) -> str:
    match = AUTHOR_RE.search((text or "")[:3000])
    if not match:
        return ""
    author = re.sub(r"\s+", " ", match.group(1)).strip(" .,-")
    return author[:120]

def authority_score(url: str) -> float:
    domain = domain_of(url)
    for known, score in HIGH_AUTHORITY_DOMAINS.items():
        known = known.removeprefix("www.")
        if domain == known or domain.endswith("." + known):
            return score
    if domain.endswith((".gov", ".mil")):
        return 9.0
    if domain.endswith((".edu", ".ac.uk")):
        return 8.0
    if domain.endswith(".org"):
        return 6.0
    return 5.0

def source_type(url: str, title: str = "", text: str = "") -> str:
    domain = domain_of(url)
    if any(domain == known.removeprefix("www.") or domain.endswith("." + known.removeprefix("www.")) for known in PRIMARY_DOMAINS):
        return "primary"
    if domain.endswith((".gov", ".mil", ".edu")):
        return "primary"
    if domain in SECONDARY_DOMAINS or any(domain.endswith("." + item) for item in SECONDARY_DOMAINS):
        return "secondary"
    lowered = f"{title} {text[:500]}".lower()
    if any(marker in lowered for marker in ("specification", "official documentation", "standards document")):
        return "primary"
    if any(marker in lowered for marker in ("news", "blog", "opinion", "review")):
        return "secondary"
    return "unknown"

def relevance_score(topic: str, text: str) -> float:
    query = tokenize(topic)
    if not query:
        return 0.0
    words = tokenize(text)
    if not words:
        return 0.0
    return round(min(1.0, len(query & words) / len(query)), 4)

def recency_score(published_date: str | None, now: datetime | None = None) -> float:
    if not published_date:
        return 0.5
    try:
        published = datetime.fromisoformat(published_date).date()
    except ValueError:
        return 0.5
    age_days = ((now or datetime.now(UTC)).date() - published).days
    if age_days <= 365:
        return 1.0
    if age_days <= 730:
        return 0.8
    if age_days <= 1825:
        return 0.55
    return 0.3

def evidence_quality_score(text: str) -> float:
    body = (text or "").strip()
    if not body:
        return 0.0
    sentences = [part for part in re.split(r"(?<=[.!?])\s+", body) if len(part.strip()) > 30]
    numbers = len(re.findall(r"\b\d+(?:\.\d+)?%?\b", body))
    headings = len(re.findall(r"^#{1,4}\s+", body, re.MULTILINE))
    length_score = min(1.0, len(body) / 2500)
    sentence_score = min(1.0, len(sentences) / 8)
    detail_score = min(1.0, numbers / 8)
    structure_score = min(1.0, headings / 4)
    challenge = any(marker in body.lower()[:1200] for marker in ("verify you are human", "enable javascript", "checking your browser"))
    score = 0.45 * length_score + 0.3 * sentence_score + 0.15 * detail_score + 0.1 * structure_score
    if challenge:
        score *= 0.2
    return round(score, 4)

def content_signature(text: str, size: int = 6) -> str:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    shingles = {" ".join(words[index:index + size]) for index in range(max(0, len(words) - size + 1))}
    if not shingles:
        return hashlib.sha256(normalize_for_match(text).encode("utf-8")).hexdigest()[:20]
    digest = hashlib.sha256("\n".join(sorted(shingles)[:2000]).encode("utf-8")).hexdigest()
    return digest[:20]

def evaluate_source(page: dict[str, Any], topic: str) -> dict[str, Any]:
    evaluated = dict(page)
    text = str(evaluated.get("text") or "")
    title = str(evaluated.get("title") or "")
    url = str(evaluated.get("url") or "")
    evaluated["domain"] = domain_of(url)
    evaluated["canonical_url"] = canonical_url(url)
    evaluated["published_date"] = evaluated.get("published_date") or extract_published_date(text, title)
    evaluated["author"] = evaluated.get("author") or extract_author(text)
    evaluated["source_type"] = evaluated.get("source_type") or source_type(url, title, text)
    evaluated["authority_score"] = round(authority_score(url), 2)
    evaluated["relevance_score"] = relevance_score(topic, f"{title} {text[:4000]}")
    evaluated["recency_score"] = recency_score(evaluated.get("published_date"))
    evaluated["evidence_quality"] = evidence_quality_score(text)
    evaluated["content_signature"] = content_signature(text)
    evaluated["independence_group"] = evaluated["domain"] or evaluated["content_signature"]
    return evaluated

def candidate_score(topic: str, candidate: dict[str, Any]) -> float:
    url = str(candidate.get("url") or "")
    text = f"{candidate.get('title') or ''} {candidate.get('snippet') or ''}"
    authority = authority_score(url)
    relevance = relevance_score(topic, text)
    primary_bonus = 1.0 if source_type(url, str(candidate.get("title") or ""), text) == "primary" else 0.0
    return round(authority * 0.45 + relevance * 0.45 + primary_bonus, 4)

def rank_candidates(topic: str, candidates: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    scored = [(candidate_score(topic, item), index, item) for index, item in enumerate(candidates)]
    scored.sort(key=lambda row: (-row[0], row[1]))
    result: list[dict[str, Any]] = []
    per_domain: dict[str, int] = {}
    for score, _index, item in scored:
        domain = domain_of(str(item.get("url") or ""))
        if per_domain.get(domain, 0) >= 2:
            continue
        copy = dict(item)
        copy["candidate_score"] = score
        result.append(copy)
        per_domain[domain] = per_domain.get(domain, 0) + 1
        if len(result) >= limit:
            break
    return result

def select_new_candidates(
    topic: str,
    candidates: list[dict[str, Any]],
    *,
    selected_urls: set[str],
    limit: int,
) -> list[dict[str, Any]]:
    fresh = [item for item in candidates if canonical_url(str(item.get("url") or "")) not in selected_urls]
    return rank_candidates(topic, fresh, limit)

def deduplicate_pages(pages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    seen_urls: set[str] = set()
    seen_signatures: set[str] = set()
    unique: list[dict[str, Any]] = []
    dropped: list[str] = []
    for page in pages:
        url = canonical_url(str(page.get("url") or ""))
        signature = str(page.get("content_signature") or content_signature(str(page.get("text") or "")))
        if url in seen_urls or signature in seen_signatures:
            dropped.append(str(page.get("url") or ""))
            continue
        seen_urls.add(url)
        seen_signatures.add(signature)
        unique.append(page)
    return unique, dropped

def independent_domain_count(pages: list[dict[str, Any]]) -> int:
    return len({domain_of(str(page.get("url") or "")) for page in pages if page.get("url")})
