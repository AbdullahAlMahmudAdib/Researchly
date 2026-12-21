"""Tests for local SQLite research memory."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from memory import ResearchMemory, format_memory_context, relevance_score, tokenize


class MemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.memory = ResearchMemory(Path(self.tmp.name) / "memory.sqlite")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_find_and_roundtrip_sources(self) -> None:
        mcp_id = self.memory.save(
            "Model Context Protocol",
            "MCP is an open standard. It uses JSON-RPC 2.0 and supports tools and resources.",
            [{"title": "MCP Docs", "url": "https://modelcontextprotocol.io", "text": "ignored"}],
            model="oc/deepseek-v4.1-flash-free",
        )
        cooking_id = self.memory.save(
            "Cooking pasta",
            "Boil water, add salt, and cook the pasta until al dente.",
            [{"title": "Pasta", "url": "https://food.example/pasta"}],
            model="oc/deepseek-v4.1-flash-free",
        )

        results = self.memory.find_relevant("How does MCP security work?")
        self.assertTrue(results)
        self.assertEqual(results[0]["id"], mcp_id)
        self.assertNotEqual(results[0]["id"], cooking_id)
        self.assertEqual(results[0]["sources"][0]["url"], "https://modelcontextprotocol.io")
        self.assertNotIn("text", results[0]["sources"][0])
        self.assertGreater(results[0]["score"], 0)

    def test_no_relevant_match_returns_empty(self) -> None:
        self.memory.save(
            "Model Context Protocol",
            "MCP is an open standard for AI context exchange.",
        )
        self.assertEqual(self.memory.find_relevant("cooking pasta recipes"), [])
        self.assertEqual(self.memory.find_relevant(""), [])

    def test_recent_and_count(self) -> None:
        self.assertEqual(self.memory.count(), 0)
        first = self.memory.save("First topic", "First report")
        second = self.memory.save("Second topic", "Second report")
        self.assertEqual(self.memory.count(), 2)
        recent = self.memory.recent(limit=2)
        self.assertEqual([item["id"] for item in recent], [second, first])
        self.assertEqual(recent[0]["topic"], "Second topic")

    def test_save_validation(self) -> None:
        with self.assertRaises(ValueError):
            self.memory.save("", "report")
        with self.assertRaises(ValueError):
            self.memory.save("topic", "")

    def test_relevance_score_and_context(self) -> None:
        self.assertGreater(
            relevance_score("MCP security", "Model Context Protocol", "MCP security uses consent."),
            0,
        )
        self.assertEqual(relevance_score("cooking pasta", "Model Context Protocol", "MCP"), 0)
        context = format_memory_context(
            [
                {
                    "topic": "Model Context Protocol",
                    "report": "MCP is an open standard for AI applications.",
                    "created_at": "2026-12-20T00:00:00+00:00",
                }
            ]
        )
        self.assertIn("Previous topic: Model Context Protocol", context)
        self.assertIn("MCP is an open standard", context)

    def test_tokenize_filters_stopwords(self) -> None:
        tokens = tokenize("What is the Model Context Protocol and how does it work?")
        self.assertIn("model", tokens)
        self.assertIn("context", tokens)
        self.assertIn("protocol", tokens)
        self.assertNotIn("what", tokens)
        self.assertNotIn("the", tokens)


if __name__ == "__main__":
    unittest.main()
