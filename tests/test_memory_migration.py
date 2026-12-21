"""Additive SQLite migration tests preserving the original research table."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from memory import ResearchMemory


class MemoryMigrationTests(unittest.TestCase):
    def test_legacy_database_is_upgraded_without_losing_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "legacy.sqlite"
            con = sqlite3.connect(db)
            con.execute(
                """
                CREATE TABLE research (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    report TEXT NOT NULL,
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    model TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            con.execute(
                "INSERT INTO research (topic, report, sources_json, model, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    "Legacy MCP topic",
                    "Legacy report body about MCP.",
                    '[{"title": "Legacy", "url": "https://legacy.example/a"}]',
                    "oc/deepseek-v4.1-flash-free",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
            con.commit()
            con.close()

            memory = ResearchMemory(db)
            self.assertEqual(memory.count(), 1)
            migrated = memory.find_exact_topic("Legacy MCP topic")
            self.assertIsNotNone(migrated)
            assert migrated is not None
            self.assertEqual(migrated["id"], 1)
            self.assertEqual(migrated["sources"][0]["url"], "https://legacy.example/a")

            with memory._connect() as connection:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
            for table in (
                "research",
                "research_plans",
                "search_history",
                "sources",
                "evidence",
                "claims",
                "iterations",
                "followups",
            ):
                self.assertIn(table, tables)

            new_id = memory.save_run(
                "New MCP topic",
                "New report body.",
                sources=[{"url": "https://new.example/a", "title": "New"}],
                plan={"queries": ["MCP"]},
                iterations=[{"iteration": 1, "decision": "stop", "reason": "sufficient"}],
            )
            self.assertEqual(new_id, 2)
            self.assertEqual(memory.count(), 2)
            details = memory.details(new_id)
            self.assertIsNotNone(details)
            assert details is not None
            self.assertEqual(details["plan"]["queries"], ["MCP"])
            self.assertEqual(details["iterations"][0]["decision"], "stop")

            # Re-opening an already migrated database must stay additive/idempotent.
            reopened = ResearchMemory(db)
            self.assertEqual(reopened.count(), 2)


if __name__ == "__main__":
    unittest.main()
