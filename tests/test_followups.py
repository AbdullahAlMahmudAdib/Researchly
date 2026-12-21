"""Tests for follow-up question handling."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core import (
    answer_follow_up,
    build_follow_up_prompt,
    build_report_prompt,
)


class StubClient:
    def __init__(self, response: str):
        self.response = response
        self.calls: list[dict] = []

    def chat(self, messages, **kwargs):
        self.calls.append({"messages": messages, "kwargs": kwargs})
        return self.response


class FollowUpTests(unittest.TestCase):
    pages: ClassVar[list[dict[str, str]]] = [
        {
            "title": "MCP Docs",
            "url": "https://modelcontextprotocol.io/docs",
            "text": "MCP is an open standard that uses JSON-RPC 2.0.",
        }
    ]

    def test_prompt_contains_report_question_and_sources(self) -> None:
        prompt = build_follow_up_prompt(
            "Model Context Protocol",
            "# Report\nMCP is an open standard.",
            "How does MCP communicate?",
            self.pages,
            memory_context="Previous topic: MCP security",
        )
        self.assertIn("FOLLOW-UP QUESTION: How does MCP communicate?", prompt)
        self.assertIn("MCP is an open standard", prompt)
        self.assertIn("https://modelcontextprotocol.io/docs", prompt)
        self.assertIn("If they do not contain enough information", prompt)
        self.assertIn("Previous topic: MCP security", prompt)

    def test_answer_follow_up_uses_client(self) -> None:
        client = StubClient("  MCP uses JSON-RPC 2.0 [1].  ")
        answer = answer_follow_up(
            client,
            "Model Context Protocol",
            "# Report\nMCP is an open standard.",
            "How does MCP communicate?",
            pages=self.pages,
        )
        self.assertEqual(answer, "MCP uses JSON-RPC 2.0 [1].")
        self.assertEqual(len(client.calls), 1)
        self.assertIn("FOLLOW-UP QUESTION", client.calls[0]["messages"][1]["content"])

    def test_empty_question_raises(self) -> None:
        with self.assertRaises(ValueError):
            answer_follow_up(StubClient("x"), "topic", "report", "   ")

    def test_report_prompt_includes_memory_context_as_non_source(self) -> None:
        prompt = build_report_prompt(
            "Model Context Protocol",
            self.pages,
            memory_context="Previous topic: MCP security",
        )
        self.assertIn("PRIOR RESEARCH FROM LOCAL MEMORY", prompt)
        self.assertIn("not a source, do not cite it", prompt)
        self.assertIn("Previous topic: MCP security", prompt)


if __name__ == "__main__":
    unittest.main()
