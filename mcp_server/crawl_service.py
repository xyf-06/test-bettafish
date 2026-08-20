"""Application service for structured crawl MCP tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from .crawl_contracts import require_crawl_id, parse_start_crawl_request, validate_platform
from .crawl_job_store import CrawlJobStore
from .error_codes import (
    CRAWLER_PROCESS_FAILED,
    LOGIN_INDETERMINATE,
    PROCESS_CLEANUP_FAILED,
    InvalidCrawlRequest,
    StructuredCrawlError,
)


PUBLIC_LOGIN_STATES = frozenset(
    {"authenticated", "unauthenticated", "indeterminate", "verification_required"}
)


class NoBrowserExecutor:
    def start(self, crawl_id, contract, options):
        return None

    def cancel(self, crawl_id):
        return None


class IndeterminateLoginProbe:
    def check(self, platform):
        return "indeterminate"


class UnconfiguredEvidenceRepository:
    def query(self, **filters):
        return []


class CrawlService:
    def __init__(
        self,
        store: CrawlJobStore,
        *,
        executor: Optional[Any] = None,
        login_probe: Optional[Any] = None,
        evidence_repository: Optional[Any] = None,
        audit: Optional[Any] = None,
        rollout_actions: Optional[Mapping[str, Any]] = None,
    ):
        self.store = store
        self.executor = executor or NoBrowserExecutor()
        self.login_probe = login_probe or IndeterminateLoginProbe()
        self.evidence_repository = evidence_repository or UnconfiguredEvidenceRepository()
        self.audit = audit
        self.rollout_actions = dict(rollout_actions or {})

    def _audit(self, event: str, **fields: Any) -> None:
        if self.audit is not None:
            self.audit.record(event, **fields)

    def start_crawl(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        if self.rollout_actions.get("pause_new_structured_tasks"):
            self._audit("rollout_blocked", operation="start_crawl", result="paused")
            raise StructuredCrawlError(
                CRAWLER_PROCESS_FAILED,
                "New structured crawl tasks are paused by rollout thresholds",
            )
        contract, options = parse_start_crawl_request(arguments)
        created = self.store.create_crawl(contract)
        self.executor.start(created["crawl_id"], contract, options)
        self._audit(
            "crawl_started",
            job_id=created["job_id"],
            crawl_id=created["crawl_id"],
            contract_id=created["contract_id"],
            platforms=[row["platform"] for row in created["platforms"]],
            result=created["status"],
        )
        return {
            "job_id": created["job_id"],
            "crawl_id": created["crawl_id"],
            "contract_id": created["contract_id"],
            "status": created["status"],
            "platforms": [row["platform"] for row in created["platforms"]],
        }

    def get_crawl_status(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        return self.store.get_crawl(require_crawl_id(arguments))

    def check_platform_login(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        platform = validate_platform((arguments or {}).get("platform"))
        state = str(self.login_probe.check(platform) or "indeterminate")
        if state not in PUBLIC_LOGIN_STATES:
            raise InvalidCrawlRequest(
                LOGIN_INDETERMINATE,
                f"Login probe returned an unsupported state for {platform}",
            )
        self._audit("login_probed", platform=platform, result=state)
        return {"platform": platform, "login_state": state}

    def query_crawl_evidence(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        crawl_id = require_crawl_id(arguments)
        self.store.get_crawl(crawl_id)
        platform = arguments.get("platform")
        if platform is not None:
            platform = validate_platform(platform)
        limit = min(500, max(1, int(arguments.get("limit", 100))))
        offset = max(0, int(arguments.get("offset", 0)))
        filters = {
            "crawl_id": crawl_id,
            "platform": platform,
            "accepted": arguments.get("accepted"),
            "content_type": arguments.get("content_type"),
            "limit": limit,
            "offset": offset,
        }
        items = self.evidence_repository.query(**filters)
        items = list(items)
        self._audit(
            "evidence_queried",
            crawl_id=crawl_id,
            platform=platform,
            accepted=filters["accepted"],
            result_count=len(items),
        )
        return {"crawl_id": crawl_id, "items": items, "limit": limit, "offset": offset}

    def cancel_job(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        crawl_id = require_crawl_id(arguments)
        newly_requested = self.store.request_cancellation(crawl_id)
        cleanup = None
        if newly_requested:
            cleanup = self.executor.cancel(crawl_id)
            cleanup_failed = bool(
                cleanup and (cleanup.get("failed") or cleanup.get("mismatched"))
            )
            self._audit(
                "process_cleaned",
                crawl_id=crawl_id,
                terminated_count=len((cleanup or {}).get("terminated", [])),
                borrowed_count=len((cleanup or {}).get("borrowed", [])),
                mismatched_count=len((cleanup or {}).get("mismatched", [])),
                failed_count=len((cleanup or {}).get("failed", [])),
                result="failed" if cleanup_failed else "verified",
            )
            self._audit(
                "cancellation_requested",
                crawl_id=crawl_id,
                newly_requested=True,
                cleanup_verified=not cleanup_failed,
            )
            if cleanup_failed:
                raise InvalidCrawlRequest(
                    PROCESS_CLEANUP_FAILED,
                    f"Process cleanup could not be verified for {crawl_id}",
                )
        else:
            self._audit(
                "cancellation_requested",
                crawl_id=crawl_id,
                newly_requested=False,
                cleanup_verified=True,
            )
        return {
            "crawl_id": crawl_id,
            "cancellation_requested": True,
            "already_requested": not newly_requested,
            "cleanup": cleanup,
        }

    def verify_process_cleanup(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        crawl_id = require_crawl_id(arguments)
        self.store.get_crawl(crawl_id)
        verify = getattr(self.executor, "verify_process_cleanup", None)
        raw = verify(crawl_id) if verify is not None else {}
        result = {
            "crawl_id": crawl_id,
            "owned_count": max(0, int(raw.get("owned_count", 0))),
            "exited_count": max(0, int(raw.get("exited_count", 0))),
            "live_count": max(0, int(raw.get("live_count", 0))),
            "unverified_count": max(0, int(raw.get("unverified_count", 1))),
            "all_exited": bool(raw.get("all_exited", False)),
        }
        self._audit(
            "process_cleanup_verified",
            crawl_id=crawl_id,
            owned_count=result["owned_count"],
            exited_count=result["exited_count"],
            live_count=result["live_count"],
            unverified_count=result["unverified_count"],
            result="verified" if result["all_exited"] else "failed",
        )
        return result


def default_crawl_service(project_root: Path) -> CrawlService:
    from .runtime_factory import build_crawl_service

    return build_crawl_service(project_root)
