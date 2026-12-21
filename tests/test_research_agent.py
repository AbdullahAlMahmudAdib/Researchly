"""Unit tests for pure helper functions (no network or browser needed)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core import (
    ensure_source_urls,
    extract_json,
    parse_router_body,
    slugify,
    validate_report,
)
from browser_tools import (
    candidate_key,
    extract_playwright_json,
    merge_candidates,
    normalize_candidate,
)


class CoreHelperTests(unittest.TestCase):
    def test_extract_json_plain_fenced_and_prefixed(self) -> None:
        self.assertEqual(extract_json('{"queries": ["a"]}'), {"queries": ["a"]})
        self.assertEqual(
            extract_json('Here is the plan:\n```json\n{"selected": [1, 2, 3]}\n```'),
            {"selected": [1, 2, 3]},
        )
        self.assertEqual(
            extract_json('Sure, output: [1, 2, 3] done'),
            [1, 2, 3],
        )

    def test_parse_router_body_handles_trailing_data(self) -> None:
        body = '{"choices":[{"message":{"content":"PONG"}}]} {"extra": 1}'
        self.assertEqual(parse_router_body(body)["choices"][0]["message"]["content"], "PONG")

    def test_parse_router_body_handles_sse(self) -> None:
        body = (
            'data: {"choices":[{"delta":{"content":"PO"}}]}\n'
            'data: {"choices":[{"delta":{"content":"NG"}}]}\n'
            "data: [DONE]\n"
        )
        self.assertEqual(parse_router_body(body)["choices"][0]["message"]["content"], "PONG")

    def test_slugify(self) -> None:
        self.assertEqual(slugify("What is Model Context Protocol (MCP)?"), "what-is-model-context-protocol-mcp")
        self.assertEqual(slugify("!!!"), "report")


class ReportValidationTests(unittest.TestCase):
    pages: ClassVar[list[dict[str, str]]] = [
        {"title": "Source One", "url": "https://one.example/a"},
        {"title": "Source Two", "url": "https://two.example/b"},
    ]

    def valid_markdown(self) -> str:
        return (
            "# Research Report: Example\n\n"
            "## Topic Overview\nOverview text.\n\n"
            "## 5 Key Findings\n1. A\n2. B\n3. C\n4. D\n5. E\n\n"
            "## Important Facts\n- Fact one.\n\n"
            "## Source URLs\n- [wrong](https://wrong.example)\n\n"
            "## Short Conclusion\nConclusion text.\n"
        )

    def test_ensure_source_urls_replaces_wrong_urls(self) -> None:
        fixed = ensure_source_urls(self.valid_markdown(), self.pages)
        self.assertNotIn("https://wrong.example", fixed)
        self.assertIn("https://one.example/a", fixed)
        self.assertIn("https://two.example/b", fixed)
        self.assertEqual(validate_report(fixed, self.pages), [])

    def test_ensure_source_urls_inserts_missing_section(self) -> None:
        markdown = self.valid_markdown().replace(
            "## Source URLs\n- [wrong](https://wrong.example)\n\n", ""
        )
        self.assertIn("missing section: Source URLs", validate_report(markdown, self.pages))
        fixed = ensure_source_urls(markdown, self.pages)
        self.assertEqual(validate_report(fixed, self.pages), [])

    def test_validate_reports_missing_sections_and_bad_finding_count(self) -> None:
        broken = (
            "# Research Report: Broken\n\n"
            "## Topic Overview\nText.\n\n"
            "## 5 Key Findings\n1. Only one.\n\n"
            "## Important Facts\n- Fact.\n\n"
            "## Source URLs\n- https://one.example/a\n"
        )
        issues = validate_report(broken, self.pages)
        self.assertTrue(any("missing section: Short Conclusion" in i for i in issues))
        self.assertTrue(any("expected 5 numbered key findings" in i for i in issues))
        self.assertTrue(any("missing source URL: https://two.example/b" in i for i in issues))


class BrowserHelperTests(unittest.TestCase):
    def test_extract_playwright_json_stringified_and_raw(self) -> None:
        quoted = '### Result\n"{\\"results\\": [{\\"url\\": \\"https://a.example\\"}]}"\n### Ran Playwright code\n...'
        self.assertEqual(
            extract_playwright_json(quoted),
            {"results": [{"url": "https://a.example"}]},
        )
        raw = '### Result\n{"title": "Test"}\n### Ran Playwright code\n...'
        self.assertEqual(extract_playwright_json(raw), {"title": "Test"})

    def test_normalize_candidate_filters_bad_urls(self) -> None:
        self.assertIsNone(normalize_candidate("https://example.com/paper.pdf", "Paper"))
        self.assertIsNone(normalize_candidate("http://localhost:5678/workflow"))
        self.assertIsNone(normalize_candidate("https://priv.au/search?q=mcp"))
        self.assertIsNone(normalize_candidate("https://www.google.com/search?q=mcp"))
        self.assertIsNone(normalize_candidate("ftp://example.com/file"))
        good = normalize_candidate("https://example.com/docs/intro#section", "  Intro   Guide ", "  A   snippet ")
        self.assertEqual(good["url"], "https://example.com/docs/intro")
        self.assertEqual(good["title"], "Intro Guide")
        self.assertEqual(good["snippet"], "A snippet")

    def test_merge_candidates_dedupes_canonical_keys(self) -> None:
        merged: list[dict] = []
        added = merge_candidates(
            merged,
            [
                {"title": "First", "url": "https://www.example.com/path/#frag", "snippet": "one"},
                {"title": "Duplicate", "url": "https://example.com/path", "snippet": "two"},
                {"title": "Blocked", "url": "https://www.bing.com/ck/a"},
                {"title": "Second", "url": "https://other.example/docs", "snippet": "three"},
            ],
        )
        self.assertEqual(added, 2)
        self.assertEqual([c["url"] for c in merged], [
            "https://www.example.com/path/",
            "https://other.example/docs",
        ])
        self.assertEqual(candidate_key("https://example.com/path/"), "https://example.com/path")


if __name__ == "__main__":
    unittest.main()
