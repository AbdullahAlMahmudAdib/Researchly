#!/usr/bin/env python3
"""Persistent run state and structured step trace for the bridge (SQLite, stdlib)."""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_RUN_DB = PROJECT_ROOT / "data" / "research_runs.sqlite"


class RunStore:
    def __init__(self, db_path: str | Path | None = None):
        env_path = os.environ.get("RESEARCH_RUN_DB")
        self.path = Path(db_path or env_path or DEFAULT_RUN_DB).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=15)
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
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'created',
                    summary_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS run_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    step TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    tokens_estimate INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_run_steps_run ON run_steps(run_id, id)"
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")

    def save_run(
        self,
        run_id: str,
        state: dict[str, Any],
        *,
        status: str | None = None,
        summary: dict[str, Any] | None = None,
    ) -> None:
        run_id = str(run_id or "").strip()
        if not run_id:
            raise ValueError("run_id must not be empty")
        now = self._now()
        state_json = json.dumps(state, ensure_ascii=False, default=str)
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT status, created_at, summary_json FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if existing:
                if summary is None:
                    try:
                        preserved = json.loads(existing["summary_json"] or "{}")
                    except json.JSONDecodeError:
                        preserved = {}
                    summary_json = json.dumps(preserved if isinstance(preserved, dict) else {}, ensure_ascii=False, default=str)
                else:
                    summary_json = json.dumps(summary, ensure_ascii=False, default=str)
                connection.execute(
                    "UPDATE runs SET state_json = ?, status = ?, summary_json = ?, updated_at = ? "
                    "WHERE run_id = ?",
                    (
                        state_json,
                        status or existing["status"],
                        summary_json,
                        now,
                        run_id,
                    ),
                )
            else:
                summary_json = json.dumps(summary or {}, ensure_ascii=False, default=str)
                connection.execute(
                    "INSERT INTO runs (run_id, state_json, status, summary_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (run_id, state_json, status or "created", summary_json, now, now),
                )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT run_id, state_json, status, summary_json, created_at, updated_at "
                "FROM runs WHERE run_id = ?",
                (str(run_id),),
            ).fetchone()
        if row is None:
            return None
        try:
            state = json.loads(row["state_json"] or "{}")
        except json.JSONDecodeError:
            state = {}
        try:
            summary = json.loads(row["summary_json"] or "{}")
        except json.JSONDecodeError:
            summary = {}
        return {
            "run_id": row["run_id"],
            "state": state if isinstance(state, dict) else {},
            "status": row["status"],
            "summary": summary if isinstance(summary, dict) else {},
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        bounded = max(1, min(200, int(limit)))
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT run_id, status, summary_json, created_at, updated_at "
                "FROM runs ORDER BY updated_at DESC, run_id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
        runs: list[dict[str, Any]] = []
        for row in rows:
            try:
                summary = json.loads(row["summary_json"] or "{}")
            except json.JSONDecodeError:
                summary = {}
            runs.append(
                {
                    "run_id": row["run_id"],
                    "status": row["status"],
                    "summary": summary if isinstance(summary, dict) else {},
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
            )
        return runs

    def update_status(self, run_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET status = ?, updated_at = ? WHERE run_id = ?",
                (status, self._now(), str(run_id)),
            )

    def log_step(
        self,
        run_id: str,
        step: str,
        *,
        status: str,
        duration_ms: int = 0,
        tokens_estimate: int = 0,
        cost_usd: float = 0.0,
        detail: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO run_steps (run_id, step, status, duration_ms, tokens_estimate, cost_usd, "
                "detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(run_id),
                    str(step),
                    str(status),
                    int(duration_ms),
                    int(tokens_estimate),
                    float(cost_usd),
                    json.dumps(detail or {}, ensure_ascii=False, default=str),
                    self._now(),
                ),
            )

    def trace(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT step, status, duration_ms, tokens_estimate, cost_usd, detail_json, created_at "
                "FROM run_steps WHERE run_id = ? ORDER BY id ASC",
                (str(run_id),),
            ).fetchall()
        trace: list[dict[str, Any]] = []
        for row in rows:
            try:
                detail = json.loads(row["detail_json"] or "{}")
            except json.JSONDecodeError:
                detail = {}
            trace.append(
                {
                    "step": row["step"],
                    "status": row["status"],
                    "duration_ms": row["duration_ms"],
                    "tokens_estimate": row["tokens_estimate"],
                    "cost_usd": row["cost_usd"],
                    "detail": detail if isinstance(detail, dict) else {},
                    "created_at": row["created_at"],
                }
            )
        return trace
