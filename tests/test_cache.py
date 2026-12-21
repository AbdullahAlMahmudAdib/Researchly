"""Tests for the file-based search/page cache."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research_cache import ResearchCache, cache_key


class ResearchCacheTests(unittest.TestCase):
    def test_roundtrip_normalization_and_miss(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = ResearchCache(tmp, ttl_hours=1)
            self.assertIsNone(cache.get("search", "missing"))
            payload = [{"url": "https://example.org/a", "title": "A"}]
            self.assertTrue(cache.set("search", "MCP  Protocol", payload))
            self.assertEqual(cache.get("search", " mcp protocol "), payload)
            self.assertEqual(cache_key("search", "MCP  Protocol"), cache_key("search", "mcp protocol"))
            self.assertIsNone(cache.get("page", "mcp protocol"))

    def test_expiry_and_corrupt_file_are_misses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = ResearchCache(tmp, ttl_hours=1)
            cache.set("page", "https://example.org/a", {"text": "hello"})
            path = cache._path("page", "https://example.org/a")
            old = time.time() - 7200
            os.utime(path, (old, old))
            self.assertIsNone(cache.get("page", "https://example.org/a"))

            cache.set("page", "https://example.org/b", {"text": "hello"})
            corrupt = cache._path("page", "https://example.org/b")
            corrupt.write_text("{not json", encoding="utf-8")
            self.assertIsNone(cache.get("page", "https://example.org/b"))

    def test_unserialisable_value_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = ResearchCache(tmp, ttl_hours=1)
            self.assertFalse(cache.set("search", "bad", {"value": object()}))


if __name__ == "__main__":
    unittest.main()
