#!/usr/bin/env python3
"""Playwright MCP browser automation for search and webpage extraction."""
from __future__ import annotations

import json
import os
import re
import shlex
import time
import urllib.parse
from typing import Any, Self

from mcp_client import MCPError, StdioMCPClient

DEFAULT_MCP_CMD = "npx -y @playwright/mcp@0.0.84 --headless --isolated"
PLAYWRIGHT_MCP_CMD = shlex.split(os.environ.get("PLAYWRIGHT_MCP_CMD", DEFAULT_MCP_CMD))
MAX_CANDIDATES = 12
MAX_PAGES = 3
MAX_PAGE_ATTEMPTS = 8
MAX_PAGE_CHARS = 7000
MIN_PAGE_CHARS = 300

BLOCKED_DOMAINS = (
    "priv.au",
    "marginalia.nu",
    "bing.com",
    "duckduckgo.com",
    "google.com",
    "search.yahoo.com",
    "youtube.com",
)
BLOCKED_EXTENSIONS = (".pdf", ".zip", ".rar", ".7z", ".mp4", ".mp3", ".exe", ".dmg", ".iso")
BLOCKED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}

SEARCH_ENGINES: list[dict[str, str]] = [
    {
        "name": "SearXNG (priv.au)",
        "url": "https://priv.au/search?q={query}",
        "body": r"""
const results = [];
for (const el of document.querySelectorAll('article.result')) {
  const anchor = el.querySelector('h3 a') || el.querySelector('a.url_header') || el.querySelector('a[href^="http"]');
  const heading = el.querySelector('h3, .result_header');
  const snippet = el.querySelector('.content, p');
  const url = anchor ? anchor.href : '';
  if (!url || !url.startsWith('http')) continue;
  results.push({
    title: (heading ? heading.innerText : (anchor.innerText || '')).trim(),
    url: url,
    snippet: (snippet ? snippet.innerText : '').trim().replace(/\s+/g, ' ')
  });
  if (results.length >= 10) break;
}
return { results };
""",
    },
    {
        "name": "Marginalia",
        "url": "https://search.marginalia.nu/search?query={query}",
        "body": r"""
const results = [];
const seen = new Set();
for (const a of document.querySelectorAll('a[href^="http"]')) {
  const url = a.href.split('#')[0];
  const title = (a.innerText || '').replace(/\s+/g, ' ').trim();
  if (!url || seen.has(url)) continue;
  if (url.includes('marginalia.nu') || url.includes('github.com/MarginaliaSearch')) continue;
  if (title.length < 12 || title === url) continue;
  seen.add(url);
  const box = a.closest('div, article, section');
  results.push({
    title: title,
    url: url,
    snippet: box ? box.innerText.replace(/\s+/g, ' ').trim().slice(0, 220) : ''
  });
  if (results.length >= 10) break;
}
return { results };
""",
    },
    {
        "name": "Bing",
        "url": "https://www.bing.com/search?q={query}&cc=us&setlang=en-US",
        "body": r"""
const results = [];
for (const li of document.querySelectorAll('#b_results li.b_algo')) {
  const a = li.querySelector('h2 a');
  if (!a) continue;
  let url = a.href;
  try {
    const parsed = new URL(url);
    if (parsed.hostname.endsWith('bing.com') && parsed.pathname.startsWith('/ck/')) {
      const u = parsed.searchParams.get('u') || '';
      if (u.startsWith('a1')) {
        const b64 = u.slice(2).replace(/-/g, '+').replace(/_/g, '/');
        const padded = b64 + '='.repeat((4 - (b64.length % 4)) % 4);
        url = atob(padded);
      }
    }
  } catch (e) {}
  const snippet = li.querySelector('.b_caption p, .b_lineclamp2, .b_lineclamp3');
  results.push({
    title: (a.innerText || '').trim(),
    url: url,
    snippet: snippet ? snippet.innerText.trim().replace(/\s+/g, ' ') : ''
  });
  if (results.length >= 10) break;
}
return { results };
""",
    },
]

PAGE_TEXT_BODY = r"""
const nodes = [...document.querySelectorAll('article, main, [role="main"]')];
let best = document.body;
if (nodes.length) {
  best = nodes.reduce((a, b) => ((b.innerText || '').length > (a.innerText || '').length ? b : a), nodes[0]);
  if ((best.innerText || '').trim().length < 500) best = document.body;
}
const raw = (best && best.innerText) ? best.innerText : '';
const text = raw
  .replace(/\r/g, '')
  .replace(/\n{3,}/g, '\n\n')
  .replace(/[ \t]+/g, ' ')
  .trim();
return {
  title: document.title || '',
  url: location.href || '',
  text: text.slice(0, __MAX_CHARS__)
};
""".replace("__MAX_CHARS__", str(MAX_PAGE_CHARS))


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


def extract_playwright_json(result_text: str) -> Any:
    """Parse JSON emitted by browser_evaluate via JSON.stringify."""
    text = result_text or ""
    if "### Error" in text and "### Result" not in text:
        raise MCPError("Playwright tool error: " + text[:400])
    marker = "### Result"
    if marker in text:
        payload = text.split(marker, 1)[1].lstrip()
        cut = payload.find("\n### Ran Playwright code")
        if cut != -1:
            payload = payload[:cut]
    else:
        payload = text.strip()
    payload = payload.strip()
    if not payload:
        raise ValueError("Empty Playwright evaluate result")
    try:
        value, _ = json.JSONDecoder().raw_decode(payload)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Could not parse Playwright JSON result: {payload[:160]!r}") from exc
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


class BrowserSession:
    """Owns one Playwright MCP server process and browser context."""

    def __init__(self, logger: Any = None, command: list[str] | None = None):
        self.logger = logger
        self.client = StdioMCPClient(command or PLAYWRIGHT_MCP_CMD)
        try:
            self.client.initialize(timeout=90)
            tool_names = {tool.get("name") for tool in self.client.list_tools(timeout=30)}
            missing = {"browser_navigate", "browser_evaluate"} - tool_names
            if missing:
                raise MCPError(f"Playwright MCP is missing tools: {sorted(missing)}")
        except Exception:
            self.client.close()
            raise

    def navigate(self, url: str, timeout: float = 60) -> str:
        text = self.client.call_tool("browser_navigate", {"url": url}, timeout=timeout)
        if re.search(r"^### Error", text.strip()):
            raise MCPError(f"Navigation failed for {url}: {text[:300]}")
        return text

    def evaluate_json(self, body: str, timeout: float = 60) -> Any:
        script = (
            "() => {\n"
            "  const __result = (() => {\n"
            f"{body}\n"
            "  })();\n"
            "  return JSON.stringify(__result);\n"
            "}"
        )
        text = self.client.call_tool("browser_evaluate", {"function": script}, timeout=timeout)
        return extract_playwright_json(text)

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def candidate_key(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    host = host.removeprefix("www.")
    return f"{parts.scheme}://{host}{parts.path.rstrip('/')}"


def normalize_candidate(url: str, title: str = "", snippet: str = "", **extra: Any) -> dict[str, Any] | None:
    url = (url or "").strip()
    if not url:
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower()
    if host in BLOCKED_HOSTS:
        return None
    if any(host == blocked or host.endswith("." + blocked) for blocked in BLOCKED_DOMAINS):
        return None
    if parts.path.lower().endswith(BLOCKED_EXTENSIONS):
        return None
    clean_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
    return {
        "title": re.sub(r"\s+", " ", title or "").strip()[:200] or clean_url,
        "url": clean_url,
        "snippet": re.sub(r"\s+", " ", snippet or "").strip()[:300],
        **extra,
    }


def merge_candidates(existing: list[dict[str, Any]], incoming: list[dict[str, Any]], limit: int = MAX_CANDIDATES) -> int:
    seen = {candidate_key(item["url"]) for item in existing}
    added = 0
    for raw in incoming:
        if not isinstance(raw, dict):
            continue
        cand = normalize_candidate(
            str(raw.get("url", "")),
            str(raw.get("title", "")),
            str(raw.get("snippet", "")),
            query=raw.get("query", ""),
            engine=raw.get("engine", ""),
        )
        if cand is None:
            continue
        key = candidate_key(cand["url"])
        if key in seen:
            continue
        seen.add(key)
        existing.append(cand)
        added += 1
        if len(existing) >= limit:
            break
    return added


def search_with_engine(browser: BrowserSession, query: str, engine: dict[str, str]) -> list[dict[str, Any]]:
    url = engine["url"].format(query=urllib.parse.quote_plus(query))
    browser.navigate(url, timeout=50)
    time.sleep(0.8)
    data = browser.evaluate_json(engine["body"], timeout=45)
    if not isinstance(data, dict):
        return []
    rows = data.get("results", [])
    if not isinstance(rows, list):
        return []
    for row in rows:
        if isinstance(row, dict):
            row["query"] = query
            row["engine"] = engine["name"]
    return rows


def search_web(
    browser: BrowserSession,
    queries: list[str],
    *,
    logger: Any = None,
    limit: int = MAX_CANDIDATES,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for query in queries:
        if len(candidates) >= limit:
            break
        got_results = False
        for engine in SEARCH_ENGINES:
            if len(candidates) >= limit:
                break
            try:
                rows = search_with_engine(browser, query, engine)
            except Exception as exc:  # noqa: BLE001 - try the next engine
                _warn(logger, f"{engine['name']} search failed ({str(exc)[:140]}); trying next engine")
                continue
            if not rows:
                _warn(logger, f"{engine['name']} returned no results for: {query}")
                continue
            got_results = True
            added = merge_candidates(candidates, rows, limit=limit)
            _info(logger, f"Search [{query}] via {engine['name']}: {len(rows)} results, {added} new candidates")
            break
        if not got_results:
            _warn(logger, f"All search engines failed for query: {query}")
    if not candidates:
        raise RuntimeError("Web search failed: no usable candidates were returned by any engine.")
    _info(logger, f"Collected {len(candidates)} unique candidate pages")
    return candidates


def looks_like_challenge(text: str) -> bool:
    lowered = text.lower()[:1000]
    markers = ("just a moment", "enable javascript", "verify you are human", "checking your browser")
    return len(text) < 1200 and any(marker in lowered for marker in markers)


def fetch_pages(
    browser: BrowserSession,
    ordered_candidates: list[dict[str, Any]],
    *,
    logger: Any = None,
    max_pages: int = MAX_PAGES,
    max_attempts: int = MAX_PAGE_ATTEMPTS,
) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    visited: set[str] = set()
    attempts = 0
    for cand in ordered_candidates:
        if len(pages) >= max_pages or attempts >= max_attempts:
            break
        url = cand["url"]
        key = candidate_key(url)
        if key in visited:
            continue
        visited.add(key)
        attempts += 1
        try:
            browser.navigate(url, timeout=60)
            time.sleep(1.0)
            data = browser.evaluate_json(PAGE_TEXT_BODY, timeout=50)
            if not isinstance(data, dict):
                raise TypeError("Page extraction returned an unexpected shape")
            final_url = str(data.get("url") or url)
            if not final_url.startswith(("http://", "https://")):
                final_url = url
            title = str(data.get("title") or cand.get("title") or final_url).strip()
            text = str(data.get("text") or "").strip()
            if len(text) < MIN_PAGE_CHARS:
                _warn(logger, f"Skipped thin page ({len(text)} chars): {final_url}")
                continue
            if looks_like_challenge(text):
                _warn(logger, f"Skipped bot-challenge page: {final_url}")
                continue
            pages.append({"title": title[:200], "url": final_url, "text": text[:MAX_PAGE_CHARS]})
            _info(logger, f"Visited page {len(pages)}/{max_pages}: {title[:90]} ({len(text)} chars) — {final_url}")
        except Exception as exc:  # noqa: BLE001 - keep trying backup candidates
            _warn(logger, f"Could not read {url}: {str(exc)[:160]}")
            continue
    if not pages:
        raise RuntimeError("No webpage content could be extracted from the candidate URLs.")
    if len(pages) < max_pages:
        _warn(logger, f"Only {len(pages)} of {max_pages} pages were successfully extracted")
    return pages
