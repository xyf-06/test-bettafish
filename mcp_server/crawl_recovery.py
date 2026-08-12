"""Explicit recovery scan for structured crawl workers with stale heartbeats."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List


class CrawlRecoveryScanner:
    def __init__(self, store, supervisor, *, stale_after_sec: int, retry_budget: int):
        self.store = store
        self.supervisor = supervisor
        self.stale_after_sec = max(1, int(stale_after_sec))
        self.retry_budget = max(0, int(retry_budget))

    def scan(self, *, now: datetime | None = None) -> List[Dict[str, Any]]:
        reference = now or datetime.now(timezone.utc)
        actions: List[Dict[str, Any]] = []
        for crawl_id in self.store.list_crawl_ids():
            snapshot = self.store.get_crawl(
                crawl_id,
                stale_after_sec=self.stale_after_sec,
                now=reference,
            )
            processes = self.supervisor.list_processes(crawl_id)
            for row in snapshot["platforms"]:
                if row["state"] != "stale":
                    continue
                platform = row["platform"]
                registered = next(
                    (
                        item
                        for item in processes
                        if item["platform"] == platform
                        and item.get("ownership") == "owned"
                        and item.get("cleanup_status") == "registered"
                    ),
                    None,
                )
                if registered and self._is_same_live_process(registered):
                    action = "recovery_window"
                elif int(row.get("retry_count") or 0) < self.retry_budget:
                    self.store.update_platform(
                        crawl_id,
                        platform,
                        state="retrying",
                        retry_count=int(row.get("retry_count") or 0) + 1,
                        error_code="WORKER_LOST",
                    )
                    action = "retry"
                else:
                    self.store.update_platform(
                        crawl_id,
                        platform,
                        state="failed",
                        error_code="WORKER_LOST",
                    )
                    action = "failed"
                actions.append({"crawl_id": crawl_id, "platform": platform, "action": action})
        return actions

    def _is_same_live_process(self, row: Dict[str, Any]) -> bool:
        actual = self.supervisor.inspector.inspect(int(row["pid"]))
        return bool(
            actual
            and int(actual.pid) == int(row["pid"])
            and actual.started_at == row["started_at"]
            and actual.command_fingerprint == row["command_fingerprint"]
        )
