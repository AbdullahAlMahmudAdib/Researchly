"""Tests for source verification of generated findings."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from verification import (
    apply_verification,
    evidence_supported,
    extract_findings,
    verify_findings,
    verify_report,
)


class StubClient:
    def __init__(self, response: str | Exception):
        self.response = response
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


PAGES = [
    {
        "title": "MCP Docs",
        "url": "https://doc.example/mcp",
        "text": (
            "MCP is an open-source standard for connecting AI applications. "
            "It uses JSON-RPC 2.0 for communication. It supports tools, resources, and prompts."
        ),
    }
]

REPORT = """# Research Report: MCP

## Topic Overview
MCP is an open standard.

## 5 Key Findings
1. MCP is an open-source standard for connecting AI applications.
2. MCP uses JSON-RPC 2.0 for communication.
3. MCP requires a paid license for all users.
4. MCP supports tools and resources.
5. MCP is maintained by Anthropic.

## Important Facts
- MCP is an open protocol.

## Source URLs
- [MCP Docs](https://doc.example/mcp)

## Short Conclusion
MCP standardizes context exchange.
"""


class VerificationHelperTests(unittest.TestCase):
    def test_extract_findings_multiline(self) -> None:
        report = (
            "## 5 Key Findings\n"
            "1. **First finding** that\n"
            "   continues here.\n"
            "2. Second.\n"
            "3. Third.\n"
            "4. Fourth.\n"
            "5. Fifth.\n\n"
            "## Short Conclusion\nDone.\n"
        )
        findings = extract_findings(report)
        self.assertEqual(len(findings), 5)
        self.assertIn("continues here", findings[0])
        self.assertEqual(findings[-1], "Fifth.")

    def test_evidence_supported_exact_paraphrase_and_ellipsis(self) -> None:
        self.assertTrue(
            evidence_supported(
                "MCP is an open-source standard for connecting AI applications", PAGES
            )
        )
        self.assertTrue(
            evidence_supported(
                "MCP is an open-source standard ... It uses JSON-RPC 2.0", PAGES
            )
        )
        self.assertFalse(evidence_supported("MCP was invented in 1999", PAGES))
        self.assertFalse(evidence_supported("MCP", PAGES))

    def test_verify_findings_marks_supported_and_unsupported(self) -> None:
        response = """
        {"findings": [
          {"index": 1, "status": "supported", "evidence": "MCP is an open-source standard for connecting AI applications", "source": 1, "note": "direct"},
          {"index": 2, "status": "supported", "evidence": "It uses JSON-RPC 2.0 for communication", "source": 1, "note": "direct"},
          {"index": 3, "status": "unsupported", "evidence": "", "source": 0, "note": "not mentioned"},
          {"index": 4, "status": "supported", "evidence": "It supports tools, resources, and prompts", "source": 1, "note": "direct"},
          {"index": 5, "status": "unsupported", "evidence": "", "source": 0, "note": "not mentioned"}
        ]}
        """
        findings = extract_findings(REPORT)
        results = verify_findings(StubClient(response), findings, PAGES)
        self.assertEqual([result["status"] for result in results], [
            "supported", "supported", "unsupported", "supported", "unsupported"
        ])
        self.assertEqual(results[0]["source"], 1)
        self.assertEqual(results[2]["evidence"], "")

    def test_fabricated_evidence_is_downgraded(self) -> None:
        response = """
        {"findings": [
          {"index": 1, "status": "supported", "evidence": "MCP was invented in 1999", "source": 1, "note": "claimed"}
        ]}
        """
        results = verify_findings(StubClient(response), [extract_findings(REPORT)[0]], PAGES)
        self.assertEqual(results[0]["status"], "unsupported")
        self.assertIn("not found", results[0]["note"])

    def test_verification_failure_marks_unverified(self) -> None:
        findings = extract_findings(REPORT)
        results = verify_findings(StubClient(RuntimeError("router down")), findings, PAGES)
        self.assertEqual(len(results), 5)
        self.assertTrue(all(result["status"] == "unverified" for result in results))
        self.assertIn("router down", results[0]["note"])

    def test_apply_verification_replaces_unsupported_claims(self) -> None:
        findings = extract_findings(REPORT)
        results = verify_findings(
            StubClient(
                """
                {"findings": [
                  {"index": 1, "status": "supported", "evidence": "MCP is an open-source standard for connecting AI applications", "source": 1, "note": "direct"},
                  {"index": 2, "status": "supported", "evidence": "It uses JSON-RPC 2.0 for communication", "source": 1, "note": "direct"},
                  {"index": 3, "status": "unsupported", "evidence": "", "source": 0, "note": "not mentioned"},
                  {"index": 4, "status": "supported", "evidence": "It supports tools, resources, and prompts", "source": 1, "note": "direct"},
                  {"index": 5, "status": "unsupported", "evidence": "", "source": 0, "note": "not mentioned"}
                ]}
                """
            ),
            findings,
            PAGES,
        )
        verified = apply_verification(REPORT, findings, results)
        self.assertIn("## Source Verification", verified)
        self.assertIn("| 3 | unsupported |", verified)
        self.assertNotIn("requires a paid license", verified)
        self.assertNotIn("maintained by Anthropic", verified)
        self.assertEqual(verified.count("\n1. "), 1)
        self.assertIn("No direct support for this claim", verified)

    def test_verify_report_end_to_end(self) -> None:
        response = """
        {"findings": [
          {"index": 1, "status": "supported", "evidence": "MCP is an open-source standard for connecting AI applications", "source": 1, "note": "direct"},
          {"index": 2, "status": "supported", "evidence": "It uses JSON-RPC 2.0 for communication", "source": 1, "note": "direct"},
          {"index": 3, "status": "unsupported", "evidence": "", "source": 0, "note": "not mentioned"},
          {"index": 4, "status": "supported", "evidence": "It supports tools, resources, and prompts", "source": 1, "note": "direct"},
          {"index": 5, "status": "unsupported", "evidence": "", "source": 0, "note": "not mentioned"}
        ]}
        """
        verified, results = verify_report(StubClient(response), "MCP", REPORT, PAGES)
        self.assertEqual(len(results), 5)
        self.assertIn("## Source Verification", verified)
        self.assertIn("https://doc.example/mcp", verified)
        self.assertIn("## Short Conclusion", verified)


if __name__ == "__main__":
    unittest.main()
