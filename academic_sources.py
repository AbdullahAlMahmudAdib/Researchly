#!/usr/bin/env python3
"""Academic source connectors: OpenAlex, Crossref, arXiv, Semantic Scholar, Unpaywall.

All connectors use public HTTP APIs with the Python standard library. Each
connector is isolated: a failing API returns an empty list and logs a warning.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from typing import Any

USER_AGENT = "AIResearchAssistant/2.0 (local research bridge; mailto:research@example.invalid)"
DEFAULT_TIMEOUT = 15


def _log(logger: Any, message: str) -> None:
    if logger is not None and hasattr(logger, "info"):
        logger.info(message)
    else:
        print(f"  -> {message}", flush=True)


def _warn(logger: Any, message: str) -> None:
    if logger is not None and hasattr(logger, "warning"):
        logger.warning(message)
    else:
        print(f"  !! {message}", flush=True)


def _http_get(url: str, timeout: float = DEFAULT_TIMEOUT) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/atom+xml, */*"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _http_json(url: str, timeout: float = DEFAULT_TIMEOUT) -> Any:
    return json.loads(_http_get(url, timeout).decode("utf-8", "replace"))


def _clean(text: Any, limit: int = 3000) -> str:
    value = re.sub(r"<[^>]+>", " ", str(text or ""))
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit]


def _date_from_year(value: Any) -> str:
    if isinstance(value, int):
        return f"{value:04d}-01-01"
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}", text):
        return f"{text}-01-01"
    return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else ""


def reconstruct_openalex_abstract(index: Any) -> str:
    if not isinstance(index, dict):
        return ""
    positions: list[tuple[int, str]] = []
    for word, locations in index.items():
        if not isinstance(locations, list):
            continue
        for location in locations:
            if isinstance(location, int):
                positions.append((location, str(word)))
    positions.sort(key=lambda item: item[0])
    return _clean(" ".join(word for _pos, word in positions))


def parse_openalex_work(work: dict[str, Any]) -> dict[str, Any]:
    authors = []
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author") or {}
        name = str(author.get("display_name") or "").strip()
        if name:
            authors.append(name)
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    oa = work.get("open_access") or {}
    best_oa = work.get("best_oa_location") or {}
    doi = str(work.get("doi") or "").replace("https://doi.org/", "").strip()
    year = work.get("publication_year")
    url = str(location.get("landing_page_url") or work.get("id") or (f"https://doi.org/{doi}" if doi else ""))
    return {
        "title": _clean(work.get("title") or work.get("display_name") or "Untitled", 400),
        "url": url,
        "doi": doi,
        "authors": authors[:20],
        "venue": _clean(source.get("display_name") or "", 200),
        "year": int(year) if isinstance(year, int) else None,
        "published_date": _date_from_year(work.get("publication_date") or year),
        "citation_count": int(work.get("cited_by_count") or 0),
        "abstract": reconstruct_openalex_abstract(work.get("abstract_inverted_index")),
        "pdf_url": str(best_oa.get("pdf_url") or oa.get("oa_url") or ""),
        "source_type": "academic",
        "api_source": "openalex",
        "openalex_id": str(work.get("id") or "").rsplit("/", 1)[-1],
    }


def search_openalex(query: str, limit: int = 5, date_from: str = "", date_to: str = "") -> list[dict[str, Any]]:
    params = {
        "search": query,
        "per-page": str(max(1, min(25, limit))),
        "select": (
            "id,doi,title,display_name,authorships,publication_year,publication_date,"
            "primary_location,best_oa_location,open_access,cited_by_count,abstract_inverted_index"
        ),
    }
    filters = []
    if date_from:
        filters.append(f"from_publication_date:{date_from}")
    if date_to:
        filters.append(f"to_publication_date:{date_to}")
    if filters:
        params["filter"] = ",".join(filters)
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    data = _http_json(url)
    return [parse_openalex_work(item) for item in (data.get("results") or []) if isinstance(item, dict)]


def parse_crossref_item(item: dict[str, Any]) -> dict[str, Any]:
    authors = []
    for author in item.get("author") or []:
        if not isinstance(author, dict):
            continue
        name = " ".join(part for part in (str(author.get("given") or "").strip(), str(author.get("family") or "").strip()) if part)
        if name:
            authors.append(name)
    titles = item.get("title") or []
    containers = item.get("container-title") or []
    issued = (item.get("issued") or {}).get("date-parts") or [[None]]
    year = issued[0][0] if issued and isinstance(issued[0], list) and issued[0] else None
    links = item.get("link") or []
    pdf_url = ""
    for link in links:
        if isinstance(link, dict) and "pdf" in str(link.get("content-type") or "").lower():
            pdf_url = str(link.get("URL") or "")
            break
    doi = str(item.get("DOI") or "").strip()
    url = str(item.get("URL") or (f"https://doi.org/{doi}" if doi else ""))
    return {
        "title": _clean(titles[0] if isinstance(titles, list) and titles else "Untitled", 400),
        "url": url,
        "doi": doi,
        "authors": authors[:20],
        "venue": _clean(containers[0] if isinstance(containers, list) and containers else "", 200),
        "year": int(year) if isinstance(year, int) else None,
        "published_date": _date_from_year(year),
        "citation_count": int(item.get("is-referenced-by-count") or 0),
        "abstract": _clean(item.get("abstract") or ""),
        "pdf_url": pdf_url,
        "source_type": "academic",
        "api_source": "crossref",
    }


def search_crossref(query: str, limit: int = 5, date_from: str = "", date_to: str = "") -> list[dict[str, Any]]:
    params: dict[str, str] = {
        "query": query,
        "rows": str(max(1, min(25, limit))),
        "select": "DOI,title,author,container-title,issued,is-referenced-by-count,URL,abstract,link",
    }
    filters = []
    if date_from:
        filters.append(f"from-pub-date:{date_from}")
    if date_to:
        filters.append(f"until-pub-date:{date_to}")
    if filters:
        params["filter"] = ",".join(filters)
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
    data = _http_json(url)
    items = ((data.get("message") or {}).get("items") or []) if isinstance(data, dict) else []
    return [parse_crossref_item(item) for item in items if isinstance(item, dict)]


def parse_arxiv_feed(xml_text: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return records
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("atom:entry", ns):
        title = _clean(entry.findtext("atom:title", default="", namespaces=ns), 400) or "Untitled"
        summary = _clean(entry.findtext("atom:summary", default="", namespaces=ns), 3000)
        published = _clean(entry.findtext("atom:published", default="", namespaces=ns), 30)
        authors = [
            _clean(author.findtext("atom:name", default="", namespaces=ns), 120)
            for author in entry.findall("atom:author", ns)
        ]
        url = ""
        pdf_url = ""
        for link in entry.findall("atom:link", ns):
            href = str(link.get("href") or "")
            if link.get("title") == "pdf" or link.get("type") == "application/pdf":
                pdf_url = href
            if link.get("rel") == "alternate" and href:
                url = href
        if not url:
            url = _clean(entry.findtext("atom:id", default="", namespaces=ns), 500)
        doi = ""
        match = re.search(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", url + " " + summary)
        if match:
            doi = match.group(0)
        records.append(
            {
                "title": title,
                "url": url,
                "doi": doi,
                "authors": [author for author in authors if author][:20],
                "venue": "arXiv",
                "year": int(published[:4]) if published[:4].isdigit() else None,
                "published_date": published[:10],
                "citation_count": 0,
                "abstract": summary,
                "pdf_url": pdf_url,
                "source_type": "academic",
                "api_source": "arxiv",
            }
        )
    return records


def search_arxiv(query: str, limit: int = 5, date_from: str = "", date_to: str = "") -> list[dict[str, Any]]:
    search_query = f"all:{query}"
    if date_from or date_to:
        start = (date_from or "1991-01-01").replace("-", "")
        end = (date_to or datetime.now(UTC).date().isoformat()).replace("-", "")
        search_query += f" AND submittedDate:[{start} TO {end}]"
    params = {
        "search_query": search_query,
        "start": "0",
        "max_results": str(max(1, min(25, limit))),
        "sortBy": "relevance",
    }
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)
    return parse_arxiv_feed(_http_get(url).decode("utf-8", "replace"))


def parse_semantic_scholar_paper(paper: dict[str, Any]) -> dict[str, Any]:
    authors = [
        str(author.get("name") or "").strip()
        for author in (paper.get("authors") or [])
        if isinstance(author, dict) and author.get("name")
    ]
    external = paper.get("externalIds") or {}
    oa = paper.get("openAccessPdf") or {}
    year = paper.get("year")
    doi = str(external.get("DOI") or "")
    url = str(paper.get("url") or (f"https://doi.org/{doi}" if doi else ""))
    return {
        "title": _clean(paper.get("title") or "Untitled", 400),
        "url": url,
        "doi": doi,
        "authors": authors[:20],
        "venue": _clean(paper.get("venue") or "", 200),
        "year": int(year) if isinstance(year, int) else None,
        "published_date": _date_from_year(year),
        "citation_count": int(paper.get("citationCount") or 0),
        "abstract": _clean(paper.get("abstract") or ""),
        "pdf_url": str(oa.get("url") or ""),
        "source_type": "academic",
        "api_source": "semantic_scholar",
    }


def search_semantic_scholar(query: str, limit: int = 5, date_from: str = "", date_to: str = "") -> list[dict[str, Any]]:
    params = {
        "query": query,
        "limit": str(max(1, min(20, limit))),
        "fields": "title,abstract,year,authors,venue,citationCount,externalIds,openAccessPdf,url",
    }
    if date_from or date_to:
        params["year"] = f"{(date_from or '1900')[:4]}-{(date_to or '2099')[:4]}"
    url = "https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode(params)
    data = _http_json(url)
    return [
        parse_semantic_scholar_paper(item)
        for item in (data.get("data") or [])
        if isinstance(item, dict)
    ]


def enrich_unpaywall(record: dict[str, Any], email: str, timeout: float = 12) -> dict[str, Any]:
    doi = str(record.get("doi") or "").strip()
    if not doi or not email:
        return record
    url = f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi, safe='')}?email={urllib.parse.quote(email)}"
    data = _http_json(url, timeout=timeout)
    best = data.get("best_oa_location") if isinstance(data, dict) else None
    if isinstance(best, dict):
        pdf = best.get("url_for_pdf") or best.get("url")
        if pdf:
            record = dict(record)
            record["pdf_url"] = str(pdf)
    return record


def _title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def dedupe_academic_records(records: list[dict[str, Any]], limit: int = 12) -> list[dict[str, Any]]:
    seen_dois: set[str] = set()
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    result: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict) or not record.get("title"):
            continue
        doi = str(record.get("doi") or "").lower().strip()
        url = str(record.get("url") or "").strip().lower().rstrip("/")
        title = _title_key(str(record.get("title") or ""))
        if (doi and doi in seen_dois) or (url and url in seen_urls) or (title and title in seen_titles):
            continue
        if doi:
            seen_dois.add(doi)
        if url:
            seen_urls.add(url)
        if title:
            seen_titles.add(title)
        result.append(record)
        if len(result) >= limit:
            break
    return result


def expand_citation_graph(
    records: list[dict[str, Any]],
    *,
    top_k: int = 2,
    per_paper: int = 3,
    timeout: float = 12,
    logger: Any = None,
) -> list[dict[str, Any]]:
    """Fetch cited-by works from OpenAlex for top-cited papers (bounded)."""
    expanded: list[dict[str, Any]] = []
    ranked = sorted(
        [record for record in records if record.get("openalex_id")],
        key=lambda record: int(record.get("citation_count") or 0),
        reverse=True,
    )[: max(0, top_k)]
    for record in ranked:
        openalex_id = str(record.get("openalex_id") or "")
        if not openalex_id:
            continue
        params = {
            "filter": f"cites:{openalex_id}",
            "per-page": str(max(1, min(10, per_paper))),
            "sort": "cited_by_count:desc",
            "select": "id,doi,title,authorships,publication_year,primary_location,best_oa_location,open_access,cited_by_count,abstract_inverted_index",
        }
        try:
            data = _http_json("https://api.openalex.org/works?" + urllib.parse.urlencode(params), timeout=timeout)
            for item in data.get("results") or []:
                if isinstance(item, dict):
                    parsed = parse_openalex_work(item)
                    parsed["citation_relation"] = f"cites:{record.get('doi') or openalex_id}"
                    expanded.append(parsed)
        except Exception as exc:  # noqa: BLE001 - optional enrichment
            _warn(logger, f"Citation expansion lookup failed for {openalex_id}: {str(exc)[:120]}")
            continue
    return expanded


def search_academic_sources(
    topic: str,
    queries: list[str],
    *,
    max_results: int = 8,
    concurrency: int = 4,
    date_from: str = "",
    date_to: str = "",
    citation_expansion_k: int = 1,
    cache: Any = None,
    logger: Any = None,
) -> list[dict[str, Any]]:
    """Run academic connectors in parallel with per-task error isolation."""
    clean_queries = [q for q in (queries or []) if str(q or "").strip()][:3]
    if not clean_queries:
        return []
    providers = [
        ("openalex", search_openalex),
        ("crossref", search_crossref),
        ("arxiv", search_arxiv),
        ("semantic_scholar", search_semantic_scholar),
    ]
    tasks: list[tuple[str, str, Any]] = []
    for query in clean_queries:
        for name, function in providers:
            tasks.append((name, query, function))
    collected: list[dict[str, Any]] = []

    def run_task(name: str, query: str, function: Any) -> list[dict[str, Any]]:
        cache_key = f"{name}|{query}|{max_results}|{date_from}|{date_to}"
        if cache is not None:
            cached = cache.get("academic", cache_key)
            if isinstance(cached, list):
                return cached
        records = function(query, limit=max_results, date_from=date_from, date_to=date_to)
        records = [item for item in records if isinstance(item, dict)]
        if cache is not None:
            cache.set("academic", cache_key, records)
        return records

    workers = max(1, min(8, int(concurrency or 1)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(run_task, name, query, function): (name, query)
            for name, query, function in tasks
        }
        for future in as_completed(futures):
            name, query = futures[future]
            try:
                rows = future.result()
                collected.extend(rows)
                _log(logger, f"Academic [{name}] '{query[:60]}': {len(rows)} result(s)")
            except Exception as exc:  # noqa: BLE001 - one provider/query must not kill the run
                _warn(logger, f"Academic [{name}] failed for {query[:60]!r}: {str(exc)[:160]}")
    records = dedupe_academic_records(collected, limit=max_results)
    if citation_expansion_k > 0 and records:
        try:
            extra = expand_citation_graph(records, top_k=citation_expansion_k, per_paper=2, logger=logger)
            records = dedupe_academic_records(records + extra, limit=max_results + citation_expansion_k * 2)
        except Exception as exc:  # noqa: BLE001 - optional
            _warn(logger, f"Citation graph expansion skipped: {str(exc)[:160]}")
    email = os.environ.get("UNPAYWALL_EMAIL", "").strip()
    if email and records:
        for index, record in enumerate(records[:3]):
            if record.get("doi") and not record.get("pdf_url"):
                try:
                    records[index] = enrich_unpaywall(record, email)
                except Exception as exc:  # noqa: BLE001 - optional enrichment
                    _warn(logger, f"Unpaywall lookup skipped for {record.get('doi')}: {str(exc)[:120]}")
    return records[: max_results + citation_expansion_k * 2]


def academic_record_to_candidate(record: dict[str, Any]) -> dict[str, Any]:
    url = str(record.get("url") or (f"https://doi.org/{record['doi']}" if record.get("doi") else record.get("pdf_url") or ""))
    abstract = str(record.get("abstract") or "")
    return {
        "title": str(record.get("title") or "Untitled academic source"),
        "url": url,
        "snippet": abstract[:300],
        "source_type": "academic",
        "academic": record,
        "query": "",
        "engine": f"academic:{record.get('api_source') or 'unknown'}",
    }


def academic_record_to_page(record: dict[str, Any]) -> dict[str, Any]:
    authors = ", ".join(record.get("authors") or []) or "Unknown authors"
    parts = [
        f"{record.get('title') or 'Untitled'}",
        f"Authors: {authors}",
        f"Venue: {record.get('venue') or 'unknown'}; Year: {record.get('year') or 'unknown'}",
    ]
    if record.get("doi"):
        parts.append(f"DOI: {record['doi']}")
    if record.get("citation_count") is not None:
        parts.append(f"Citations: {record['citation_count']}")
    if record.get("abstract"):
        parts.append(f"Abstract: {record['abstract']}")
    if record.get("pdf_url"):
        parts.append(f"Open-access PDF: {record['pdf_url']}")
    text = "\n\n".join(parts)
    return {
        "title": str(record.get("title") or "Untitled academic source")[:300],
        "url": str(record.get("url") or (f"https://doi.org/{record['doi']}" if record.get("doi") else record.get("pdf_url") or "")),
        "text": text,
        "abstract": record.get("abstract") or "",
        "doi": record.get("doi") or "",
        "authors": record.get("authors") or [],
        "venue": record.get("venue") or "",
        "year": record.get("year"),
        "published_date": record.get("published_date") or "",
        "citation_count": record.get("citation_count") or 0,
        "pdf_url": record.get("pdf_url") or "",
        "source_type": "academic",
        "api_source": record.get("api_source") or "",
        "citation_relation": record.get("citation_relation") or "",
    }
