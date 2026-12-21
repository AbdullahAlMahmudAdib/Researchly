#!/usr/bin/env python3
"""Small file cache for search results and extracted pages (stdlib only)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any


def cache_key(kind: str, key: str) -> str:
    normalized = re.sub(r"\s+", " ", (key or "").strip().lower())
    raw = f"{kind}|{normalized}".encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()


class ResearchCache:
    """TTL-based JSON cache that degrades to misses on any error."""

    def __init__(self, root: str | Path, ttl_hours: float = 72):
        self.root = Path(root).expanduser().resolve()
        self.ttl_seconds = max(1.0, float(ttl_hours) * 3600.0)

    def _path(self, kind: str, key: str) -> Path:
        safe_kind = re.sub(r"[^a-z0-9_-]+", "_", (kind or "data").lower()) or "data"
        return self.root / safe_kind / f"{cache_key(kind, key)}.json"

    def get(self, kind: str, key: str) -> Any:
        path = self._path(kind, key)
        try:
            if not path.exists():
                return None
            age = time.time() - path.stat().st_mtime
            if age > self.ttl_seconds:
                return None
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return None
            if payload.get("kind") != kind:
                return None
            return payload.get("data")
        except (OSError, json.JSONDecodeError, ValueError):
            return None

    def set(self, kind: str, key: str, data: Any) -> bool:
        path = self._path(kind, key)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "kind": kind,
                "key": re.sub(r"\s+", " ", (key or "").strip().lower())[:500],
                "saved_at": time.time(),
                "data": data,
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
            return True
        except (OSError, TypeError, ValueError):
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False
