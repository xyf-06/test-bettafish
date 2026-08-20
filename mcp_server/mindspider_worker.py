"""Per-platform background execution for structured MindSpider crawl jobs."""

from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from .crawl_job_store import CrawlJobStore
from .error_codes import (
    CRAWLER_PROCESS_FAILED,
    LOGIN_INDETERMINATE,
    LOGIN_REQUIRED,
    PLATFORM_BUSINESS_EMPTY,
    PLATFORM_RATE_LIMITED,
    PLATFORM_TIMEOUT,
    PLATFORM_UNAUTHENTICATED,
    PLATFORM_VERIFICATION_REQUIRED,
)
from .mindspider_executor import MindSpiderCommand, derive_search_keywords
from .platform_process_outcome import validate_process_outcome


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class PlatformProcessResult:
    return_code: int
    error: Optional[str] = None
    log_path: Optional[str] = None
    outcome: Optional[Mapping[str, Any]] = None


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
        audit: Optional[Any] = None,
        rollout_actions: Optional[Mapping[str, Any]] = None,
        database_environment: Optional[Mapping[str, str]] = None,
        python_executable: Any,
        media_crawler_root: Path,
    ):
        self.store = store
        self.scheduler = scheduler or ThreadPoolScheduler()
        self.login_probe = login_probe
        self.process_runner = process_runner
        self.evidence_verifier = evidence_verifier
        self.report_publisher = report_publisher
        self.audit = audit
        self.rollout_actions = dict(rollout_actions or {})
        self.database_environment = dict(database_environment or {})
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

    def verify_process_cleanup(self, crawl_id: str) -> Mapping[str, Any]:
        verify = getattr(self.process_runner, "verify_process_cleanup", None)
        if verify is None:
            return {
                "owned_count": 0,
                "exited_count": 0,
                "live_count": 0,
                "unverified_count": 1,
                "all_exited": False,
            }
        return verify(crawl_id)

    def run_platform(self, crawl_id, contract, platform, options: Mapping[str, Any]):
        started_at = _now_iso()
        try:
            if platform in set(self.rollout_actions.get("circuit_break_platforms") or ()):
                self.store.update_platform(crawl_id, platform, state="probing_login")
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state="rate_limited",
                    error_code=PLATFORM_RATE_LIMITED,
                    error_message="Platform disabled by rollout timeout threshold",
                    fetch_state="rate_limited",
                    fetch_source="none",
                    response_class=PLATFORM_RATE_LIMITED,
                    probe_reason="rollout_circuit_break",
                )
                if self.audit is not None:
                    self.audit.record(
                        "rollout_blocked",
                        crawl_id=crawl_id,
                        contract_id=contract.contract_id,
                        platform=platform,
                        operation="run_platform",
                        result="circuit_broken",
                    )
                return
            self.store.update_platform(crawl_id, platform, state="probing_login")
            interactive_allowed = bool(options.get("allow_interactive_login", False))
            decide = getattr(self.login_probe, "decide", None)
            if decide is not None:
                decision = decide(platform, crawl_id, interactive_allowed)
                login_state = str(decision.state or "indeterminate")
            else:
                login_state = str(self.login_probe.check(platform) or "indeterminate")
            if self.audit is not None:
                self.audit.record(
                    "login_probed",
                    crawl_id=crawl_id,
                    contract_id=contract.contract_id,
                    platform=platform,
                    result=login_state,
                )
            if login_state not in {"authenticated", "interactive", "browser_probe"}:
                if login_state == "verification_required":
                    self.store.update_platform(
                        crawl_id,
                        platform,
                        state="verification_required",
                        login_state=login_state,
                        error_code=PLATFORM_VERIFICATION_REQUIRED,
                        fetch_state="verification_required",
                        fetch_source="browser",
                        response_class=PLATFORM_VERIFICATION_REQUIRED,
                        probe_reason="verification_required",
                        verification_required=True,
                    )
                    return
                target = "waiting_login" if login_state == "unauthenticated" else "failed"
                error_code = LOGIN_REQUIRED if login_state == "unauthenticated" else LOGIN_INDETERMINATE
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state=target,
                    login_state=login_state,
                    error_code=error_code,
                    fetch_state="failed",
                    response_class=(
                        PLATFORM_UNAUTHENTICATED
                        if login_state == "unauthenticated"
                        else LOGIN_INDETERMINATE
                    ),
                )
                return

            delegated_login = login_state in {"interactive", "browser_probe"}
            if delegated_login:
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state="waiting_login",
                    login_state=(
                        "unauthenticated" if login_state == "interactive" else "indeterminate"
                    ),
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
                get_media=bool(options.get("get_media", False)),
                allow_interactive_login=interactive_allowed,
                cookie=options.get("cookie"),
                database_environment=self.database_environment,
            )
            run_arguments = {
                "timeout_sec": int(options.get("timeout_sec", 900)),
                "crawl_id": crawl_id,
            }
            if delegated_login:
                result = self.login_probe.run_interactive(
                    platform,
                    crawl_id,
                    lambda: self.process_runner.run(command, **run_arguments),
                )
            else:
                result = self.process_runner.run(command, **run_arguments)
            structured_outcome = validate_process_outcome(result.outcome)
            if (
                delegated_login
                and structured_outcome is not None
                and structured_outcome["login_state"] == "authenticated"
            ):
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state="authenticated",
                    login_state="authenticated",
                )
                self.store.update_platform(crawl_id, platform, state="crawling")
            if structured_outcome is not None:
                if self._apply_process_outcome(
                    crawl_id, platform, structured_outcome
                ):
                    self._publish_if_ready(crawl_id)
                    return
            if result.return_code != 0:
                process_error = RuntimeError("MindSpider process failed")
                verification_required = self._is_verification_error(process_error)
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state="failed",
                    error_code=self._process_error_code(process_error),
                    error_message="MindSpider process failed",
                    fetch_state=self._process_fetch_state(process_error),
                    response_class=self._process_response_class(process_error),
                    verification_required=verification_required,
                )
                return

            if delegated_login and structured_outcome is None:
                self.store.update_platform(
                    crawl_id, platform, state="authenticated", login_state="authenticated"
                )
                self.store.update_platform(crawl_id, platform, state="crawling")

            self.store.update_platform(crawl_id, platform, state="verifying")
            counts = self.evidence_verifier.verify(
                crawl_id=crawl_id,
                contract=contract,
                platform=platform,
                keywords=keywords,
                started_at=started_at,
            )
            if self.audit is not None:
                self.audit.record(
                    "evidence_linked",
                    crawl_id=crawl_id,
                    contract_id=contract.contract_id,
                    platform=platform,
                    linked_count=max(0, int(counts.get("linked_count", 0))),
                    accepted_count=max(0, int(counts.get("accepted_count", 0))),
                    rejected_count=max(0, int(counts.get("rejected_count", 0))),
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
                fetch_state="completed" if accepted_count > 0 else "empty",
                fetch_source=(
                    structured_outcome["fetch_source"]
                    if structured_outcome is not None
                    else "api"
                ),
                response_class=(
                    "success" if accepted_count > 0 else PLATFORM_BUSINESS_EMPTY
                ),
                probe_reason=(
                    structured_outcome["probe_reason"]
                    if structured_outcome is not None
                    else None
                ),
                last_successful_fetch_at=_now_iso() if accepted_count > 0 else None,
                **count_fields,
            )
            self._publish_if_ready(crawl_id)
        except subprocess.TimeoutExpired:
            self.store.update_platform(
                crawl_id,
                platform,
                state="timed_out",
                error_code=PLATFORM_TIMEOUT,
                fetch_state="timed_out",
                response_class=PLATFORM_TIMEOUT,
            )
        except Exception as exc:
            snapshot = self.store.get_crawl(crawl_id)
            row = next(item for item in snapshot["platforms"] if item["platform"] == platform)
            if row["state"] not in {"completed", "empty", "failed", "timed_out", "cancelled"}:
                self.store.update_platform(
                    crawl_id,
                    platform,
                    state="failed",
                    error_code=self._process_error_code(exc),
                    error_message=str(exc),
                    fetch_state=self._process_fetch_state(exc),
                    response_class=self._process_response_class(exc),
                    verification_required=self._is_verification_error(exc),
                )

    def _apply_process_outcome(
        self,
        crawl_id: str,
        platform: str,
        outcome: Mapping[str, Any],
    ) -> bool:
        fetch_state = str(outcome["fetch_state"])
        common = {
            "login_state": outcome["login_state"],
            "fetch_state": fetch_state,
            "fetch_source": outcome["fetch_source"],
            "response_class": outcome["response_class"],
            "probe_reason": outcome["probe_reason"],
            "error_code": outcome["error_code"],
            "verification_required": fetch_state == "verification_required",
        }
        if fetch_state == "completed":
            self.store.update_platform(crawl_id, platform, **common)
            return False
        if fetch_state == "empty":
            self.store.update_platform(
                crawl_id, platform, state="verifying", **common
            )
            self.store.update_platform(crawl_id, platform, state="empty")
            return True

        target = (
            fetch_state
            if fetch_state in {"rate_limited", "verification_required"}
            else "failed"
        )
        self.store.update_platform(crawl_id, platform, state=target, **common)
        return True

    @staticmethod
    def _is_verification_error(error: BaseException) -> bool:
        message = str(error).casefold()
        return "verification required" in message or "验证码" in message

    @classmethod
    def _process_error_code(cls, error: BaseException) -> str:
        return PLATFORM_VERIFICATION_REQUIRED if cls._is_verification_error(error) else CRAWLER_PROCESS_FAILED

    @classmethod
    def _process_fetch_state(cls, error: BaseException) -> str:
        return "verification_required" if cls._is_verification_error(error) else "failed"

    @classmethod
    def _process_response_class(cls, error: BaseException) -> str:
        return PLATFORM_VERIFICATION_REQUIRED if cls._is_verification_error(error) else CRAWLER_PROCESS_FAILED

    def _publish_if_ready(self, crawl_id: str) -> None:
        if self.report_publisher is None:
            return
        snapshot = self.store.get_crawl(crawl_id)
        if snapshot.get("report_binding") is not None:
            return
        if snapshot["status"] in {"completed", "partial_success"}:
            self.report_publisher.publish(crawl_id)
