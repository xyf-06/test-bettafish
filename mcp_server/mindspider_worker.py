"""Per-platform background execution for structured MindSpider crawl jobs."""

from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from .crawl_job_store import CrawlJobStore
from .mindspider_executor import MindSpiderCommand, derive_search_keywords


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class PlatformProcessResult:
    return_code: int
    error: Optional[str] = None
    log_path: Optional[str] = None


class ThreadPoolScheduler:
    def __init__(self, max_workers: int = 5):
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="mindspider")

    def submit(self, function, *args):
        return self._executor.submit(function, *args)


class MindSpiderBackgroundExecutor:
    def __init__(
        self,
        store: CrawlJobStore,
        *,
        scheduler: Optional[Any] = None,
        login_probe: Any,
        process_runner: Any,
        evidence_verifier: Any,
        report_publisher: Optional[Any] = None,
        python_executable: Any,
        media_crawler_root: Path,
    ):
        self.store = store
        self.scheduler = scheduler or ThreadPoolScheduler()
        self.login_probe = login_probe
        self.process_runner = process_runner
        self.evidence_verifier = evidence_verifier
        self.report_publisher = report_publisher
        self.python_executable = Path(python_executable)
        self.media_crawler_root = Path(media_crawler_root)

    def start(self, crawl_id, contract, options):
        for platform in contract.platforms:
            self.scheduler.submit(self.run_platform, crawl_id, contract, platform, dict(options))

    def cancel(self, crawl_id):
        cancel = getattr(self.process_runner, "cancel", None)
        if cancel is not None:
            return cancel(crawl_id)
        return None

    def run_platform(self, crawl_id, contract, platform, options: Mapping[str, Any]):
        started_at = _now_iso()
        try:
            self.store.update_platform(crawl_id, platform, state="probing_login")
            interactive_allowed = bool(options.get("allow_interactive_login", False))
            decide = getattr(self.login_probe, "decide", None)
            if decide is not None:
                decision = decide(platform, crawl_id, interactive_allowed)
                login_state = str(decision.state or "indeterminate")
            else:
                login_state = str(self.login_probe.check(platform) or "indeterminate")
            if login_state not in {"authenticated", "interactive"}:
                target = "waiting_login" if login_state == "unauthenticated" else "failed"
                error_code = (
                    "LOGIN_REQUIRED" if login_state == "unauthenticated" else "LOGIN_INDETERMINATE"
                )
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state=target,
                    login_state=login_state,
                    error_code=error_code,
                )
                return

            if login_state == "interactive":
                self.store.update_platform(
                    crawl_id, platform, state="waiting_login", login_state="unauthenticated"
                )
                self.store.update_platform(
                    crawl_id, platform, state="authenticated", login_state="authenticated"
                )
            else:
                self.store.update_platform(
                    crawl_id, platform, state="authenticated", login_state="authenticated"
                )
            self.store.update_platform(crawl_id, platform, state="crawling")
            keywords = derive_search_keywords(contract, options.get("keywords") or ())
            command = MindSpiderCommand(
                python_executable=self.python_executable,
                media_crawler_root=self.media_crawler_root,
                platform=platform,
                keywords=keywords,
                login_type=options.get("login_type", "qrcode"),
                save_data_option=options.get("save_data_option", "db"),
                max_notes=options.get("max_notes_per_platform", 100),
                headless=bool(options.get("headless", False)),
                get_comments=bool(options.get("get_comments", True)),
                cookie=options.get("cookie"),
                database_environment=options.get("database_environment"),
            )
            run_arguments = {
                "timeout_sec": int(options.get("timeout_sec", 900)),
                "crawl_id": crawl_id,
            }
            if login_state == "interactive":
                result = self.login_probe.run_interactive(
                    platform,
                    crawl_id,
                    lambda: self.process_runner.run(command, **run_arguments),
                )
            else:
                result = self.process_runner.run(command, **run_arguments)
            if result.return_code != 0:
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state="failed",
                    error_code="CRAWLER_PROCESS_FAILED",
                    error_message=result.error,
                )
                return

            self.store.update_platform(crawl_id, platform, state="verifying")
            counts = self.evidence_verifier.verify(
                crawl_id=crawl_id,
                contract=contract,
                platform=platform,
                keywords=keywords,
                started_at=started_at,
            )
            accepted_count = max(0, int(counts.get("accepted_count", 0)))
            count_fields = {
                key: max(0, int(value))
                for key, value in counts.items()
                if key.endswith("_count")
            }
            count_fields["accepted_count"] = accepted_count
            self.store.update_platform(
                crawl_id,
                platform,
                state="completed" if accepted_count > 0 else "empty",
                **count_fields,
            )
            self._publish_if_ready(crawl_id)
        except subprocess.TimeoutExpired:
            self.store.update_platform(
                crawl_id,
                platform,
                state="timed_out",
                error_code="PLATFORM_TIMEOUT",
            )
        except Exception as exc:
            snapshot = self.store.get_crawl(crawl_id)
            row = next(item for item in snapshot["platforms"] if item["platform"] == platform)
            if row["state"] not in {"completed", "empty", "failed", "timed_out", "cancelled"}:
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state="failed",
                    error_code="CRAWLER_PROCESS_FAILED",
                    error_message=str(exc),
                )

    def _publish_if_ready(self, crawl_id: str) -> None:
        if self.report_publisher is None:
            return
        snapshot = self.store.get_crawl(crawl_id)
        if snapshot.get("report_binding") is not None:
            return
        if snapshot["status"] in {"completed", "partial_success"}:
            self.report_publisher.publish(crawl_id)
