"""Append-only redacted audit events for structured crawl operations."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock


_SECRET_FIELDS = frozenset(
    {
        "cookie",
        "cookies",
        "password",
        "db_password",
        "token",
        "authorization",
        "query",
        "original_query",
        "prompt",
    }
)


class CrawlAuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = Lock()

    def record(self, event: str, **fields) -> None:
        payload = {
            "timestamp": datetime.now(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"),
            "event": str(event),
        }
        for key, value in fields.items():
            payload[key] = "<redacted>" if key.casefold() in _SECRET_FIELDS else value
        line = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
