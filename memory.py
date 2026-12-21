#!/usr/bin/env python3
"""Local SQLite memory for previous research topics, plans, evidence, and reports."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_DB = PROJECT_ROOT / "data" / "research_memory.sqlite"

STOPWORDS = {
    "a", "about", "an", "and", "are", "as", "at", "be", "been", "by", "can",
    "could", "did", "do", "does", "for", "from", "had", "has", "have", "how",
    "i", "if", "in", "into", "is", "it", "its", "me", "my", "of", "on", "or",
    "our", "should", "so", "than", "that", "the", "their", "them", "then",
    "there", "these", "they", "this", "to", "was", "we", "were", "what",
    "when", "where", "which", "who", "why", "will", "with", "would", "you",
    "your",
}

def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9+.#-]*", (text or "").lower())
    return [word for word in words if word not in STOPWORDS and len(word) > 2]

def relevance_score(query: str, topic: str, report: str) -> float:
    """Score a stored record against a free-text query using term overlap."""
    query_terms = set(tokenize(query))
    if not query_terms:
        return 0.0
    topic_terms = set(tokenize(topic))
    report_terms = Counter(tokenize(report))
    topic_overlap = len(query_terms & topic_terms) / len(query_terms)
    report_overlap = sum(1 for term in query_terms if term in report_terms) / len(query_terms)
    exact = 1.0 if query.strip().lower() == topic.strip().lower() else 0.0
    return round(4.0 * topic_overlap + 2.0 * report_overlap + 3.0 * exact, 4)

def compact_sources(sources: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    compact: list[dict[str, str]] = []
    for source in sources or []:
        if not isinstance(source, dict) or not source.get("url"):
            continue
        compact.append(
            {
                "title": str(source.get("title", ""))[:300],
                "url": str(source["url"]),
            }
        )
    return compact

def format_memory_context(memories: list[dict[str, Any]], max_chars: int = 1200) -> str:
    blocks: list[str] = []
    for memory in memories:
        report = re.sub(r"\s+", " ", memory.get("report", "")).strip()
        excerpt = report[:max_chars].rstrip()
        blocks.append(
            f"- Previous topic: {memory.get('topic', '')} "
            f"(saved {memory.get('created_at', '')})\n"
            f"  Report excerpt: {excerpt}"
        )
    return "\n".join(blocks)

def _json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []

class ResearchMemory:
    """SQLite-backed store for research sessions and structured research artifacts."""

    def __init__(self, db_path: str | Path | None = None):
        env_path = os.environ.get("RESEARCH_MEMORY_DB")
        self.path = Path(db_path or env_path or DEFAULT_DB).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _init_db(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS research (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    report TEXT NOT NULL,
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    model TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_research_created "
                "ON research(created_at DESC, id DESC)"
            )
            research_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(research)").fetchall()
            }
            if "run_id" not in research_columns:
                connection.execute("ALTER TABLE research ADD COLUMN run_id TEXT")
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_research_run_id ON research(run_id)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS research_plans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id INTEGER NOT NULL,
                    plan_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS search_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id INTEGER NOT NULL,
                    iteration INTEGER NOT NULL DEFAULT 0,
                    query TEXT NOT NULL,
                    engine TEXT NOT NULL DEFAULT '',
                    result_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id INTEGER NOT NULL,
                    source_index INTEGER NOT NULL,
                    url TEXT NOT NULL,
                    canonical_url TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    domain TEXT NOT NULL DEFAULT '',
                    source_type TEXT NOT NULL DEFAULT 'unknown',
                    published_date TEXT,
                    author TEXT NOT NULL DEFAULT '',
                    authority REAL,
                    relevance REAL,
                    recency REAL,
                    evidence_quality REAL,
                    independence_group TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS evidence (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id INTEGER NOT NULL,
                    source_index INTEGER NOT NULL DEFAULT 0,
                    source_url TEXT NOT NULL DEFAULT '',
                    source_title TEXT NOT NULL DEFAULT '',
                    claim TEXT NOT NULL,
                    passage TEXT NOT NULL,
                    section TEXT NOT NULL DEFAULT '',
                    evidence_type TEXT NOT NULL DEFAULT 'factual_claim',
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS claims (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id INTEGER NOT NULL,
                    claim_id INTEGER NOT NULL,
                    claim TEXT NOT NULL,
                    status TEXT NOT NULL,
                    supporting_quote TEXT NOT NULL DEFAULT '',
                    supporting_sources_json TEXT NOT NULL DEFAULT '[]',
                    contradictory_quote TEXT NOT NULL DEFAULT '',
                    contradictory_sources_json TEXT NOT NULL DEFAULT '[]',
                    corroboration_count INTEGER NOT NULL DEFAULT 0,
                    evidence_type TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    last_verified TEXT NOT NULL DEFAULT ''
                )
                """
            )
            claim_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(claims)").fetchall()
            }
            if "last_verified" not in claim_columns:
                connection.execute(
                    "ALTER TABLE claims ADD COLUMN last_verified TEXT NOT NULL DEFAULT ''"
                )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS iterations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id INTEGER NOT NULL,
                    iteration INTEGER NOT NULL DEFAULT 0,
                    decision TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    gaps_json TEXT NOT NULL DEFAULT '[]',
                    queries_json TEXT NOT NULL DEFAULT '[]',
                    source_count INTEGER,
                    claim_count INTEGER,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS followups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id INTEGER NOT NULL,
                    topic TEXT NOT NULL DEFAULT '',
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    follow_up_id TEXT
                )
                """
            )
            followup_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(followups)").fetchall()
            }
            if "follow_up_id" not in followup_columns:
                connection.execute("ALTER TABLE followups ADD COLUMN follow_up_id TEXT")
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_followups_run_followup "
                "ON followups(research_id, follow_up_id) "
                "WHERE follow_up_id IS NOT NULL AND follow_up_id <> ''"
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        try:
            sources = json.loads(row["sources_json"] or "[]")
        except json.JSONDecodeError:
            sources = []
        return {
            "id": int(row["id"]),
            "topic": row["topic"],
            "report": row["report"],
            "sources": sources if isinstance(sources, list) else [],
            "model": row["model"],
            "created_at": row["created_at"],
        }

    def save(
        self,
        topic: str,
        report: str,
        sources: list[dict[str, Any]] | None = None,
        model: str = "",
    ) -> int:
        topic = (topic or "").strip()
        report = (report or "").strip()
        if not topic:
            raise ValueError("Memory topic must not be empty")
        if not report:
            raise ValueError("Memory report must not be empty")
        created_at = self._now()
        payload = json.dumps(compact_sources(sources), ensure_ascii=False)
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO research (topic, report, sources_json, model, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (topic, report, payload, model, created_at),
            )
            return int(cursor.lastrowid)

    def save_run(
        self,
        topic: str,
        report: str,
        *,
        sources: list[dict[str, Any]] | None = None,
        model: str = "",
        plan: dict[str, Any] | None = None,
        search_history: list[dict[str, Any]] | None = None,
        evidence: list[dict[str, Any]] | None = None,
        claims: list[dict[str, Any]] | None = None,
        iterations: list[dict[str, Any]] | None = None,
        followups: list[dict[str, Any]] | None = None,
        run_id: str | None = None,
    ) -> int:
        """Save a full research run and return the research record id.

        When run_id is supplied, the write is idempotent: an existing row for
        that run_id is updated in place and its child rows are replaced, so
        HTTP retries cannot create duplicate reports or memory records.
        """
        topic = (topic or "").strip()
        report = (report or "").strip()
        if not topic:
            raise ValueError("Memory topic must not be empty")
        if not report:
            raise ValueError("Memory report must not be empty")
        created_at = self._now()
        clean_sources = [item for item in (sources or []) if isinstance(item, dict) and item.get("url")]
        payload = json.dumps(compact_sources(clean_sources), ensure_ascii=False)
        run_id = (run_id or "").strip() or None
        with self._connect() as connection:
            existing = None
            if run_id:
                existing = connection.execute(
                    "SELECT id, created_at FROM research WHERE run_id = ?", (run_id,)
                ).fetchone()
            if existing is not None:
                research_id = int(existing["id"])
                connection.execute(
                    "UPDATE research SET topic = ?, report = ?, sources_json = ?, model = ?, run_id = ? "
                    "WHERE id = ?",
                    (topic, report, payload, model, run_id, research_id),
                )
                for table in (
                    "research_plans", "search_history", "sources", "evidence", "claims", "iterations",
                ):
                    connection.execute(f"DELETE FROM {table} WHERE research_id = ?", (research_id,))
            else:
                cursor = connection.execute(
                    "INSERT INTO research (topic, report, sources_json, model, created_at, run_id) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (topic, report, payload, model, created_at, run_id),
                )
                research_id = int(cursor.lastrowid)
            if plan:
                connection.execute(
                    "INSERT INTO research_plans (research_id, plan_json, created_at) VALUES (?, ?, ?)",
                    (research_id, json.dumps(plan, ensure_ascii=False), created_at),
                )
            for item in search_history or []:
                if not isinstance(item, dict) or not item.get("query"):
                    continue
                connection.execute(
                    "INSERT INTO search_history (research_id, iteration, query, engine, result_count, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        research_id,
                        int(item.get("iteration") or 0),
                        str(item["query"]),
                        str(item.get("engine") or ""),
                        int(item.get("result_count") or 0),
                        str(item.get("created_at") or created_at),
                    ),
                )
            for index, source in enumerate(clean_sources, start=1):
                metadata = {
                    key: value
                    for key, value in source.items()
                    if key not in {"title", "url", "text", "snippet"}
                }
                connection.execute(
                    "INSERT INTO sources (research_id, source_index, url, canonical_url, title, domain, "
                    "source_type, published_date, author, authority, relevance, recency, evidence_quality, "
                    "independence_group, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        research_id,
                        index,
                        str(source["url"]),
                        str(source.get("canonical_url") or ""),
                        str(source.get("title") or "")[:300],
                        str(source.get("domain") or ""),
                        str(source.get("source_type") or "unknown"),
                        source.get("published_date"),
                        str(source.get("author") or ""),
                        source.get("authority_score"),
                        source.get("relevance_score"),
                        source.get("recency_score"),
                        source.get("evidence_quality"),
                        str(source.get("independence_group") or ""),
                        json.dumps(metadata, ensure_ascii=False, default=str),
                    ),
                )
            for item in evidence or []:
                if not isinstance(item, dict) or not item.get("claim") or not item.get("passage"):
                    continue
                connection.execute(
                    "INSERT INTO evidence (research_id, source_index, source_url, source_title, claim, passage, "
                    "section, evidence_type, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        research_id,
                        int(item.get("source_index") or 0),
                        str(item.get("source_url") or ""),
                        str(item.get("source_title") or "")[:300],
                        str(item["claim"]),
                        str(item["passage"]),
                        str(item.get("section") or ""),
                        str(item.get("evidence_type") or "factual_claim"),
                        str(item.get("created_at") or created_at),
                    ),
                )
            for item in claims or []:
                if not isinstance(item, dict) or not item.get("claim"):
                    continue
                connection.execute(
                    "INSERT INTO claims (research_id, claim_id, claim, status, supporting_quote, "
                    "supporting_sources_json, contradictory_quote, contradictory_sources_json, "
                    "corroboration_count, evidence_type, note, created_at, last_verified) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        research_id,
                        int(item.get("id") or item.get("claim_id") or 0),
                        str(item["claim"]),
                        str(item.get("status") or "Unsupported"),
                        str(item.get("supporting_quote") or ""),
                        json.dumps(item.get("supporting_sources") or [], ensure_ascii=False),
                        str(item.get("contradictory_quote") or ""),
                        json.dumps(item.get("contradictory_sources") or [], ensure_ascii=False),
                        int(item.get("corroboration_count") or 0),
                        str(item.get("evidence_type") or ""),
                        str(item.get("note") or ""),
                        str(item.get("created_at") or created_at),
                        str(item.get("last_verified") or item.get("verified_at") or created_at),
                    ),
                )
            for item in iterations or []:
                if not isinstance(item, dict):
                    continue
                connection.execute(
                    "INSERT INTO iterations (research_id, iteration, decision, reason, gaps_json, "
                    "queries_json, source_count, claim_count, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        research_id,
                        int(item.get("iteration") or 0),
                        str(item.get("decision") or ""),
                        str(item.get("reason") or ""),
                        json.dumps(item.get("gaps") or [], ensure_ascii=False),
                        json.dumps(item.get("queries") or [], ensure_ascii=False),
                        item.get("source_count"),
                        item.get("claim_count"),
                        str(item.get("created_at") or created_at),
                    ),
                )
            for item in followups or []:
                if not isinstance(item, dict) or not item.get("question"):
                    continue
                follow_up_id = str(item.get("follow_up_id") or "").strip() or None
                question = str(item["question"])
                answer = str(item.get("answer") or "")
                topic_value = str(item.get("topic") or topic)
                created_value = str(item.get("created_at") or created_at)
                existing_followup = None
                if follow_up_id:
                    existing_followup = connection.execute(
                        "SELECT id FROM followups WHERE research_id = ? AND follow_up_id = ?",
                        (research_id, follow_up_id),
                    ).fetchone()
                if existing_followup is not None:
                    connection.execute(
                        "UPDATE followups SET topic = ?, question = ?, answer = ?, follow_up_id = ? WHERE id = ?",
                        (topic_value, question, answer, follow_up_id, int(existing_followup["id"])),
                    )
                else:
                    connection.execute(
                        "INSERT INTO followups (research_id, topic, question, answer, created_at, follow_up_id) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (research_id, topic_value, question, answer, created_value, follow_up_id),
                    )
            return research_id

    def record_followup(
        self,
        research_id: int,
        question: str,
        answer: str,
        topic: str = "",
        follow_up_id: str = "",
    ) -> int:
        question = (question or "").strip()
        answer = (answer or "").strip()
        if not question:
            raise ValueError("Follow-up question must not be empty")
        follow_up_id = (follow_up_id or "").strip() or None
        with self._connect() as connection:
            if not topic:
                row = connection.execute("SELECT topic FROM research WHERE id = ?", (research_id,)).fetchone()
                topic = str(row["topic"]) if row else ""
            if follow_up_id:
                existing = connection.execute(
                    "SELECT id FROM followups WHERE research_id = ? AND follow_up_id = ?",
                    (research_id, follow_up_id),
                ).fetchone()
                if existing is not None:
                    connection.execute(
                        "UPDATE followups SET topic = ?, question = ?, answer = ?, follow_up_id = ? WHERE id = ?",
                        (topic, question, answer, follow_up_id, int(existing["id"])),
                    )
                    return int(existing["id"])
            cursor = connection.execute(
                "INSERT INTO followups (research_id, topic, question, answer, created_at, follow_up_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (research_id, topic, question, answer, self._now(), follow_up_id),
            )
            return int(cursor.lastrowid)

    def find_followup(self, research_id: int, follow_up_id: str) -> dict[str, Any] | None:
        follow_up_id = (follow_up_id or "").strip()
        if not follow_up_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, research_id, topic, question, answer, created_at, follow_up_id "
                "FROM followups WHERE research_id = ? AND follow_up_id = ?",
                (research_id, follow_up_id),
            ).fetchone()
        return dict(row) if row else None

    def followups(self, research_id: int) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, research_id, topic, question, answer, created_at, follow_up_id FROM followups "
                "WHERE research_id = ? ORDER BY id ASC",
                (research_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def details(self, research_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, topic, report, sources_json, model, created_at FROM research WHERE id = ?",
                (research_id,),
            ).fetchone()
            if row is None:
                return None
            record = self._row_to_dict(row)
            plan_row = connection.execute(
                "SELECT plan_json FROM research_plans WHERE research_id = ? ORDER BY id DESC LIMIT 1",
                (research_id,),
            ).fetchone()
            plan = {}
            if plan_row:
                try:
                    plan = json.loads(plan_row["plan_json"] or "{}")
                except json.JSONDecodeError:
                    plan = {}
            search_rows = connection.execute(
                "SELECT iteration, query, engine, result_count, created_at FROM search_history "
                "WHERE research_id = ? ORDER BY id ASC",
                (research_id,),
            ).fetchall()
            source_rows = connection.execute(
                "SELECT source_index, url, canonical_url, title, domain, source_type, published_date, "
                "author, authority, relevance, recency, evidence_quality, independence_group, metadata_json "
                "FROM sources WHERE research_id = ? ORDER BY source_index ASC",
                (research_id,),
            ).fetchall()
            evidence_rows = connection.execute(
                "SELECT source_index, source_url, source_title, claim, passage, section, evidence_type, created_at "
                "FROM evidence WHERE research_id = ? ORDER BY id ASC",
                (research_id,),
            ).fetchall()
            claim_rows = connection.execute(
                "SELECT claim_id, claim, status, supporting_quote, supporting_sources_json, "
                "contradictory_quote, contradictory_sources_json, corroboration_count, evidence_type, note, created_at, "
                "last_verified FROM claims WHERE research_id = ? ORDER BY claim_id ASC",
                (research_id,),
            ).fetchall()
            iteration_rows = connection.execute(
                "SELECT iteration, decision, reason, gaps_json, queries_json, source_count, claim_count, created_at "
                "FROM iterations WHERE research_id = ? ORDER BY id ASC",
                (research_id,),
            ).fetchall()
            follow_rows = connection.execute(
                "SELECT id, topic, question, answer, created_at, follow_up_id FROM followups "
                "WHERE research_id = ? ORDER BY id ASC",
                (research_id,),
            ).fetchall()
        return {
            "record": record,
            "plan": plan,
            "search_history": [dict(item) for item in search_rows],
            "sources": [
                {
                    **dict(item),
                    "metadata": _json_list(item["metadata_json"]),
                }
                for item in source_rows
            ],
            "evidence": [dict(item) for item in evidence_rows],
            "claims": [
                {
                    **dict(item),
                    "supporting_sources": _json_list(item["supporting_sources_json"]),
                    "contradictory_sources": _json_list(item["contradictory_sources_json"]),
                }
                for item in claim_rows
            ],
            "iterations": [
                {
                    **dict(item),
                    "gaps": _json_list(item["gaps_json"]),
                    "queries": _json_list(item["queries_json"]),
                }
                for item in iteration_rows
            ],
            "followups": [dict(item) for item in follow_rows],
        }

    def find_exact_topic(self, topic: str) -> dict[str, Any] | None:
        needle = re.sub(r"\s+", " ", (topic or "").strip().lower())
        if not needle:
            return None
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, topic, report, sources_json, model, created_at FROM research "
                "ORDER BY created_at DESC, id DESC LIMIT 500"
            ).fetchall()
        for row in rows:
            if re.sub(r"\s+", " ", str(row["topic"]).strip().lower()) == needle:
                return self._row_to_dict(row)
        return None

    def count(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS total FROM research").fetchone()
        return int(row["total"]) if row else 0

    def recent(self, limit: int = 5) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, topic, report, sources_json, model, created_at "
                "FROM research ORDER BY created_at DESC, id DESC LIMIT ?",
                (max(0, limit),),
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def find_relevant(
        self,
        query: str,
        limit: int = 3,
        min_score: float = 0.5,
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, topic, report, sources_json, model, created_at "
                "FROM research ORDER BY created_at DESC, id DESC LIMIT 500"
            ).fetchall()
        scored: list[dict[str, Any]] = []
        for row in rows:
            record = self._row_to_dict(row)
            score = relevance_score(query, record["topic"], record["report"])
            if score >= min_score:
                record["score"] = score
                scored.append(record)
        scored.sort(key=lambda item: item["score"], reverse=True)
        return scored[: max(0, limit)]
