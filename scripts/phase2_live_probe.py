#!/usr/bin/env python3
"""Fire duplicate save/follow-up requests at a running bridge and print stored counts."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path


def post(url: str, payload: dict, token: str = "") -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def count(db_path: str, sql: str) -> int:
    path = Path(db_path)
    if not path.exists():
        return 0
    with sqlite3.connect(path) as connection:
        row = connection.execute(sql).fetchone()
    return int(row[0]) if row else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8788")
    parser.add_argument("--run-id", default="phase2-probe-run")
    parser.add_argument("--skip-followup", action="store_true")
    args = parser.parse_args()
    token = os.environ.get("RESEARCH_BRIDGE_TOKEN", "").strip()
    with tempfile.TemporaryDirectory() as tmp:
        memory_db = str(Path(tmp) / "memory.sqlite")
        reports_dir = str(Path(tmp) / "reports")
        run_db = str(Path(tmp) / "runs.sqlite")
        state = {
            "topic": "MCP protocol",
            "run_id": args.run_id,
            "report": "# Probe Report\n\nMCP is an open standard that uses JSON-RPC 2.0.\n",
            "pages": [
                {
                    "title": "Probe source",
                    "url": "https://example.org/probe",
                    "text": "MCP is an open standard that uses JSON-RPC 2.0 for communication.",
                    "published_date": "2024-01-01",
                    "source_type": "primary",
                }
            ],
            "memory_db": memory_db,
            "reports_dir": reports_dir,
            "run_db": run_db,
        }
        save_statuses = []
        saved_state = state
        for attempt in range(1, 4):
            status, body = post(f"{args.url}/api/advanced/save", state, token)
            save_statuses.append(
                {
                    "attempt": attempt,
                    "http": status,
                    "memory_id": body.get("memory_id"),
                    "report_path": body.get("report_path"),
                    "error": body.get("error"),
                }
            )
            if status == 200:
                saved_state = body
        output: dict = {
            "run_id": args.run_id,
            "save_attempts": save_statuses,
            "stored_after_saves": {
                "memory_records": count(memory_db, "SELECT COUNT(*) FROM research"),
                "followup_rows": count(memory_db, "SELECT COUNT(*) FROM followups"),
                "run_rows": count(run_db, "SELECT COUNT(*) FROM runs"),
                "run_status": None,
                "report_md_files": len(list(Path(reports_dir).glob("*.md")))
                if Path(reports_dir).exists()
                else 0,
            },
        }
        if Path(run_db).exists():
            with sqlite3.connect(run_db) as connection:
                row = connection.execute("SELECT status FROM runs WHERE run_id = ?", (args.run_id,)).fetchone()
            output["stored_after_saves"]["run_status"] = row[0] if row else None
        if not args.skip_followup:
            followup_state = dict(saved_state)
            followup_state["follow_up"] = "What does MCP use for message format?"
            followup_state["follow_up_id"] = args.run_id + "-followup"
            followup_statuses = []
            for attempt in range(1, 4):
                status, body = post(f"{args.url}/api/advanced/followup", followup_state, token)
                followup_statuses.append(
                    {
                        "attempt": attempt,
                        "http": status,
                        "answer_chars": len(str(body.get("follow_up_answer") or "")),
                        "error": body.get("error"),
                    }
                )
            output["followup_attempts"] = followup_statuses
            output["stored_after_followups"] = {
                "memory_records": count(memory_db, "SELECT COUNT(*) FROM research"),
                "followup_rows": count(memory_db, "SELECT COUNT(*) FROM followups"),
                "run_rows": count(run_db, "SELECT COUNT(*) FROM runs"),
                "report_md_files": len(list(Path(reports_dir).glob("*.md")))
                if Path(reports_dir).exists()
                else 0,
            }
        print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
